"""ITAP — Backend de produccion. Instrumento + motor + Libros. Profundidad por tier. RGPD. Nombre del cliente."""
import os, uuid, json, datetime, tempfile, sqlite3, base64, urllib.request, urllib.error, urllib.parse
from fastapi import FastAPI, HTTPException, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any
import report_book as rb
import report_couple as rc
import motor_financiero_v3 as mfv3
import secciones_v3 as sv3

app = FastAPI(title="ITAP")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])
# Persistencia: si ITAP_DATA_DIR apunta a un disco persistente (Render disk), la base de datos
# y los PDF sobreviven a redespliegues y reinicios. Sin esa variable, cae al comportamiento previo
# (efimero), de modo que el cambio es 100% retrocompatible.
_DATA_DIR = (os.environ.get("ITAP_DATA_DIR") or "").strip()
if _DATA_DIR:
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
    except Exception:
        _DATA_DIR = ""
REPORTS_DIR = _DATA_DIR or tempfile.gettempdir()
DB = os.path.join(_DATA_DIR, "itap_sessions.db") if _DATA_DIR \
    else os.path.join(os.path.dirname(os.path.abspath(__file__)), "itap_sessions.db")
TIER_LIMIT = {1: 60, 2: 1000, 3: 1000}
TIER_DEPTH = {1: "esencial", 2: "completo", 3: "completo"}
PRIVACIDAD_VERSION = "1.0"
BAREMO_MIN = int(os.environ.get("BAREMO_MIN", "30"))  # muestra minima para afirmar percentil
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
RESEND_FROM = os.environ.get("RESEND_FROM", "ITAP <itap@adaptafamilyoffice.com>")
# Remitente e enlace base para la invitacion de pareja (parametrizables por env).
# Por fiabilidad de entrega, por defecto usa el MISMO remitente probado que los informes (RESEND_FROM, itap@),
# que ya tiene historial de envio y reputacion. Override con INVITE_FROM si se quiere otra direccion.
INVITE_FROM = (os.environ.get("INVITE_FROM", "").strip() or RESEND_FROM)
INVITE_BASE_URL = (os.environ.get("INVITE_BASE_URL", "").strip()
                   or "https://diagnostico.adaptafamilyoffice.com/empezar2.html")
NOTIFY_EMAIL = os.environ.get("NOTIFY_EMAIL", "javier@mendezconsultoria.com")
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")  # clave para panel de leads y cron de nurturing
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
STRIPE_SECRET_KEY = (os.environ.get("STRIPE_SECRET_KEY", "")
                     or os.environ.get("STRIPE_API_KEY", "")
                     or os.environ.get("STRIPE_API_KEY_PROD", "")).strip()
# URL publica de la web (para volver tras el checkout). Por defecto, GitHub Pages.
PUBLIC_BASE_URL = (os.environ.get("PUBLIC_BASE_URL", "").strip()
                   or "https://javiermendezdiaz.github.io/diagnostico-financiero/empezar2.html")
# Precio por tier en centimos de euro.
PRECIOS = {1: 1900, 2: 3900, 3: 5400}
TIER_NOMBRE = {1: "Diagnostico Rapido", 2: "Libro Financiero (Avanzado)", 3: "Libro de la Pareja"}

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS sesiones(
            id TEXT PRIMARY KEY, email TEXT, nombre TEXT, tier INTEGER, respuestas TEXT, datos TEXT,
            creado TEXT, pareja_de TEXT, consentimiento INTEGER, consent_fecha TEXT, consent_version TEXT)""")
        cols = [r["name"] for r in c.execute("PRAGMA table_info(sesiones)")]
        for col, ddl in [("nombre","TEXT"),("pareja_de","TEXT"),("consentimiento","INTEGER"),
                         ("consent_fecha","TEXT"),("consent_version","TEXT"),("notificado","INTEGER"),
                         ("salud","REAL"),("sexo","TEXT"),("pagado","INTEGER"),
                         ("abiertas","TEXT"),("sintesis","TEXT"),("perfil","TEXT"),("es_v2","INTEGER"),
                         ("progreso_idx","INTEGER"),("progreso_total","INTEGER"),("last_qid","TEXT"),("progreso_fecha","TEXT"),
                         ("es_inic","INTEGER"),("consent_pago_fecha","TEXT")]:
            if col not in cols:
                c.execute("ALTER TABLE sesiones ADD COLUMN %s %s" % (col, ddl))

def _seed_tally_from_leads():
    """Siembra UNA sola vez el contador de arquetipos con el historico de leads que dejaron correo.
    Recupera a todos los que hicieron el test y dejaron email antes de existir el contador. Failsafe e idempotente."""
    try:
        with db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS arq_tally (nombre TEXT PRIMARY KEY, codigo TEXT, n INTEGER DEFAULT 0)")
            c.execute("CREATE TABLE IF NOT EXISTS leads (email TEXT, arquetipo TEXT, nombre TEXT, creado TEXT)")
            if c.execute("SELECT 1 FROM arq_tally WHERE nombre='__seeded__'").fetchone():
                return  # ya sembrado
            cols = [r["name"] for r in c.execute("PRAGMA table_info(leads)")]
            ocultos = " AND (oculto IS NULL OR oculto=0)" if "oculto" in cols else ""
            for r in c.execute("SELECT arquetipo, COUNT(*) AS n FROM leads WHERE arquetipo IS NOT NULL AND TRIM(arquetipo)<>''" + ocultos + " GROUP BY arquetipo"):
                c.execute("INSERT INTO arq_tally (nombre, codigo, n) VALUES (?,?,?) "
                          "ON CONFLICT(nombre) DO UPDATE SET n=n+excluded.n", (r["arquetipo"], "", r["n"]))
            c.execute("INSERT OR IGNORE INTO arq_tally (nombre, codigo, n) VALUES ('__seeded__','',0)")
    except Exception as e:
        print("[seed] fallo sembrando tally desde leads:", repr(e))

init_db()
_seed_tally_from_leads()

import threading, gc
_GEN_LOCK = threading.Lock()   # una sola generacion de PDF a la vez (la de pareja es pesada en RAM)
def _hijo_generar(nombre, args):
    """Se ejecuta en un PROCESO HIJO: genera el PDF y muere. Al terminar, el sistema recupera
    TODA su memoria. (En el proceso principal la memoria de cada informe no se devolvia del todo,
    se iba acumulando y el 14-oct-2026 el servidor de 512 MB se reinicio por falta de memoria.)"""
    import app as _a
    getattr(_a, nombre)(*args)

def _en_proceso(fn, *args):
    """Genera en un proceso aparte (spawn) y espera. Si no se puede lanzar, genera aqui mismo."""
    try:
        import multiprocessing as _mp
        _ctx = _mp.get_context("spawn")
        _p = _ctx.Process(target=_hijo_generar, args=(fn.__name__, args), daemon=True)
        _p.start()
    except Exception as _e:
        print("[gen] no se pudo lanzar el proceso hijo (%r): genero en el principal" % _e, flush=True)
        return fn(*args)
    _p.join(600)
    if _p.is_alive():
        _p.terminate(); _p.join(5)
        raise RuntimeError("la generacion del informe supero 10 minutos")
    if _p.exitcode != 0:
        raise RuntimeError("la generacion del informe fallo (codigo %s)" % _p.exitcode)

def _liberar_memoria():
    try:
        import matplotlib.pyplot as _plt; _plt.close("all")
    except Exception:
        pass
    try:
        gc.collect()
    except Exception:
        pass
    try:   # devolver al sistema la memoria liberada (glibc la retiene si no se le pide)
        import ctypes as _ct; _ct.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass

def _build_isolated(fn, *a, **k):
    """Genera el PDF en un proceso HIJO que muere al terminar -> devuelve TODA la RAM al sistema (anti-OOM Render).
    El worker de uvicorn (padre) nunca acumula el pico. Si fork no esta disponible (Windows) o el hijo falla,
    cae a generacion en proceso: mismo comportamiento de siempre, cero riesgo."""
    try:
        pid = os.fork()
    except Exception:
        pid = -1
    if pid == 0:                       # --- proceso hijo: genera y muere ---
        try:
            fn(*a, **k); os._exit(0)
        except BaseException:
            os._exit(1)
    elif pid > 0:                      # --- padre: espera al hijo ---
        try:
            _, status = os.waitpid(pid, 0)
        except Exception:
            status = None
        if status is not None and os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0:
            return                     # OK: el hijo generó el PDF y liberó la RAM al morir
        if status is not None and os.WIFSIGNALED(status):
            # Muerte por señal (SIGKILL=9 en Render = casi seguro OOM). NO reintentamos en proceso:
            # eso cargaría el pico en el padre y tumbaría el servicio. Registramos alto y avisamos.
            _sig = os.WTERMSIG(status)
            print("!!! PDF_OOM_KILL · generación abortada por señal %d (probable falta de memoria en Render). "
                  "El servicio sigue vivo; reintentar. Si se repite, subir el plan de Render." % _sig, flush=True)
            raise MemoryError("Generación de PDF interrumpida por falta de memoria (señal %d). Reinténtalo en unos segundos." % _sig)
        # salida != 0 sin señal = error de código del hijo -> reintenta en proceso para propagar el traceback real
    fn(*a, **k)                        # fallback en proceso (fork no disponible, o error de código no-OOM)

class StartPayload(BaseModel):
    email: str
    tier: int
    nombre: Optional[str] = None
    sexo: Optional[str] = None
    consentimiento: bool = False

class CompletePayload(BaseModel):
    session_id: str
    email: Optional[str] = None
    nombre: Optional[str] = None
    respuestas: Dict[str, Any] = {}
    datos: Optional[Dict[str, Any]] = None
    pareja_de: Optional[str] = None
    abiertas: Optional[Dict[str, str]] = {}
    perfil: Optional[Dict[str, object]] = {}
    v2: Optional[bool] = False

class BorrarPayload(BaseModel):
    email: str

class InvitarParejaPayload(BaseModel):
    uuid_pareja: str
    email_destino: str
    nombre_iniciador: Optional[str] = None

class NotifyPayload(BaseModel):
    session_id: str

class ProgressPayload(BaseModel):
    session_id: str
    idx: Optional[int] = 0
    total: Optional[int] = 0
    last_qid: Optional[str] = None

class LeadPayload(BaseModel):
    email: str = ""
    arquetipo: str = ""
    nombre: str = ""
    consent: bool = False

class TallyPayload(BaseModel):
    arquetipo: str = ""
    codigo: str = ""

def adaptar_item(it):
    base = {"id": it["id"], "pregunta": it["texto"], "bloque": it.get("faceta", "")}
    if it["tipo"] == "escala":
        base["tipo"] = "opcion_multiple"; base["opciones"] = [o["texto"] for o in it["opciones"]]
    else:
        base["tipo"] = "numerica"; base["unidad"] = it.get("unidad", "")
    if "depende_de" in it:
        base["depende_de"] = it["depende_de"]
    return base

def adaptar_seed(it):
    return {"id": it["id"], "pregunta": it["texto"], "bloque": "Antes de empezar",
            "tipo": "opcion_multiple", "opciones": [o["texto"] for o in it["opciones"]], "seed": True}

def adaptar_arq(it):
    return {"id": it["id"], "pregunta": it["texto"], "bloque": "Tu arquetipo del dinero",
            "tipo": "opcion_multiple", "opciones": [o["texto"] for o in it["opciones"]]}

def items_para_tier(tier):
    capa_items = [it for capa in rb.INST["capas"] for it in capa["items"]]
    if tier == 1:
        sel = [it for it in capa_items if it.get("tier1") or it["tipo"] == "numerica"]
    else:
        sel = capa_items
    out = [adaptar_item(it) for it in sel]
    seeds = [adaptar_seed(it) for it in rb.INST.get("seeds", [])]
    arq = [adaptar_arq(it) for it in rb.INST.get("arquetipo", [])] if tier in (2, 3) else []
    return seeds + out + arq

def _banco_abiertas():
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banco_abiertas.json")
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {"config_tier": {}, "abiertas": []}

def abiertas_para_tier(tier):
    b = _banco_abiertas()
    n = int(b.get("config_tier", {}).get(str(tier), 0))
    out = [a for a in b.get("abiertas", []) if a.get("tier_min", 1) <= tier]
    return out[:n] if n else []

def _retrato_individual(session_id, respuestas, abiertas, sexo=None, email=None, nombre=None):
    """Calcula el retrato narrativo con IA. Devuelve str o None. Nunca lanza excepcion."""
    try:
        if not abiertas or not any(str(v).strip() for v in abiertas.values()):
            return None
        import ai_sintesis
        qmap = {a["id"]: a["texto"] for a in _banco_abiertas().get("abiertas", [])}
        ab = {qmap.get(k, k): v for k, v in abiertas.items() if str(v).strip()}
        p, tr, salud = rb.perfil(respuestas)
        focos = [rb.CAPAS[c]["nombre"] for c in sorted(rb.CAPAS, key=lambda c: p[c]["score"], reverse=True)[:3]]
        arq = rb.arquetipo(respuestas)[0]
        arqn = rb.ARQ_META[arq]["nombre"] if arq and arq in rb.ARQ_META else None
        ctx = {"salud": round(salud), "focos": focos, "arquetipo": arqn}
        s = ai_sintesis.sintetizar_individual(ab, ctx)
        return s.get("retrato") if s else None
    except Exception:
        return None

def _friccion_pareja(id_a, id_b):
    """Sintesis IA del cruce de las abiertas de ambos miembros. str o None. Nunca lanza."""
    try:
        with db() as c:
            ra = c.execute("SELECT nombre,abiertas FROM sesiones WHERE id=?", (id_a,)).fetchone()
            rbb = c.execute("SELECT nombre,abiertas FROM sesiones WHERE id=?", (id_b,)).fetchone()
        if not ra or not rbb:
            return None
        qmap = {a["id"]: a["texto"] for a in _banco_abiertas().get("abiertas", [])}
        def _ab(row):
            try:
                d = json.loads(row["abiertas"] or "{}")
            except Exception:
                d = {}
            return {qmap.get(k, k): v for k, v in d.items() if str(v).strip()}
        aa, ab = _ab(ra), _ab(rbb)
        if not aa and not ab:
            return None
        import ai_sintesis
        s = ai_sintesis.sintetizar_pareja(aa, ab, nombres={"a": ra["nombre"], "b": rbb["nombre"]})
        return s.get("friccion") if s else None
    except Exception:
        return None

def datos_completos(d):
    d = dict(d or {})
    d.setdefault("gasto_mensual", 2000); d.setdefault("ingreso_mensual", 3000)
    d.setdefault("ahorro_mensual", 300); d.setdefault("patrimonio", 30000); d.setdefault("edad", 40)
    # Saneamiento anti-GIGO: una cifra disparatada del cliente no debe romper el informe.
    for _k in ("pct_gasto_fijo", "pct_vivienda", "rentabilidad_actual", "suscripciones_pct", "dti", "dti_neto", "concentracion_ingresos"):
        if d.get(_k) is not None:
            try: d[_k] = max(0.0, min(100.0, float(d[_k])))
            except Exception: d[_k] = None
    for _k in ("gasto_mensual", "ingreso_mensual", "ahorro_mensual", "patrimonio", "coste_vivienda",
               "cuota_deuda", "deuda_total", "pension_estimada", "gasto_estatus", "renta_pasiva",
               "inversiones_liquidas", "gastos_comunes", "gastos_anuales", "valor_inmuebles", "ing_alquiler"):
        if d.get(_k) is not None:
            try: d[_k] = max(0.0, float(d[_k]))
            except Exception: pass
    # Coste de vida REAL: prorratea los gastos anuales no mensuales (seguros, IBI, vacaciones...)
    # y sumalos al gasto mensual. Aqui es donde la gente mas subestima su gasto.
    try:
        _ga = float(d.get("gastos_anuales") or 0)
        if _ga > 0:
            d["gasto_mensual"] = float(d.get("gasto_mensual") or 0) + _ga / 12.0
    except Exception:
        pass
    # Derivar de los desgloses por partidas (cuando el cliente los rellena, mandan sobre la pregunta suelta)
    try:
        _ind=d.get("ingreso_mensual_detalle")
        if isinstance(_ind,list):
            _PAS={"alquileres","dividendos","intereses / cupones","intereses","plusvalías","plusvalias","royalties / propiedad intelectual","royalties","pensión","pension"}
            _rp=sum(float((r or {}).get("v") or 0) for r in _ind if str((r or {}).get("c","")).strip().lower() in _PAS)
            if _rp>0: d["renta_pasiva"]=_rp
    except Exception: pass
    try:
        _pd=d.get("patrimonio_detalle")
        if isinstance(_pd,list):
            _tot=sum(float((r or {}).get("v") or 0) for r in _pd)
            _viv=sum(float((r or {}).get("v") or 0) for r in _pd if "vivienda" in str((r or {}).get("c","")).lower())
            if _tot>0 and _viv>0: d["pct_vivienda"]=max(0.0,min(100.0,100.0*_viv/_tot))
    except Exception: pass
    # Valor de los inmuebles EN ALQUILER (inversion): se DERIVA de la categoria «Otros inmuebles» del
    # desglose de patrimonio (ya no se pregunta suelta). NO incluye «Vivienda habitual» ni «Segunda vivienda»
    # (son activos de USO, no de renta). Solo se deriva si hay senal de alquiler (ingreso de alquiler > 0) o
    # si ya hay «Otros inmuebles» > 0. Con esto report_book calcula la rentabilidad REAL del ladrillo.
    try:
        _pd=d.get("patrimonio_detalle")
        if isinstance(_pd,list):
            _otros=0.0
            for r in _pd:
                _c=str((r or {}).get("c","")).strip().lower()
                if "otros inmuebles" in _c:
                    try: _otros+=max(0.0,float((r or {}).get("v") or 0))
                    except Exception: pass
            # senal de alquiler: ingreso de alquiler derivado, campo suelto, o categoria «Alquileres» del desglose de ingresos
            _senal_alq=0.0
            try: _senal_alq=float(d.get("ingreso_alquiler") or 0)
            except Exception: _senal_alq=0.0
            if _senal_alq<=0:
                try: _senal_alq=float(d.get("ing_alquiler") or 0)
                except Exception: _senal_alq=0.0
            if _senal_alq<=0:
                _ind2=d.get("ingreso_mensual_detalle")
                if isinstance(_ind2,list):
                    try: _senal_alq=sum(float((r or {}).get("v") or 0) for r in _ind2 if "alquil" in str((r or {}).get("c","")).strip().lower())
                    except Exception: _senal_alq=0.0
            if _otros>0 and (_senal_alq>0 or _otros>0):
                d["valor_inmuebles"]=_otros
    except Exception: pass
    # Coste de vivienda: se DERIVA de la categoria Vivienda del desglose de gasto (ya no se pregunta suelta)
    try:
        _gd=d.get("gasto_mensual_detalle")
        if isinstance(_gd,list):
            _cv=sum(float((r or {}).get("v") or 0) for r in _gd if "vivienda" in str((r or {}).get("c","")).lower())
            if _cv>0: d["coste_vivienda"]=_cv
    except Exception: pass
    # Suscripciones: peso de la categoria "Suscripciones / servicios" del desglose de gasto sobre el gasto total.
    # Sustituye la pregunta cualitativa: el dato manda sobre la sensacion.
    try:
        _gd=d.get("gasto_mensual_detalle")
        if isinstance(_gd,list):
            _gtot=sum(float((r or {}).get("v") or 0) for r in _gd)
            _sus=sum(float((r or {}).get("v") or 0) for r in _gd if "suscrip" in str((r or {}).get("c","")).lower())
            if _sus>0:
                d["suscripciones_eur"]=_sus
                if _gtot>0: d["suscripciones_pct"]=max(0.0,min(100.0,100.0*_sus/_gtot))
    except Exception: pass
    # Concentracion de ingresos: cuanto pesa la mayor fuente del desglose de ingresos (% del total).
    # Deriva de las partidas, no de una pregunta de percepcion. Tambien deja el nº de fuentes con peso real.
    try:
        _ind=d.get("ingreso_mensual_detalle")
        if isinstance(_ind,list):
            _vals=[float((r or {}).get("v") or 0) for r in _ind if float((r or {}).get("v") or 0)>0]
            _tot=sum(_vals)
            if _tot>0 and _vals:
                d["concentracion_ingresos"]=max(0.0,min(100.0,100.0*max(_vals)/_tot))
                d["n_fuentes_ingreso"]=len(_vals)
    except Exception: pass
    # Ingreso por alquileres: se deriva de la categoria «Alquileres» del desglose de ingresos,
    # del campo ing_alquiler, o de la renta pasiva tipo alquiler. Conservador: solo lo que es claramente alquiler.
    try:
        _ial=0.0
        _ind=d.get("ingreso_mensual_detalle")
        if isinstance(_ind,list):
            _ial=sum(float((r or {}).get("v") or 0) for r in _ind if "alquil" in str((r or {}).get("c","")).strip().lower())
        if _ial<=0:
            _ial=float(d.get("ing_alquiler") or 0)
        if _ial>0:
            d["ingreso_alquiler"]=_ial
    except Exception: pass
    # DTI (debt-to-income): peso fijo de la deuda sobre el ingreso. Se deriva de cuota_deuda/ingreso_mensual
    # cuando el cliente da la cuota; complementa (no sustituye) la percepcion cualitativa de la capa C10.
    # dti_neto: resta del coste de la deuda lo que cubren los alquileres (deuda de inversion multipatrimonial).
    # Un inversor con hipotecas cubiertas por alquileres NO esta asfixiado; el dti bruto daria una alerta roja falsa.
    try:
        _cuo=float(d.get("cuota_deuda") or 0); _ing=float(d.get("ingreso_mensual") or 0)
        if _cuo>0 and _ing>0:
            d["dti"]=max(0.0,min(100.0,100.0*_cuo/_ing))
            _ial=float(d.get("ingreso_alquiler") or 0)
            _cuo_neta=max(0.0,_cuo-_ial)
            d["dti_neto"]=max(0.0,min(100.0,100.0*_cuo_neta/_ing))
    except Exception: pass
    # Hijos: si el cliente dio las edades una a una (edades_hijos=[...]), el nº de hijos y la edad del menor
    # se DERIVAN del array (manda sobre las preguntas sueltas). Las edades "no las sé / más tarde" llegan como
    # null y no rompen el calculo. Se conserva edad_hijo_menor por compatibilidad con el motor existente.
    try:
        _eh=d.get("edades_hijos")
        if isinstance(_eh,list) and _eh:
            d["n_hijos"]=len(_eh)
            _conoc=[]
            for _x in _eh:
                try:
                    if _x is not None and str(_x)!="":
                        _conoc.append(int(float(_x)))
                except Exception: pass
            if _conoc:
                d["edad_hijo_menor"]=min(_conoc)
    except Exception: pass
    # ratio_dividendo_nomina: del desglose de ingresos, peso del dividendo sobre la suma
    # nomina+dividendo. Es la senal objetiva de como se autorretribuye el empresario:
    # 0 = solo nomina (suele dejar fiscalidad sin optimizar); >0.6 = sobreponderar dividendo
    # (riesgo de cotizacion/jubilacion floja). report_book emite el juicio de salud fiscal.
    # Sustituye la lectura cualitativa: el desglose manda sobre la percepcion.
    try:
        _ind=d.get("ingreso_mensual_detalle")
        if isinstance(_ind,list):
            _nom=0.0; _div=0.0
            for r in _ind:
                _c=str((r or {}).get("c","")).strip().lower()
                try: _v=max(0.0,float((r or {}).get("v") or 0))
                except Exception: _v=0.0
                if "nómina" in _c or "nomina" in _c or "salario" in _c: _nom+=_v
                elif "dividendo" in _c: _div+=_v
            _base=_nom+_div
            if _base>0:
                d["ratio_dividendo_nomina"]=max(0.0,min(1.0,_div/_base))
                d["nomina_eur"]=_nom; d["dividendo_eur"]=_div
    except Exception: pass
    # Art. 2 (una cifra, un dueno): el ingreso NETO total lo da el cliente en NUM-2 (ingreso_mensual) y lo
    # DESGLOSA por categorias en ingreso_mensual_detalle. Las 4 preguntas sueltas de importe por fuente
    # (ing_trabajo/inversion/alquiler/otros) se ELIMINARON del cuestionario por redundantes con el desglose.
    # Aqui los 4 "buckets" ing_* se DERIVAN del desglose (mapeando categorias a fuentes) para alimentar el
    # €/hora de score_v2.calcular_fuentes. Conservador: clamp >=0, solo si el bucket no viene ya dado.
    try:
        _ind=d.get("ingreso_mensual_detalle")
        if isinstance(_ind,list):
            _B_TRAB={"nómina / salario","nomina / salario","bonus / variable","autónomo / actividad","autonomo / actividad","negocio propio (sl)"}
            _B_INV ={"dividendos","intereses / cupones","plusvalías","plusvalias"}
            _B_ALQ ={"alquileres"}
            _B_OTR ={"royalties / propiedad intelectual","pensión","pension","otros"}
            _bt=_bi=_ba=_bo=0.0
            for r in _ind:
                _c=str((r or {}).get("c","")).strip().lower()
                try: _v=max(0.0,float((r or {}).get("v") or 0))
                except Exception: _v=0.0
                if   _c in _B_TRAB: _bt+=_v
                elif _c in _B_INV:  _bi+=_v
                elif _c in _B_ALQ:  _ba+=_v
                elif _c in _B_OTR:  _bo+=_v
            for _k,_val in (("ing_trabajo",_bt),("ing_inversion",_bi),("ing_alquiler",_ba),("ing_otros",_bo)):
                if d.get(_k) is None or str(d.get(_k))=="":
                    d[_k]=max(0.0,_val)
    except Exception:
        pass
    # ingreso_mensual: se mantiene el TOTAL que da el cliente (NUM-2). Solo como red de seguridad, si no
    # llega o es 0 pero el desglose suma algo, usamos la suma del desglose como total.
    try:
        _ind=d.get("ingreso_mensual_detalle")
        if isinstance(_ind,list):
            _sd=sum(max(0.0,float((r or {}).get("v") or 0)) for r in _ind)
            if _sd>0 and not (float(d.get("ingreso_mensual") or 0)>0):
                d["ingreso_mensual"]=_sd
    except Exception:
        pass
    # horas_semana: si el cliente declaro horas por fuente (h_*), el total semanal se DERIVA de la suma.
    # (Las preguntas de HORAS por fuente SIGUEN en el cuestionario: el desglose no captura el tiempo.)
    try:
        _kh=("h_trabajo","h_inversion","h_alquiler","h_otros")
        if any(d.get(k) is not None and str(d.get(k))!="" for k in _kh):
            _sh=sum(float(d.get(k) or 0) for k in _kh)
            if _sh>0: d["horas_semana"]=_sh
    except Exception:
        pass
    return d

def baremo(salud_score):
    """Percentil empirico real: % de la muestra menos sana que tu. None si la muestra aun es pequena."""
    try:
        with db() as c:
            scores = [r["salud"] for r in c.execute("SELECT salud FROM sesiones WHERE salud IS NOT NULL").fetchall()]
    except Exception:
        scores = []
    N = len(scores)
    if N < BAREMO_MIN or salud_score is None:
        return {"pct": None, "n": N}
    above = sum(1 for x in scores if x > salud_score)   # mas disfuncion = menos sano que tu
    eq = sum(1 for x in scores if x == salud_score)
    pct = (above + 0.5 * eq) / N * 100.0
    return {"pct": round(pct), "n": N}

def _guardar_salud(session_id, respuestas):
    try:
        _, _, salud = rb.perfil(respuestas)
        with db() as c:
            c.execute("UPDATE sesiones SET salud=? WHERE id=?", (float(salud), session_id))
        return salud
    except Exception:
        return None

def _guardar_salud_v2(session_id, respuestas):
    try:
        import score_v2, statistics
        p = score_v2.perfil_scores(respuestas, rb._cargar_v2()["capas"])
        salud = round(statistics.mean([v["score"] for v in p.values()]), 1) if p else None
        if salud is not None:
            with db() as c:
                c.execute("UPDATE sesiones SET salud=? WHERE id=?", (float(salud), session_id))
        return salud
    except Exception:
        return None

def _retrato_individual_v2(session_id, respuestas, abiertas, perfil, email=None, nombre=None):
    """Retrato narrativo IA para v2: contexto (salud, focos, arquetipo) desde el motor v2."""
    try:
        if not abiertas or not any(str(v).strip() for v in abiertas.values()):
            return None
        import ai_sintesis, score_v2, statistics
        qmap = {a["id"]: a["texto"] for a in _banco_abiertas().get("abiertas", [])}
        ab = {qmap.get(k, k): v for k, v in abiertas.items() if str(v).strip()}
        p = score_v2.perfil_scores(respuestas, rb._cargar_v2()["capas"])
        salud = round(statistics.mean([v["score"] for v in p.values()])) if p else None
        focos = [p[c]["nombre"] for c in sorted(p, key=lambda c: p[c]["score"], reverse=True)[:3]]
        arq = score_v2.arq_desde_perfil(perfil or {})
        arqn = rb.ARQ_META[arq]["nombre"] if arq and arq in rb.ARQ_META else None
        ctx = {"salud": salud, "focos": focos, "arquetipo": arqn}
        s = ai_sintesis.sintetizar_individual(ab, ctx)
        return s.get("retrato") if s else None
    except Exception:
        return None

def _cli(email, nombre=None, sexo=None):
    nom = (nombre or "").strip() or (email or "cliente").split("@")[0].replace("."," ").title()
    return {"nombre": nom, "email": email or "", "sexo": sexo or "",
            "fecha": datetime.datetime.now().strftime("%d/%m/%Y")}

def generar_pdf(sid, email, nombre, respuestas, datos, tier, bar=None, sexo=None, sintesis=None):
    es_v2 = False; perfil = {}
    try:
        with db() as c:
            r = c.execute("SELECT sintesis, perfil, es_v2 FROM sesiones WHERE id=?", (sid,)).fetchone()
        if r:
            if sintesis is None and r["sintesis"]:
                sintesis = r["sintesis"]
            es_v2 = bool(r["es_v2"])
            try: perfil = json.loads(r["perfil"] or "{}")
            except Exception: perfil = {}
    except Exception:
        pass
    out = os.path.join(REPORTS_DIR, "itap_%s.pdf" % sid)
    d = datos_completos(datos)
    if es_v2:
        extras = None
        try:
            import score_v2
            extras = score_v2.computar_extras(respuestas, d, perfil, rb._cargar_v2())
        except Exception:
            extras = None
        # Guardián de coherencia (fuente única de verdad): SOLO avisa por log, nunca bloquea la entrega.
        try:
            import qa_coherencia
            _hall = qa_coherencia.revisar_coherencia(d, extras)
            if _hall:
                print("[QA-COHERENCIA] sesion=%s tier=%s\n%s" % (
                    (email or "?"), tier, qa_coherencia.resumen_log(_hall)), flush=True)
        except Exception as _e:
            print("[QA-COHERENCIA] guardián no ejecutado: %s" % _e, flush=True)
        rb.build_book_v2(respuestas, d, _cli(email, nombre, sexo), out, perfil_in=perfil,
                        depth=TIER_DEPTH.get(tier, "completo"), baremo=bar, sintesis=sintesis, extras=extras)
    else:
        rb.build_book(respuestas, d, _cli(email, nombre, sexo), out,
                        depth=TIER_DEPTH.get(tier, "completo"), baremo=bar, sintesis=sintesis)
    return out

def generar_couple(out, arow, brow, sintesis=None):
    if sintesis is None:
        try:
            if "sintesis" in brow.keys() and brow["sintesis"]:
                sintesis = brow["sintesis"]
        except Exception:
            pass
    def _pf(row):
        try:
            return json.loads(row["perfil"] or "{}") if ("perfil" in row.keys() and row["perfil"]) else {}
        except Exception:
            return {}
    rc.build_couple(json.loads(arow["respuestas"]), datos_completos(json.loads(arow["datos"])), _cli(arow["email"], arow["nombre"]),
                    json.loads(brow["respuestas"]), datos_completos(json.loads(brow["datos"])), _cli(brow["email"], brow["nombre"]), out, sintesis=sintesis,
                    perfilA=_pf(arow), perfilB=_pf(brow))

@app.get("/")
def health():
    return {"status": "healthy", "service": "ITAP", "capas": len(rb.INST["capas"]),
            "version": rb.INST["meta"]["version"], "persistencia": "sqlite", "pareja": True, "rgpd": True, "nombre": True, "arquetipo": True, "email": bool(RESEND_API_KEY)}

@app.get("/api/questions/{tier}")
def questions(tier: int):
    items = items_para_tier(tier)
    return {"questions": items, "total_preguntas": len(items), "abiertas": abiertas_para_tier(tier)}

@app.post("/api/start")
def start(payload: StartPayload):
    if not payload.consentimiento:
        raise HTTPException(400, "Debes aceptar la politica de privacidad para continuar.")
    sid = str(uuid.uuid4())
    with db() as c:
        c.execute("""INSERT INTO sesiones(id,email,nombre,sexo,tier,respuestas,datos,creado,pareja_de,
                     consentimiento,consent_fecha,consent_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (sid, payload.email, (payload.nombre or "").strip() or None, (payload.sexo or "").strip() or None,
                   payload.tier, "{}", "{}",
                   datetime.datetime.utcnow().isoformat(), None, 1,
                   datetime.datetime.utcnow().isoformat(), PRIVACIDAD_VERSION))
    return {"session_id": sid}

@app.post("/api/answer")
def answer(payload: dict):
    return {"ok": True}

@app.post("/api/open-answer")
def open_answer(payload: dict):
    return {"ok": True}

@app.post("/api/progress")
def progress(payload: ProgressPayload):
    """Marca hasta donde ha llegado el usuario, para ver donde se cae quien no termina."""
    try:
        with db() as c:
            c.execute("""UPDATE sesiones SET progreso_idx=MAX(COALESCE(progreso_idx,0),?),
                         progreso_total=?, last_qid=?, progreso_fecha=? WHERE id=?""",
                      (int(payload.idx or 0), int(payload.total or 0), payload.last_qid,
                       datetime.datetime.utcnow().isoformat(), payload.session_id))
        return {"ok": True}
    except Exception:
        return {"ok": False}

@app.get("/api/funnel")
def funnel():
    """Embudo agregado (sin datos personales): inicio -> progreso -> finalizacion -> pago + abandono por pregunta."""
    if os.environ.get("FUNNEL_KEY"):
        return {"error": "protegido"}  # placeholder; si se define clave, usar /api/funnel?key=
    try:
        with db() as c:
            rows = c.execute("SELECT tier,respuestas,pagado,progreso_idx,progreso_total,last_qid,creado FROM sesiones").fetchall()
    except Exception as e:
        raise HTTPException(500, "Error leyendo funnel: %s" % e)
    from collections import Counter
    total = len(rows)
    def _comp(r): return r["respuestas"] not in (None, "{}", "")
    completados = sum(1 for r in rows if _comp(r))
    pagados = sum(1 for r in rows if r["pagado"])
    aband = [r for r in rows if not _comp(r)]
    drop = Counter((r["last_qid"] or "(no empezo el test)") for r in aband)
    bytier = {}
    for t in (1, 2, 3):
        tr = [r for r in rows if r["tier"] == t]
        ct = sum(1 for r in tr if _comp(r))
        bytier[str(t)] = {"iniciados": len(tr), "completados": ct, "pagados": sum(1 for r in tr if r["pagado"])}
    return {
        "iniciados": total, "completados": completados, "pagados": pagados,
        "abandonos": total - completados,
        "tasa_finalizacion_pct": round(100.0 * completados / total, 1) if total else 0,
        "tasa_pago_sobre_completados_pct": round(100.0 * pagados / completados, 1) if completados else 0,
        "abandono_por_pregunta": dict(drop.most_common(20)),
        "por_tier": bytier,
    }

# ---------- MEDICION PROPIA Y ANONIMA DE LA WEB (sin cookies, sin IP, sin datos personales) ----------
import re as _re_ev, random as _rnd_ev
_EV_RX = _re_ev.compile(r"[^a-zA-Z0-9_.:\-|%]")
def _ev_txt(x, n):
    return _EV_RX.sub("", str(x if x is not None else ""))[:n]

def _ensure_ev(c):
    c.execute("CREATE TABLE IF NOT EXISTS eventos (ts TEXT, sid TEXT, ev TEXT, pag TEXT, de TEXT, ref TEXT, val TEXT, movil INTEGER)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_ev_ts ON eventos(ts)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_ev_sid ON eventos(sid)")

@app.post("/api/ev")
async def evento_web(request: Request):
    """Registra un evento anonimo de la web (visita, uso de la calculadora, clics). Failsafe: nunca falla."""
    try:
        raw = (await request.body())[:2000]
        d = json.loads(raw.decode("utf-8", "ignore") or "{}")
        sid, ev = _ev_txt(d.get("s"), 24), _ev_txt(d.get("e"), 30)
        if not sid or not ev:
            return {"ok": False}
        fila = (datetime.datetime.utcnow().isoformat(timespec="seconds"), sid, ev, _ev_txt(d.get("p"), 30),
                (_ev_txt(d.get("de"), 40).lower() or "directo"), _ev_txt(d.get("r"), 40).lower(),
                _ev_txt(d.get("v"), 60), 1 if d.get("m") else 0)
        with db() as c:
            _ensure_ev(c)
            if c.execute("SELECT COUNT(*) FROM eventos WHERE sid=?", (sid,)).fetchone()[0] >= 250:
                return {"ok": False}
            c.execute("INSERT INTO eventos VALUES (?,?,?,?,?,?,?,?)", fila)
            if _rnd_ev.random() < 0.005:   # limpieza ocasional: conservar 13 meses
                lim = (datetime.datetime.utcnow() - datetime.timedelta(days=400)).isoformat()
                c.execute("DELETE FROM eventos WHERE ts < ?", (lim,))
        return {"ok": True}
    except Exception as e:
        print("[ev] no se pudo registrar:", repr(e))
        return {"ok": False}

def _canal(de):
    d = (de or "").lower()
    if "linkedin" in d or d.startswith("li-") or d == "li" or "lnkd" in d:
        return "linkedin"
    if d in ("", "directo"):
        return "directo"
    if "google" in d: return "google"
    if d in ("meta", "facebook", "instagram") or "instagram" in d or "facebook" in d: return "meta"
    if "whatsapp" in d or d.startswith("wa"): return "whatsapp"
    if d.startswith("email") or d.startswith("mail") or "newsletter" in d: return "email"
    return "otros"

@app.get("/api/visitas")
def visitas(key: str = "", dias: int = 30):
    """Panel privado: que hace la gente que llega a la web, por origen (sobre todo LinkedIn). Requiere ?key=ADMIN_KEY."""
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="no autorizado")
    dias = max(1, min(int(dias or 30), 400))
    desde = (datetime.datetime.utcnow() - datetime.timedelta(days=dias)).isoformat()
    from collections import defaultdict, Counter
    vis = {}
    with db() as c:
        _ensure_ev(c)
        filas = c.execute("SELECT ts,sid,ev,pag,de,ref,val,movil FROM eventos WHERE ts>=? ORDER BY ts", (desde,)).fetchall()
        ses = c.execute("SELECT datos,respuestas,pagado,tier,creado,email,nombre,last_qid,progreso_idx,progreso_total FROM sesiones WHERE creado>=?", (desde,)).fetchall()
    for r in filas:
        v = vis.get(r["sid"])
        if v is None:
            v = vis[r["sid"]] = {"inicio": r["ts"], "de": r["de"], "ref": r["ref"], "movil": r["movil"],
                                 "ev": [], "pags": [], "seg": 0, "scroll": 0}
        if v["de"] in ("", "directo") and r["de"] not in ("", "directo"):
            v["de"] = r["de"]
        v["ev"].append((r["ev"], r["val"], r["pag"], r["ts"]))
        if r["ev"] == "vista" and (not v["pags"] or v["pags"][-1] != r["pag"]):
            v["pags"].append(r["pag"])
        if r["ev"] == "salida":
            try: v["seg"] += int(r["val"] or 0)
            except Exception: pass
        if r["ev"] == "scroll":
            try: v["scroll"] = max(v["scroll"], int(r["val"] or 0))
            except Exception: pass
    # Fuera el RUIDO: nuestras pruebas (?de=prueba...) y las cargas de 0 s que solo ven la portada
    # (vistas previas, comprobaciones, robots). No son personas y tapaban la realidad.
    def _ruido(v):
        if str(v.get("de") or "").lower().startswith(("prueba", "test", "qa")): return True
        otros = [e for e in v["ev"] if e[0] not in ("vista", "salida", "scroll")]
        return (not otros) and v["seg"] <= 1 and v["scroll"] == 0 and len(v["pags"]) <= 1
    descartados = sum(1 for v in vis.values() if _ruido(v))
    vis = {k: v for k, v in vis.items() if not _ruido(v)}
    def _ses_prueba(r):
        em = (r["email"] or "").lower(); nm = (r["nombre"] or "").lower()
        return em.endswith(".test") or em.startswith(("qa-", "prueba")) or "prueba" in nm or em == NOTIFY_EMAIL.lower()
    ses = [r for r in ses if not _ses_prueba(r)]
    PASOS = [("visitas", lambda v: True),
             ("usa_calculadora", lambda v: any(e[0] == "calc_uso" for e in v["ev"])),
             ("lee_75pct", lambda v: v["scroll"] >= 75),
             ("clic_diagnostico", lambda v: any(e[0].startswith("cta_") and e[0] not in ("cta_nota", "cta_planes") for e in v["ev"])),
             ("abre_cuestionario", lambda v: "empezar2" in v["pags"]),
             ("empieza_test", lambda v: any(e[0] == "test_inicio" for e in v["ev"])),
             ("termina_test", lambda v: any(e[0] == "test_fin" for e in v["ev"])),
             ("clic_pagar", lambda v: any(e[0] == "pago_click" for e in v["ev"])),
             ("pago_ok", lambda v: any(e[0] == "pago_ok" for e in v["ev"])),
             ("nota_gratis", lambda v: any(e[0] == "nota_fin" for e in v["ev"])),
             ("deja_email_nota", lambda v: any(e[0] == "nota_email" for e in v["ev"])),
             ("whatsapp", lambda v: any(e[0] == "whatsapp" for e in v["ev"])),
             ("ve_ejemplo", lambda v: any(e[0] in ("ver_muestra", "zoom_pagina") for e in v["ev"]))]
    grupos = defaultdict(list)
    for v in vis.values():
        grupos["TOTAL"].append(v); grupos["canal:" + _canal(v["de"])].append(v)
        if _canal(v["de"]) == "linkedin": grupos["linkedin:" + (v["de"] or "linkedin")].append(v)
    embudo = {}
    for g, vs in sorted(grupos.items(), key=lambda kv: -len(kv[1])):
        n = len(vs)
        e = {k: sum(1 for v in vs if f(v)) for k, f in PASOS}
        segs = sorted(v["seg"] for v in vs if v["seg"] > 0)
        e["movil_pct"] = round(100.0 * sum(v["movil"] for v in vs) / n) if n else 0
        e["tiempo_mediano_seg"] = segs[len(segs) // 2] if segs else 0
        embudo[g] = e
    # Resultado de la calculadora: cuantos anos de mas les sale (distribucion)
    brecha = Counter()
    for v in vis.values():
        res = [x for x in v["ev"] if x[0] == "calc_resultado"]
        if res:
            b = (res[-1][1] or "na").split("|")[0]
            try:
                bi = int(b); b = "ya llega" if bi <= 0 else ("1-5 años" if bi <= 5 else ("6-10 años" if bi <= 10 else "+10 años"))
            except Exception:
                b = "no llega/na"
            brecha[b] += 1
    # Por dia
    por_dia = Counter(v["inicio"][:10] for v in vis.values())
    li_dia = Counter(v["inicio"][:10] for v in vis.values() if _canal(v["de"]) == "linkedin")
    # Servidor: cuestionarios por origen (datos._origen), fiable aunque el navegador bloquee la medicion
    srv = defaultdict(lambda: {"iniciados": 0, "completados": 0, "pagados": 0})
    for r in ses:
        try: o = (json.loads(r["datos"] or "{}") or {}).get("_origen") or "directo"
        except Exception: o = "directo"
        for k in ("TOTAL", "canal:" + _canal(o)):
            srv[k]["iniciados"] += 1
            if r["respuestas"] not in (None, "", "{}"): srv[k]["completados"] += 1
            if r["pagado"]: srv[k]["pagados"] += 1
    # Recorridos recientes (lo que hizo cada visitante, sin datos personales)
    rec = []
    for sid, v in sorted(vis.items(), key=lambda kv: kv[1]["inicio"], reverse=True)[:80]:
        pasos, prev = [], None
        for e in v["ev"]:
            if e[0] in ("scroll", "salida"): continue
            t = e[0] + ((":" + e[1]) if e[1] and e[0] not in ("vista",) else "") + ("@" + e[2] if e[0] == "vista" else "")
            if t != prev: pasos.append(t)
            prev = t
        rec.append({"inicio": v["inicio"], "origen": v["de"], "canal": _canal(v["de"]), "ref": v["ref"],
                    "movil": bool(v["movil"]), "seg": v["seg"], "scroll": v["scroll"], "recorrido": pasos[:40]})
    # CLAVES PARA MEJORAR: donde se atascan y donde abandonan (sin datos personales)
    atascos = Counter(e[1] for v in vis.values() for e in v["ev"] if e[0] == "desg_bloqueo")
    atajo_otros = Counter((e[1] or "").split("|")[0] for v in vis.values() for e in v["ev"] if e[0] == "desg_otros")
    abandono = Counter()
    for r in ses:
        if r["respuestas"] in (None, "", "{}"):
            try: pct = int(round(100.0 * (r["progreso_idx"] or 0) / max(1, r["progreso_total"] or 1)))
            except Exception: pct = 0
            abandono["%s (%d%%)" % (r["last_qid"] or "antes de la 1.ª", pct)] += 1
    return {"dias": dias, "visitantes": len(vis), "descartados_ruido": descartados, "embudo": embudo,
            "atascos_desglose": dict(atascos), "atajo_otros": dict(atajo_otros), "abandono_por_pregunta": dict(abandono.most_common(15)), "cuestionarios_servidor": dict(srv),
            "calculadora_anios_de_mas": dict(brecha), "por_dia": dict(sorted(por_dia.items())),
            "linkedin_por_dia": dict(sorted(li_dia.items())), "recorridos": rec}

# ---------- LECTURA DEL INFORME EN LA WEB (informe.html): que paginas lee cada cliente ----------
_SID_RX = _re_ev.compile(r"^[0-9a-fA-F-]{8,40}$")

def _ensure_lect(c):
    c.execute("CREATE TABLE IF NOT EXISTS lecturas (sid TEXT, pagina INTEGER, seg INTEGER, ts TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_lect_sid ON lecturas(sid)")

@app.post("/api/lectura")
async def lectura_informe(request: Request):
    """Registra segundos de lectura de una pagina del informe web. Failsafe y acotado."""
    try:
        d = json.loads(((await request.body())[:500]).decode("utf-8", "ignore") or "{}")
        sid = str(d.get("id") or "")
        p = int(d.get("p") or 0); sg = int(d.get("s") or 0)
        if not _SID_RX.match(sid) or not (1 <= p <= 400) or not (1 <= sg <= 3600):
            return {"ok": False}
        with db() as c:
            if not c.execute("SELECT 1 FROM sesiones WHERE id=?", (sid,)).fetchone():
                return {"ok": False}
            _ensure_lect(c)
            if c.execute("SELECT COUNT(*) FROM lecturas WHERE sid=?", (sid,)).fetchone()[0] >= 4000:
                return {"ok": False}
            c.execute("INSERT INTO lecturas VALUES (?,?,?,?)", (sid, p, sg, datetime.datetime.utcnow().isoformat(timespec="seconds")))
        return {"ok": True}
    except Exception as e:
        print("[lectura] no registrada:", repr(e))
        return {"ok": False}

@app.get("/api/lecturas")
def lecturas_informe(key: str = "", dias: int = 90):
    """Panel privado: que ha leido cada cliente de su informe web. Requiere ?key=ADMIN_KEY."""
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="no autorizado")
    desde = (datetime.datetime.utcnow() - datetime.timedelta(days=max(1, min(int(dias or 90), 400)))).isoformat()
    out = []
    with db() as c:
        _ensure_lect(c)
        filas = c.execute("SELECT sid, pagina, SUM(seg) AS s, MIN(ts) AS t0, MAX(ts) AS t1 FROM lecturas WHERE ts>=? GROUP BY sid, pagina", (desde,)).fetchall()
        por = {}
        for r in filas:
            v = por.setdefault(r["sid"], {"paginas": {}, "t0": r["t0"], "t1": r["t1"]})
            v["paginas"][r["pagina"]] = r["s"]
            v["t0"] = min(v["t0"], r["t0"]); v["t1"] = max(v["t1"], r["t1"])
        for sid, v in por.items():
            ses = c.execute("SELECT email, nombre, tier, pagado FROM sesiones WHERE id=?", (sid,)).fetchone()
            pg = v["paginas"]
            top = sorted(pg.items(), key=lambda kv: -kv[1])[:6]
            out.append({"sid": sid, "email": ses["email"] if ses else "", "nombre": ses["nombre"] if ses else "",
                        "tier": ses["tier"] if ses else None, "pagado": bool(ses["pagado"]) if ses else False,
                        "primera": v["t0"], "ultima": v["t1"], "paginas_leidas": len(pg),
                        "pagina_mas_lejana": max(pg) if pg else 0, "minutos": round(sum(pg.values()) / 60.0, 1),
                        "mas_tiempo": [{"pagina": a, "seg": b} for a, b in top]})
    out.sort(key=lambda x: x["ultima"], reverse=True)
    return {"clientes": len(out), "lecturas": out}


class AvancePayload(BaseModel):
    datos: Dict[str, Any] = {}

@app.post("/api/avance")
def avance(p: AvancePayload):
    """Primer cálculo a mitad del test (tras los números): su Número de Libertad, cuánto lleva y a qué
    edad llega a su ritmo. MISMO motor que el informe (seccion_apertura.datos_expectativas). Sin datos
    personales ni sesión: solo cifras. Nunca falla (ok:false si no se puede calcular)."""
    try:
        import seccion_apertura as _sa
        d = datos_completos(p.datos or {})
        exp = _sa.datos_expectativas(d)
        if not exp:
            return {"ok": False}
        try: ed = float(d.get("edad") or 0)
        except Exception: ed = 0
        if exp.get("pension_cubre"):
            return {"ok": True, "pension_cubre": True}
        N = exp.get("numero_libertad")
        if not N:
            return {"ok": False}
        esc = exp.get("escenarios") or []
        a = esc[0].get("anios") if esc else exp.get("anios_reales")
        return {"ok": True, "numero": round(float(N)), "pct": exp.get("pct_cubierto"),
                "anios": a, "edad_llega": (int(round(ed + a)) if (a is not None and ed > 0) else None),
                "lunes": (int(a * 52) if a is not None else None)}
    except Exception:
        return {"ok": False}

@app.post("/api/complete")
def complete(payload: CompletePayload, background_tasks: BackgroundTasks):
    with db() as c:
        row = c.execute("SELECT email,nombre,tier,sexo FROM sesiones WHERE id=?", (payload.session_id,)).fetchone()
    if not row:
        raise HTTPException(400, "Sesion no valida. Inicia el cuestionario aceptando la politica de privacidad.")
    email = payload.email or row["email"]
    # El cuestionario ya no pide nombre y email al entrar (era un muro): llegan aqui, al terminar.
    nombre = ((payload.nombre or "").strip()[:80] or None) or row["nombre"]
    tier = row["tier"]
    datos = datos_completos(payload.datos)
    with db() as c:
        c.execute("UPDATE sesiones SET respuestas=?, datos=?, email=?, nombre=?, pareja_de=?, abiertas=?, perfil=?, es_v2=? WHERE id=?",
                  (json.dumps(payload.respuestas), json.dumps(datos), email, nombre, payload.pareja_de,
                   json.dumps(payload.abiertas or {}), json.dumps(payload.perfil or {}),
                   1 if payload.v2 else 0, payload.session_id))
    if tier == 3:
        if not payload.pareja_de:
            # INICIADOR: marca su rol, calcula su adelanto individual y pasa al pago YA.
            # El libro de pareja se generara bajo SU sesion (es el comprador y quien descarga).
            _sal = _guardar_salud_v2(payload.session_id, payload.respuestas) if payload.v2 else _guardar_salud(payload.session_id, payload.respuestas)
            with db() as c:
                c.execute("UPDATE sesiones SET es_inic=1 WHERE id=?", (payload.session_id,))
            return {"ok": True, "needs_partner": True, "codigo": payload.session_id,
                    "teaser": _teaser(datos, _sal, payload.perfil, payload.datos)}
        # PAREJA (segundo miembro): enlaza de vuelta al iniciador para que pueda generar/descargar.
        with db() as c:
            arow = c.execute("SELECT email,nombre,respuestas,datos,perfil,pagado FROM sesiones WHERE id=?", (payload.pareja_de,)).fetchone()
        if not arow or arow["respuestas"] in (None, "{}"):
            raise HTTPException(409, "Tu pareja todavia no ha empezado: pidele que inicie su parte primero.")
        with db() as c:
            c.execute("UPDATE sesiones SET pareja_de=? WHERE id=? AND (pareja_de IS NULL OR pareja_de='')",
                      (payload.session_id, payload.pareja_de))
        fric = _friccion_pareja(payload.pareja_de, payload.session_id)
        if fric:
            try:
                with db() as c:
                    c.execute("UPDATE sesiones SET sintesis=? WHERE id=?", (fric, payload.session_id))
            except Exception:
                pass
        # Si el iniciador YA pago, genera y envia el libro de pareja en segundo plano
        # (aunque haya cerrado la pestana): le llegara por email automaticamente.
        if arow["pagado"]:
            try:
                background_tasks.add_task(enviar_copia, payload.pareja_de)
            except Exception:
                pass
        # El segundo miembro NO paga (el iniciador es el comprador). Devuelve rol partner.
        return {"ok": True, "es_pareja": True, "rol": "partner", "inic_pagado": bool(arow["pagado"])}
    if payload.v2:
        salud = _guardar_salud_v2(payload.session_id, payload.respuestas)
        retrato = _retrato_individual_v2(payload.session_id, payload.respuestas, payload.abiertas, payload.perfil, email, nombre)
    else:
        salud = _guardar_salud(payload.session_id, payload.respuestas)
        retrato = _retrato_individual(payload.session_id, payload.respuestas, payload.abiertas, row["sexo"], email, nombre)
    bar = baremo(salud)
    if retrato:
        try:
            with db() as c:
                c.execute("UPDATE sesiones SET sintesis=? WHERE id=?", (retrato, payload.session_id))
        except Exception:
            pass
    # El PDF NO se genera aqui: seria trabajo pesado antes del pago y bloquea el worker.
    # Se genera de forma diferida en /api/report (tras el pago). El retrato IA ya quedo guardado.
    return {"ok": True, "report_url": "/api/report/%s" % payload.session_id,
            "teaser": _teaser(datos, salud, payload.perfil, payload.datos)}

def _teaser(datos, salud=None, perfil=None, raw=None):
    """Datos reales del cliente para el adelanto gratis (prueba de valor antes del pago)."""
    try:
        rw = raw or datos
        _real_ing = float((rw or {}).get("ingreso_mensual") or 0) > 0
        _real_gas = float((rw or {}).get("gasto_mensual") or 0) > 0
        ing = float(datos.get("ingreso_mensual") or 0); gas = float(datos.get("gasto_mensual") or 0)
        margen = round((ing - gas) / ing * 100) if ing > 0 else None
        cifra = round(gas * 12 / 0.04) if gas > 0 else None  # regla del 4%
        out = {}
        # Solo mostramos cifras derivadas de ingreso/gasto si el usuario los aporto DE VERDAD
        # (evita ensenar numeros por defecto como si fueran reales).
        if margen is not None and _real_ing and _real_gas: out["margen"] = margen
        if cifra and _real_gas: out["cifra_libertad"] = cifra
        if ing > 0 and gas > 0 and _real_ing and _real_gas:
            out["esclavitud"] = round(min(100, gas / ing * 100))
        # Meses de libertad REALES: los que compra tu patrimonio, no el flujo del mes.
        # Es la cifra que de verdad mide lo libre que estas (un patrimonio alto vale
        # mas que un buen sueldo con poco respaldo).
        try:
            import score_v2
            _r = score_v2.calcular_resiliencia(datos)
        except Exception:
            _r = None
        if _r:
            out["meses_libertad"] = _r["meses_libertad"]
            out["anios_libertad"] = _r["anios_libertad"]
            out["meses_liquido"] = _r["meses_liquido"]
            out["resiliencia"] = _r["resiliencia"]
            out["fragilidad"] = _r["fragilidad"]
            out["nivel_libertad"] = _r["nivel"]
        if salud is not None:
            try: out["salud"] = round(100 - float(salud))  # 0=disfuncion -> tu relacion con el dinero
            except Exception: pass
        # Ratio de Vida (IRI) + foco principal del Nudo: el gancho personalizado antes del pago.
        if perfil:
            try:
                import score_v2 as _s2
                _rv = _s2.calcular_ratio_vida(perfil)
                if _rv:
                    out["iri"] = _rv["iri"]; out["foco"] = _rv["weakest"]
                _nd = _s2.calcular_nudo(perfil, datos)
                if _nd and _nd.get("principal"):
                    out["foco_tit"] = _nd["principal"]["tit"]
            except Exception:
                pass
        return out
    except Exception:
        return {}

@app.get("/api/estado/{session_id}")
def estado(session_id: str):
    with db() as c:
        row = c.execute("SELECT pagado FROM sesiones WHERE id=?", (session_id,)).fetchone()
    return {"pagado": bool(row and row["pagado"]), "gated": bool(STRIPE_WEBHOOK_SECRET)}

@app.get("/api/pareja-estado/{session_id}")
def pareja_estado(session_id: str):
    """Estado del flujo de pareja: dice al INICIADOR si ya puede descargar el libro conjunto."""
    with db() as c:
        row = c.execute("SELECT pareja_de,pagado,tier,es_inic,nombre FROM sesiones WHERE id=?", (session_id,)).fetchone()
    if not row:
        return {"existe": False}
    pid = row["pareja_de"]; lista = False
    if pid:
        with db() as c:
            pr = c.execute("SELECT respuestas FROM sesiones WHERE id=?", (pid,)).fetchone()
        lista = bool(pr and pr["respuestas"] not in (None, "{}", ""))
    # nombre_iniciador: solo el de pila, para personalizar la invitacion ("Marta te ha invitado...").
    # Nunca exponemos el email ni datos sensibles del iniciador.
    _nom = (row["nombre"] or "").strip()
    _nom_pila = _nom.split()[0] if _nom else ""
    return {"existe": True, "es_pareja": (row["tier"] == 3), "es_inic": bool(row["es_inic"]),
            "pareja_lista": lista, "pagado": bool(row["pagado"]), "gated": bool(STRIPE_WEBHOOK_SECRET),
            "nombre_iniciador": _nom_pila}

# --- Invitacion de pareja por email (Resend, con degradacion elegante) ---
import re as _re
_EMAIL_RE = _re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def _email_valido(e):
    e = (e or "").strip()
    return bool(e) and len(e) <= 254 and bool(_EMAIL_RE.match(e))

def _build_invite_email(uuid_pareja, email_destino, nombre_iniciador=None):
    """Construye el payload de Resend para la invitacion de pareja.
    Funcion pura (sin red) para poder testearla en aislamiento."""
    enlace = "%s?pareja=%s" % (INVITE_BASE_URL.rstrip("/") if "?" not in INVITE_BASE_URL else INVITE_BASE_URL,
                               urllib.parse.quote(uuid_pareja, safe=""))
    quien = (nombre_iniciador or "").strip()
    intro = ("%s te ha invitado a vuestro Diagnostico de Pareja de Adapta." % quien) if quien \
            else "Te han invitado a vuestro Diagnostico de Pareja de Adapta."
    asunto = ("%s te invita a vuestro Diagnostico de Pareja - Adapta" % quien) if quien \
             else "Te invitan a vuestro Diagnostico de Pareja - Adapta"
    html = (
        "<div style=\"font-family:Arial,Helvetica,sans-serif;max-width:520px;margin:0 auto;"
        "background:#101014;color:#e9e9e6;border-radius:16px;padding:30px 28px\">"
        "<div style=\"font-weight:800;font-size:20px;letter-spacing:.5px\">ADAPTA "
        "<span style=\"color:#fdd731;font-size:12px;font-weight:600\">family office</span></div>"
        "<h1 style=\"font-size:21px;line-height:1.3;margin:22px 0 14px\">%s</h1>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">La otra persona ya ha completado su parte y "
        "<b style=\"color:#fff\">el informe conjunto ya esta pagado</b>. Solo tienes que completar "
        "<b style=\"color:#fff\">tu cuestionario</b> &mdash; es <b style=\"color:#fdd731\">gratis</b>, no tienes que pagar nada &mdash; "
        "y se generara vuestro Libro de Pareja con los dos perfiles.</p>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Te llevara unos 15-20 minutos. Cuando termines, "
        "ambos recibis el documento conjunto por email.</p>"
        "<div style=\"text-align:center;margin:26px 0\">"
        "<a href=\"%s\" style=\"display:inline-block;background:#fdd731;color:#101014;text-decoration:none;"
        "font-weight:700;font-size:16px;padding:14px 26px;border-radius:12px\">Empezar mi parte &rarr;</a></div>"
        "<p style=\"font-size:12px;line-height:1.6;color:#8a8a84\">Si el boton no funciona, copia este enlace en tu navegador:<br>"
        "<a href=\"%s\" style=\"color:#fdd731;word-break:break-all\">%s</a></p>"
        "<p style=\"font-size:11.5px;color:#6b6b66;margin-top:22px;border-top:1px solid #2a2a30;padding-top:14px\">"
        "Adapta Family Office &middot; Diagnostico psicofinanciero confidencial.</p>"
        "</div>"
    ) % (intro, enlace, enlace, enlace)
    return {"from": INVITE_FROM, "to": [email_destino], "subject": asunto, "html": html}, enlace

def _resend_post(payload):
    """Envia un payload generico a Resend. Devuelve (status, body). No registra la clave."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request("https://api.resend.com/emails", data=data, method="POST",
        headers={"Authorization": "Bearer %s" % RESEND_API_KEY, "Content-Type": "application/json",
                 "Accept": "application/json",
                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status, r.read().decode("utf-8", "ignore")

@app.post("/api/invitar-pareja")
def invitar_pareja(payload: InvitarParejaPayload):
    """Envia por email el enlace de invitacion a la pareja.
    Degradacion: si no hay RESEND_API_KEY o falla el envio, responde de forma controlada
    (ok:false + motivo) para que el frontend siga ofreciendo el enlace copiable. Nunca rompe el flujo."""
    email_destino = (payload.email_destino or "").strip()
    if not _email_valido(email_destino):
        return {"ok": False, "motivo": "email_invalido"}
    # Seguridad anti-spam: solo enviamos el enlace de un uuid que exista y sea un iniciador de pareja (tier 3).
    with db() as c:
        row = c.execute("SELECT tier,nombre FROM sesiones WHERE id=?", (payload.uuid_pareja,)).fetchone()
    if not row:
        return {"ok": False, "motivo": "uuid_invalido"}
    if row["tier"] != 3:
        return {"ok": False, "motivo": "uuid_invalido"}
    # Degradacion: sin clave configurada, no se rompe nada -> el frontend usa el enlace copiable.
    if not RESEND_API_KEY:
        return {"ok": False, "motivo": "email_no_configurado"}
    # Nombre del iniciador: el que envia el cliente o, si no, el de la base.
    nombre_iniciador = (payload.nombre_iniciador or "").strip()
    if not nombre_iniciador:
        _bn = (row["nombre"] or "").strip()
        nombre_iniciador = _bn.split()[0] if _bn else ""
    msg, _enlace = _build_invite_email(payload.uuid_pareja, email_destino, nombre_iniciador)
    try:
        status, _body = _resend_post(msg)
        if 200 <= status < 300:
            return {"ok": True}
        return {"ok": False, "motivo": "envio_fallido"}
    except Exception:
        # No registramos la excepcion entera para no arriesgar fugas; mensaje neutro.
        return {"ok": False, "motivo": "envio_fallido"}

def _tiers_html():
    """Bloque con los 3 diagnosticos para incitar a elegir (inline, voz Adapta)."""
    return (
        "<div style=\"margin:24px 0 4px;border-top:1px solid #2a2a30;padding-top:20px\">"
        "<div style=\"font-size:11px;letter-spacing:1.5px;text-transform:uppercase;color:#8b8b90;font-weight:700;margin-bottom:14px\">Elige c&oacute;mo mirarte</div>"
        "<p style=\"font-size:14.5px;line-height:1.5;color:#c3c3bd;margin:0 0 10px\"><b style=\"color:#fff\">R&aacute;pido &middot; 19&nbsp;&euro;</b> &mdash; tu foto psicofinanciera y tu cifra de libertad.</p>"
        "<p style=\"font-size:14.5px;line-height:1.5;color:#c3c3bd;margin:0 0 10px\"><b style=\"color:#fdd731\">Avanzado &middot; 39&nbsp;&euro;</b> &mdash; tu auditor&iacute;a completa: brecha, palancas, punto ciego y hoja de ruta a 90 d&iacute;as. <span style=\"color:#8b8b90\">(el m&aacute;s elegido)</span></p>"
        "<p style=\"font-size:14.5px;line-height:1.5;color:#c3c3bd;margin:0 0 4px\"><b style=\"color:#fff\">Pareja &middot; 54&nbsp;&euro;</b> &mdash; vuestro dinero cruzado: fricciones, reparto real y el gui&oacute;n para hablarlo.</p>"
        "</div>"
    )


# Retrato propio de cada uno de los 16 arquetipos (voz Adapta, 2\u00aa persona, fiel a luz/sombra del motor).
ARQ_DESC = {
 "El Centinela": "Para ti, tranquilidad es tenerlo todo bajo control: cuentas claras, cero sorpresas, cada euro en su sitio. Esa vigilancia te da paz \u2014 pero a veces tu dinero se queda quieto, esperando un permiso para crecer que no te acabas de dar.",
 "El Guardi\u00e1n": "Tu dinero no es del todo tuyo: es la red que sostiene a los tuyos. Planificas para que a ellos nunca les falte \u2014 y ah\u00ed est\u00e1 tu grandeza y tambi\u00e9n tu peso, porque cargas t\u00fa solo con una tensi\u00f3n que casi nunca compartes.",
 "El Prudente": "Tienes un instinto afinado para lo seguro: hueles el riesgo antes de que aparezca y te apartas. Casi siempre aciertas decidiendo con el est\u00f3mago \u2014 aunque a veces te frena mirar de m\u00e1s y calcular de menos.",
 "El Anfitri\u00f3n": "El dinero, para ti, es para vivirlo y compartirlo: una buena mesa, los tuyos alrededor, el presente disfrutado sin culpa. Sabes gozar la vida como pocos \u2014 pero ese hoy tan lleno a veces deja el ma\u00f1ana con poco colch\u00f3n.",
 "El Estratega": "Construyes como quien levanta una casa piedra a piedra: despacio, con estructura, sin atajos. Tu paciencia es tu superpoder \u2014 pero ese control tan fino a veces se vuelve rigidez, y no todo lo que crece se deja planificar al mil\u00edmetro.",
 "El Patriarca": "Piensas en generaciones, no en meses: tu dinero es un legado que debe llegar blindado a quienes vienen detr\u00e1s. Esa visi\u00f3n te honra \u2014 pero el mismo control que protege a los tuyos puede, sin querer, atarles.",
 "El Previsor": "Ahorras con una disciplina que casi nadie tiene: siempre hay un \u00abpor si acaso\u00bb guardado antes que un capricho. Tu futuro est\u00e1 a salvo \u2014 pero a veces te privas de un presente que tambi\u00e9n merec\u00edas vivir.",
 "El Protector": "Tu futuro y el de los tuyos son la misma cosa: previsor, generoso, siempre pensando en que ellos est\u00e9n bien ma\u00f1ana. Es admirable \u2014 pero de tanto mirar por los dem\u00e1s, a veces el que se queda sin cuidar eres t\u00fa.",
 "El Cazador": "Ves la oportunidad y act\u00faas: arriesgas, s\u00ed, pero con cabeza fr\u00eda y los n\u00fameros delante. Esa sangre fr\u00eda es rara y valiosa \u2014 el filo est\u00e1 en que la emoci\u00f3n de arriesgar, a veces, pide m\u00e1s de la cuenta.",
 "El Emprendedor": "Tienes energ\u00eda y gente, y con eso mueves proyectos que otros ni empiezan. Construyes en presente, rodeado de tu equipo \u2014 y tu \u00fanico punto ciego es que, por crecer r\u00e1pido, a veces quemas la caja antes de tiempo.",
 "El Aventurero": "No te paraliza el miedo: ves algo, te lanzas y ya ver\u00e1s. Esa valent\u00eda te ha llevado donde otros no se atreven \u2014 pero lanzarse sin red, tarde o temprano, se paga; y eso lo sabes mejor que nadie.",
 "El Magn\u00e9tico": "Tienes un im\u00e1n: arrastras a la gente y vives la vida en grande, ahora, sin frenos. Ese carisma abre puertas \u2014 pero sostener el \u00aben grande\u00bb a base de apariencia y deuda cansa m\u00e1s de lo que luce.",
 "El Arquitecto": "Conviertes recursos en m\u00e1s recursos: visi\u00f3n de largo plazo y ejecuci\u00f3n fr\u00eda, las dos cosas a la vez. Eres una m\u00e1quina de construir \u2014 con un riesgo: que el plan se acabe comiendo la vida que ibas a disfrutar.",
 "El Magnate": "Piensas en grande y a largo: construir algo que dure, con los tuyos dentro. Tienes madera de l\u00edder patrimonial \u2014 y tu filo m\u00e1s afilado es no dejar que el dinero acabe pesando m\u00e1s que aquello por lo que lo construyes.",
 "El Pionero": "Ves lo que otros a\u00fan no ven, y vas. Tu intuici\u00f3n abre caminos y te adelanta al resto \u2014 el reto es que las apuestas grandes tambi\u00e9n necesitan una red debajo, no solo visi\u00f3n por delante.",
 "El Visionario": "Inspiras: haces que otros sue\u00f1en en grande y te sigan hacia el ma\u00f1ana que imaginas. Es un don escaso \u2014 y tu \u00fanico punto ciego es que un sue\u00f1o sin n\u00fameros que lo sostengan se queda, precisamente, en sue\u00f1o.",
}

_BAJA_BASE = os.environ.get("PUBLIC_API_URL", "https://diagnostico-financiero-app.onrender.com").rstrip("/")

def _from_email(from_str):
    """Extrae la direccion 'x@dominio' de un remitente tipo 'Nombre <x@dominio>'."""
    import re as _re
    m = _re.search(r"<([^>]+)>", from_str or "")
    if m:
        return m.group(1).strip()
    s = (from_str or "").strip()
    return s if "@" in s else "itap@adaptafamilyoffice.com"

def _build_lead_email(arquetipo, nombre="", unsub=""):
    """Construye el payload de Resend para el lead del test de arquetipo gratuito.
    Incluye el retrato propio del arquetipo, las dos muestras y el pie legal (baja LSSI en un clic)."""
    arq = (arquetipo or "").strip() or "tu arquetipo"
    saludo = ("Hola %s," % nombre.strip().split()[0]) if (nombre or "").strip() else "Hola,"
    desc = ARQ_DESC.get(arq, "")
    retrato = (
        "<div style=\"margin:16px 0 4px;padding:16px 18px;background:#16161c;"
        "border-left:3px solid #fdd731;border-radius:10px\">"
        "<p style=\"font-size:15px;line-height:1.65;color:#e9e9e6;margin:0\">%s</p></div>" % desc
    ) if desc else ""
    fe = _from_email(RESEND_FROM)
    baja_url = ("%s/api/baja?t=%s" % (_BAJA_BASE, unsub)) if unsub else ""
    if baja_url:
        baja_foot = (
            "<p style=\"font-size:11.5px;color:#6b6b66;margin-top:24px;border-top:1px solid #2a2a30;padding-top:14px;line-height:1.65\">"
            "Adapta Family Office &middot; Diagn&oacute;stico psicofinanciero confidencial.<br>"
            "Recibes este correo porque hiciste el test del arquetipo del dinero y aceptaste recibir comunicaciones de Adapta. "
            "Si no quieres recibir m&aacute;s, <a href=\"%s\" style=\"color:#8b8b90;text-decoration:underline\">date de baja aqu&iacute;</a> &mdash; baja inmediata.</p>" % baja_url)
        hdrs = {"List-Unsubscribe": "<%s>" % baja_url, "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    else:
        baja_foot = (
            "<p style=\"font-size:11.5px;color:#6b6b66;margin-top:24px;border-top:1px solid #2a2a30;padding-top:14px;line-height:1.65\">"
            "Adapta Family Office &middot; Diagn&oacute;stico psicofinanciero confidencial.<br>"
            "Recibes este correo porque hiciste el test del arquetipo del dinero y aceptaste recibir comunicaciones de Adapta. "
            "Si no quieres recibir m&aacute;s, responde <b>BAJA</b> a este correo.</p>")
        hdrs = {"List-Unsubscribe": "<mailto:%s?subject=BAJA>" % fe}
    html = (
        "<div style=\"font-family:Arial,Helvetica,sans-serif;max-width:560px;margin:0 auto;"
        "background:#101014;color:#e9e9e6;border-radius:16px;padding:32px 28px\">"
        "<div style=\"font-weight:800;font-size:20px;letter-spacing:.5px\">ADAPTA "
        "<span style=\"color:#fdd731;font-size:12px;font-weight:600\">family office</span></div>"
        "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:0 0 4px\">"
        "Tu arquetipo del dinero es <b style=\"color:#fdd731\">%s</b>. As&iacute; te lee tu forma de decidir:</p>"
        + retrato +
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:16px 0 0\">"
        "Esto es solo tu arquetipo &mdash; un reflejo r&aacute;pido. El <b style=\"color:#fff\">diagn&oacute;stico completo</b> es "
        "<b style=\"color:#fff\">otro test distinto</b>, de unos 15 minutos, que se adapta a tus respuestas y te devuelve, con TUS "
        "cifras: tus n&uacute;meros, tu punto ciego y tu <b style=\"color:#fff\">plan de acci&oacute;n</b>.</p>"
        + _tiers_html() +
        "<div style=\"margin:22px 0 4px;border-top:1px solid #2a2a30;padding-top:18px\">"
        "<div style=\"font-size:11px;letter-spacing:1.5px;text-transform:uppercase;color:#8b8b90;font-weight:700;margin-bottom:12px\">Mira lo que te llevas</div>"
        "<p style=\"font-size:14px;line-height:1.55;color:#c3c3bd;margin:0 0 12px\">"
        "Te dejamos dos libros de ejemplo (perfil ficticio) para que veas exactamente lo que recibir&iacute;as:</p>"
        "<p style=\"margin:0 0 9px\"><a href=\"https://diagnostico.adaptafamilyoffice.com/muestra-avanzado.pdf\" "
        "style=\"color:#fdd731;font-weight:700;text-decoration:none\">&#8595;&nbsp; Ver el informe Avanzado de ejemplo (PDF)</a></p>"
        "<p style=\"margin:0\"><a href=\"https://diagnostico.adaptafamilyoffice.com/muestra-pareja.pdf\" "
        "style=\"color:#fdd731;font-weight:700;text-decoration:none\">&#8595;&nbsp; Ver el libro de Pareja de ejemplo (PDF)</a></p>"
        "</div>"
        "<div style=\"text-align:center;margin:24px 0 8px\">"
        "<a href=\"https://diagnostico.adaptafamilyoffice.com/inicio.html\" "
        "style=\"display:inline-block;background:#fdd731;color:#101014;text-decoration:none;"
        "font-weight:700;font-size:16px;padding:14px 26px;border-radius:12px\">"
        "Quiero mi diagn&oacute;stico completo &rarr;</a></div>"
        "<p style=\"font-size:13px;line-height:1.55;color:#8b8b90;margin:12px 0 0\">"
        "Empiezas viendo tu adelanto gratis, con tus cifras reales. Solo pagas si quieres el libro completo.</p>"
        + baja_foot +
        "</div>"
    ) % (saludo, arq)
    return {"from": RESEND_FROM, "to": None, "reply_to": fe,
            "subject": "%s \u2014 tu arquetipo del dinero \u00b7 Adapta" % arq,
            "html": html,
            "headers": hdrs}

_IDX_TXT = {
    "Seguridad": ("Tu red de emergencia es lo que m&aacute;s flojea: si algo se tuerce, no hay colch&oacute;n detr&aacute;s.",
                  "Calcula tu gasto real de un mes y abre hoy una cuenta separada solo para el colch&oacute;n. La meta: 6 meses de gastos. "
                  "Empieza con una transferencia autom&aacute;tica el d&iacute;a que cobras, aunque sea peque&ntilde;a."),
    "H\u00e1bito": ("Tu d&iacute;a a d&iacute;a es lo que m&aacute;s flojea: lo que entra y sale cada mes no est&aacute; jugando a tu favor.",
                  "Mira tus &uacute;ltimos 3 extractos y suma lo que se fue sin decidirlo. Ponle nombre a ese dinero y autom&aacute;tiza que "
                  "una parte vaya al ahorro antes de gastar, no lo que sobre."),
    "Futuro": ("Tu futuro es lo que m&aacute;s flojea: hoy aguantas, pero nada est&aacute; construyendo lo que viene.",
               "Ponle n&uacute;mero a tu libertad: cu&aacute;nto capital necesitas para no depender de un sueldo. Sin esa cifra, "
               "ahorrar es un deseo; con ella, es un plan con fecha."),
}

def _build_indice_email(arq, nombre="", unsub=""):
    """Email del Indice de Salud Financiera (nota gratis). arq = 'indice:<nota>:<pilar>[:<origen>]'."""
    partes = (arq or "").split(":")
    nota = partes[1] if len(partes) > 1 else ""
    pilar = partes[2] if len(partes) > 2 else ""
    saludo = ("Hola %s," % nombre.strip().split()[0]) if (nombre or "").strip() else "Hola,"
    que, hacer = _IDX_TXT.get(pilar, ("", ""))
    cuerpo = (
        "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:0\">Tu &Iacute;ndice de Salud Financiera es "
        "<b style=\"color:#fdd731;font-size:20px\">%s/100</b>.</p>"
        "<div style=\"margin:18px 0 4px;padding:16px 18px;background:#16161c;border-left:3px solid #fdd731;border-radius:10px\">"
        "<div style=\"font-size:11px;letter-spacing:1.5px;text-transform:uppercase;color:#fdd731;font-weight:700\">Tu punto m&aacute;s d&eacute;bil: %s</div>"
        "<p style=\"font-size:15px;line-height:1.6;color:#e9e9e6;margin:8px 0 0\">%s</p>"
        "<p style=\"font-size:15px;line-height:1.6;color:#e9e9e6;margin:10px 0 0\"><b>Qu&eacute; har&iacute;a esta semana:</b> %s</p></div>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:18px 0 0\">"
        "Tu nota dice <b style=\"color:#fff\">d&oacute;nde est&aacute;s</b>. No dice <b style=\"color:#fff\">cu&aacute;nto te est&aacute; costando</b>. "
        "El diagn&oacute;stico completo trabaja con tus cifras reales y te devuelve cu&aacute;nto se te escapa al a&ntilde;o, tu N&uacute;mero "
        "de Libertad, cu&aacute;ndo llegas y tu hoja de ruta a 90 d&iacute;as.</p>"
    ) % (saludo, nota or "&mdash;", pilar or "&mdash;", que, hacer)
    cuerpo += _tiers_html()
    fe = _from_email(RESEND_FROM)
    hdrs = ({"List-Unsubscribe": "<%s/api/baja?t=%s>" % (_BAJA_BASE, unsub), "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
            if unsub else {"List-Unsubscribe": "<mailto:%s?subject=BAJA>" % fe})
    return {"from": RESEND_FROM, "to": None, "reply_to": fe,
            "subject": "Tu nota: %s/100 \u2014 y tu punto m\u00e1s d\u00e9bil \u00b7 Adapta" % (nota or "?"),
            "html": _lead_wrap(cuerpo, unsub, "el \u00cdndice de Salud Financiera"), "headers": hdrs}

def _calc_params(arq):
    """'calc:ed-ep-go-pe-ca-ah[:origen]' -> dict con las 6 cifras (o None si no son validas)."""
    try:
        v = [float(x) for x in (arq or "").split(":")[1].split("-")]
        if len(v) != 6:
            return None
        ed, ep, go, pe, ca, ah = v
        if not (18 <= ed <= 80 and ed < ep <= 80 and 0 < go <= 100000 and 0 <= pe <= 20000 and 0 <= ca <= 1e8 and 0 <= ah <= 1e6):
            return None
        return {"ed": int(ed), "ep": int(ep), "go": go, "pe": pe, "ca": ca, "ah": ah}
    except Exception:
        return None

def _miles(n):
    try:
        return "{:,.0f}".format(float(n)).replace(",", ".")
    except Exception:
        return str(n)

def _build_calc_email(arq, nombre="", unsub=""):
    """Email con los resultados de la calculadora de la portada. Recalcula con el MISMO motor del informe."""
    saludo = ("Hola %s," % nombre.strip().split()[0]) if (nombre or "").strip() else "Hola,"
    pr = _calc_params(arq)
    bloque = ""
    enlace = "https://diagnostico.adaptafamilyoffice.com/inicio.html?de=email-calc#anios"
    if pr:
        enlace = ("https://diagnostico.adaptafamilyoffice.com/inicio.html?c=%d-%d-%d-%d-%d-%d&de=email-calc#calc"
                  % (pr["ed"], pr["ep"], pr["go"], pr["pe"], pr["ca"], pr["ah"]))
        try:
            ex = mfv3.analizar_expectativas(pr["go"], pr["pe"], pr["ca"], pr["ah"], pr["ep"] - pr["ed"], 5.0, edad=pr["ed"]) or {}
        except Exception:
            ex = {}
        N = ex.get("numero_libertad") or 0
        if N:
            an = ex.get("anios_reales")
            llega = (pr["ed"] + an) if an is not None else None
            if llega is None or llega > 95:
                frase = "A tu ritmo actual <b style=\"color:#ff6b7a\">no reúnes ese capital antes de los 95</b>. No es una condena: es que falta un plan."
            elif llega > pr["ep"]:
                frase = ("Quieres parar a los <b>%d</b>. A tu ritmo llegas a los <b>%d</b>: <b style=\"color:#ff6b7a\">%d años más trabajando por dinero</b> de lo que te gustaría."
                         % (pr["ep"], llega, llega - pr["ep"]))
            else:
                frase = "Vas por delante: llegas a los <b>%d</b>, antes de los %d. Ahora toca protegerlo." % (llega, pr["ep"])
            bloque = (
                "<div style=\"margin:18px 0 4px;padding:18px;background:#16161c;border-left:3px solid #fdd731;border-radius:10px\">"
                "<div style=\"font-size:11px;letter-spacing:1.5px;text-transform:uppercase;color:#fdd731;font-weight:700\">Tu Número de Libertad</div>"
                "<div style=\"font-size:30px;font-weight:800;color:#fff;margin:6px 0 4px\">%s &euro;</div>"
                "<div style=\"font-size:13px;color:#a9a9a4\">Lo tienes cubierto al %s %% &middot; te faltan %s &euro;</div>"
                "<p style=\"font-size:15px;line-height:1.6;color:#e9e9e6;margin:12px 0 0\">%s</p></div>"
                "<p style=\"font-size:12px;color:#8b8b90;margin:8px 0 0\">Con lo que pusiste: %d años, quieres parar a los %d, vida de %s &euro;/mes, pensión %s &euro;/mes, "
                "%s &euro; ahorrados e invertidos y %s &euro;/mes de ahorro.</p>"
            ) % (_miles(N), ex.get("pct_cubierto", 0), _miles(ex.get("brecha_renta", 0)), frase,
                 pr["ed"], pr["ep"], _miles(pr["go"]), _miles(pr["pe"]), _miles(pr["ca"]), _miles(pr["ah"]))
    cuerpo = (
        "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:0\">Aquí tienes lo que calculaste en nuestra web.</p>"
        "%s"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:18px 0 0\">"
        "La calculadora te da <b style=\"color:#fff\">una edad</b>. Tu diagnóstico te da <b style=\"color:#fff\">el porqué y el cómo</b>: "
        "lo que te cuesta no actuar, tu punto ciego, las 3 decisiones que más mueven tu número y tu hoja de ruta a 90 días.</p>"
        "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd;margin:12px 0 0\">Empiezas gratis y ves un adelanto con tus cifras. "
        "Solo pagas si quieres tu informe completo.</p>"
        "<p style=\"text-align:center;margin:20px 0 0\"><a href=\"%s\" style=\"color:#fdd731;font-size:14px\">Volver a mi cálculo &rarr;</a></p>"
        "<p style=\"font-size:11px;color:#6b6b66;margin:14px 0 0\">Cálculo orientativo con supuestos generales (rentabilidad real del 5 %%, retirada del 3–3,5 %%, horizonte hasta los 95, pensión desde los 67). No es una recomendación ni asesoramiento.</p>"
    ) % (saludo, bloque, enlace)
    cuerpo += _tiers_html()
    fe = _from_email(RESEND_FROM)
    hdrs = ({"List-Unsubscribe": "<%s/api/baja?t=%s>" % (_BAJA_BASE, unsub), "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
            if unsub else {"List-Unsubscribe": "<mailto:%s?subject=BAJA>" % fe})
    return {"from": RESEND_FROM, "to": None, "reply_to": fe,
            "subject": "Tus resultados: tu Número de Libertad · Adapta",
            "html": _lead_wrap(cuerpo, unsub, "la calculadora de libertad"), "headers": hdrs}

@app.post("/api/lead")
def lead(payload: LeadPayload):
    """Captura de lead del test de arquetipo gratuito. Todo failsafe: nunca lanza excepcion al cliente.
    Guarda el lead y, si hay RESEND_API_KEY, le envia su arquetipo por email."""
    email = (payload.email or "").strip()
    # 1) Validar email
    try:
        valido = _email_valido(email)
    except Exception:
        valido = ("@" in email) and ("." in email)
    if not valido:
        return {"ok": False, "reason": "email_invalido"}
    arquetipo = (payload.arquetipo or "").strip()
    nombre = (payload.nombre or "").strip()
    consent = 1 if getattr(payload, "consent", False) else 0
    unsub_token = uuid.uuid4().hex
    ahora_iso = datetime.datetime.utcnow().isoformat()
    # 2) Guardar el lead (failsafe: nunca rompe)
    try:
        with db() as c:
            _ensure_leads_table(c)
            c.execute("INSERT INTO leads (email, arquetipo, nombre, creado, paso, paso_fecha, consent, consent_fecha, unsub_token) VALUES (?,?,?,?,?,?,?,?,?)",
                      (email, arquetipo, nombre, ahora_iso, 1, ahora_iso, consent, ahora_iso if consent else None, unsub_token))
    except Exception as e:
        print("[lead] no se pudo guardar el lead:", repr(e))
    # 3) Enviar email con su arquetipo (failsafe)
    if RESEND_API_KEY:
        try:
            msg = (_build_indice_email(arquetipo, nombre, unsub_token) if arquetipo.startswith("indice:")
                   else _build_calc_email(arquetipo, nombre, unsub_token) if arquetipo.startswith("calc:")
                   else _build_lead_email(arquetipo, nombre, unsub_token))
            msg["to"] = [email]
            status, _body = _resend_post(msg)
            if not (200 <= status < 300):
                print("[lead] envio Resend no-2xx:", status)
                return {"ok": False, "reason": "envio_fallido"}
        except Exception as e:
            print("[lead] fallo enviando email:", repr(e))
            return {"ok": False, "reason": "envio_fallido"}
    # 3b) Aviso interno a Adapta de cada nuevo lead (failsafe, no afecta la respuesta)
    if RESEND_API_KEY:
        try:
            _resend_post({"from": RESEND_FROM, "to": [NOTIFY_EMAIL],
                          "subject": ("Nuevo lead (Indice de salud): %s" if arquetipo.startswith("indice:") else "Nuevo lead (calculadora portada): %s" if arquetipo.startswith("calc:") else "Nuevo lead (test arquetipo): %s") % (arquetipo or "-"),
                          "html": "<p><b>Nuevo lead del test gratuito</b></p><p>Email: <b>%s</b><br>Arquetipo: %s<br>Nombre: %s</p>" % (email, arquetipo or "-", nombre or "-")})
        except Exception as e:
            print("[lead] aviso interno fallo:", repr(e))
    # 4) Siempre devolvemos un objeto controlado
    return {"ok": True}


@app.get("/api/baja", response_class=HTMLResponse)
@app.post("/api/baja", response_class=HTMLResponse)
def baja(t: str = ""):
    """Baja en un clic (LSSI/RGPD). Marca el lead como baja por su token opaco. Failsafe:
    responde siempre 200 con pagina de confirmacion, tanto al clic (GET) como al one-click (POST)."""
    if t:
        try:
            with db() as c:
                _ensure_leads_table(c)
                c.execute("UPDATE leads SET baja=1, baja_fecha=? WHERE unsub_token=?",
                          (datetime.datetime.utcnow().isoformat(), t))
        except Exception as e:
            print("[baja] error:", repr(e))
    pagina = (
        "<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Baja confirmada &middot; Adapta</title></head>"
        "<body style=\"margin:0;background:#06070d;color:#f4f4f5;font-family:Arial,Helvetica,sans-serif;"
        "display:flex;min-height:100vh;align-items:center;justify-content:center;text-align:center\">"
        "<div style=\"max-width:440px;padding:36px 26px\">"
        "<div style=\"font-weight:800;font-size:22px;letter-spacing:.5px\">ADAPTA "
        "<span style=\"color:#FDD731;font-size:12px\">family office</span></div>"
        "<h1 style=\"font-size:22px;margin:26px 0 10px\">Te has dado de baja</h1>"
        "<p style=\"color:#94a3b8;font-size:15px;line-height:1.65\">No volver&aacute;s a recibir nuestras "
        "comunicaciones. Respetamos tu decisi&oacute;n; puedes pedir la supresi&oacute;n de tus datos cuando quieras.</p>"
        "<p style=\"color:#6b6b66;font-size:12px;margin-top:22px\">Si fue un error, escribe a %s.</p>"
        "</div></body></html>" % _from_email(RESEND_FROM)
    )
    return HTMLResponse(content=pagina, status_code=200)


def _ensure_leads_table(c):
    """Crea la tabla de leads y anade columnas de seguimiento si faltan (failsafe)."""
    c.execute("CREATE TABLE IF NOT EXISTS leads (email TEXT, arquetipo TEXT, nombre TEXT, creado TEXT)")
    cols = [r["name"] for r in c.execute("PRAGMA table_info(leads)")]
    for col, ddl in [("paso", "INTEGER"), ("paso_fecha", "TEXT"), ("oculto", "INTEGER"),
                     ("consent", "INTEGER"), ("consent_fecha", "TEXT"),
                     ("baja", "INTEGER"), ("baja_fecha", "TEXT"), ("unsub_token", "TEXT")]:
        if col not in cols:
            c.execute("ALTER TABLE leads ADD COLUMN %s %s" % (col, ddl))


def _ensure_tally_table(c):
    """Conteo anonimo de arquetipos (sin datos personales): solo nombre + codigo + total."""
    c.execute("CREATE TABLE IF NOT EXISTS arq_tally (nombre TEXT PRIMARY KEY, codigo TEXT, n INTEGER DEFAULT 0)")


def _lead_wrap(cuerpo_html, unsub="", origen="el test del arquetipo del dinero"):
    baja_url = ("%s/api/baja?t=%s" % (_BAJA_BASE, unsub)) if unsub else ""
    baja_linea = ("<br>Si no quieres recibir m&aacute;s, <a href=\"%s\" style=\"color:#6b6b66;text-decoration:underline\">date de baja aqu&iacute;</a>." % baja_url) if baja_url else ""
    return ("<div style=\"font-family:Arial,Helvetica,sans-serif;max-width:560px;margin:0 auto;"
            "background:#101014;color:#e9e9e6;border-radius:16px;padding:32px 28px\">"
            "<div style=\"font-weight:800;font-size:20px;letter-spacing:.5px\">ADAPTA "
            "<span style=\"color:#fdd731;font-size:12px;font-weight:600\">family office</span></div>"
            + cuerpo_html +
            "<div style=\"text-align:center;margin:28px 0 8px\">"
            "<a href=\"https://diagnostico.adaptafamilyoffice.com/inicio.html\" "
            "style=\"display:inline-block;background:#fdd731;color:#101014;text-decoration:none;"
            "font-weight:700;font-size:16px;padding:14px 26px;border-radius:12px\">"
            "Quiero mi diagnostico completo &rarr;</a></div>"
            "<p style=\"font-size:11.5px;color:#6b6b66;margin-top:24px;border-top:1px solid #2a2a30;padding-top:14px;line-height:1.6\">"
            "Adapta Family Office &middot; Diagnostico psicofinanciero confidencial. "
            "Recibes esto porque hiciste " + origen + "." + baja_linea + "</p></div>")


def _build_lead_followup(arquetipo, nombre, paso, unsub=""):
    """Correo de seguimiento (nurturing). paso=2 (dia 2) o paso=3 (dia 4). Funcion pura."""
    arq = (arquetipo or "").strip() or "tu arquetipo"
    saludo = ("Hola %s," % nombre.strip().split()[0]) if (nombre or "").strip() else "Hola,"
    _es_idx = arq.startswith("indice:")
    _es_calc = arq.startswith("calc:")
    if paso == 2 and _es_calc:
        asunto = "Laura ten\u00eda 57.000 \u20ac ahorrados. Le faltaban 31 a\u00f1os"
        cuerpo = (
            "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Te cuento qu&eacute; descubri&oacute; Laura, el <b style=\"color:#fff\">perfil de ejemplo</b> "
            "de nuestro informe de muestra, porque se parece a lo que le pasa a mucha gente.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Su N&uacute;mero de Libertad era <b style=\"color:#fff\">909.480 &euro;</b>. "
            "Ten&iacute;a 57.000 &euro;: un 6 %%. A su ritmo, <b style=\"color:#ff6b7a\">31 a&ntilde;os</b> para llegar.</p>"
            "<div style=\"margin:16px 0;padding:16px 18px;background:#16161c;border-left:3px solid #fdd731;border-radius:10px;font-size:15px;line-height:1.7;color:#e9e9e6\">"
            "<b style=\"color:#fdd731\">Sus 3 decisiones, ordenadas por euros:</b><br>"
            "1. Recortar el gasto un 10 %%: su n&uacute;mero bajaba 133.848 &euro;.<br>"
            "2. Recortar, ahorrar m&aacute;s y parar 2 a&ntilde;os despu&eacute;s: <b>5 a&ntilde;os antes</b>.<br>"
            "3. Ahorrar 200 &euro; m&aacute;s al mes: <b>3 a&ntilde;os antes</b>.</div>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Su punto ciego no era cu&aacute;nto ganaba: era <b style=\"color:#fff\">el precio de su estatus</b>, "
            "gasto que crec&iacute;a con el sueldo sin que nadie lo decidiera.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Tus cifras no son las suyas. Tu diagn&oacute;stico te dice cu&aacute;les son tus 3 decisiones. "
            "Empiezas gratis y ves un adelanto antes de pagar nada.</p>") % saludo
    elif paso == 3 and _es_calc:
        asunto = "Lo que Laura hizo en sus primeras 72 horas"
        cuerpo = (
            "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Seguimos con Laura, el perfil de ejemplo de nuestro informe. "
            "Su hoja de ruta a 90 d&iacute;as no era una lista de buenos prop&oacute;sitos, sino tres fases con casillas:</p>"
            "<div style=\"margin:16px 0;padding:16px 18px;background:#16161c;border-left:3px solid #fdd731;border-radius:10px;font-size:15px;line-height:1.7;color:#e9e9e6\">"
            "<b style=\"color:#fdd731\">72 horas &middot; cortafuegos:</b> presupuesto simple de tres cajas (fijos, variables y ahorro).<br>"
            "<b style=\"color:#fdd731\">D&iacute;as 4&ndash;30 &middot; estructura:</b> automatizar el reparto el d&iacute;a que cobra y probar un mes sin un gasto de imagen.<br>"
            "<b style=\"color:#fdd731\">D&iacute;as 31&ndash;90 &middot; expansi&oacute;n:</b> completar su colch&oacute;n de 6 meses (17.400 &euro;) y poner a trabajar el resto.</div>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">Nada de eso es complicado. Lo dif&iacute;cil es saber <b style=\"color:#fff\">qu&eacute; toca primero en tu caso</b>. "
            "Eso es lo que te da tu diagn&oacute;stico: respondes gratis, ves un adelanto con tus cifras y solo pagas si quieres el informe completo.</p>") % saludo
    elif paso == 2 and _es_idx:
        asunto = "Tu nota es el s\u00edntoma. Esto es la causa"
        cuerpo = (
            "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "Hace dos d&iacute;as viste tu nota. La nota es el term&oacute;metro: te dice si hay fiebre. No te dice de d&oacute;nde viene "
            "ni cu&aacute;nto te est&aacute; costando cada mes que sigue igual.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "El diagn&oacute;stico completo es la radiograf&iacute;a: con tus cifras reales, tu N&uacute;mero de Libertad, las decisiones "
            "que m&aacute;s lo mueven y tu hoja de ruta a 90 d&iacute;as.</p>") % saludo
    elif paso == 2:
        asunto = "Lo que %s no te deja ver" % arq
        cuerpo = (
            "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "Cada arquetipo tiene una fuerza &mdash; y un punto ciego que se repite en cada decision de dinero. "
            "El de <b style=\"color:#fdd731\">%s</b> no es la excepcion.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "Ese patron no se ve solo: es justo lo que tu mente evita mirar. Por eso buenos numeros conviven a veces con "
            "malas decisiones, y al reves. No es cuestion de cuanto ganas &mdash; es como decides.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "El diagnostico completo pone tu punto ciego sobre la mesa, con tus cifras reales, y te da el plan para "
            "neutralizarlo en los proximos 90 dias.</p>") % (saludo, arq)
    else:
        asunto = "La diferencia nunca fue el dinero"
        cuerpo = (
            "<h1 style=\"font-size:22px;line-height:1.3;margin:24px 0 8px\">%s</h1>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "He visto a gente ganar mucho y vivir con angustia. Y a familias normales conquistar la vida que "
            "planificaron, el dia que dejaron de huir de sus numeros.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "Tu diagnostico completo arranca <b style=\"color:#fdd731\">desde 19&nbsp;&euro;</b> "
            "&mdash; y empiezas gratis, viendo un adelanto con tus cifras. Solo pagas si quieres el libro entero.</p>"
            "<p style=\"font-size:15px;line-height:1.6;color:#c3c3bd\">"
            "Hoy te toca a ti: dar el primer paso, o seguir huyendo.</p>") % saludo
    if paso != 2:
        cuerpo = cuerpo + _tiers_html()
    fe = _from_email(RESEND_FROM)
    hdrs = ({"List-Unsubscribe": "<%s/api/baja?t=%s>" % (_BAJA_BASE, unsub), "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
            if unsub else {"List-Unsubscribe": "<mailto:%s?subject=BAJA>" % fe})
    return {"from": RESEND_FROM, "to": None, "reply_to": fe, "subject": asunto,
            "html": _lead_wrap(cuerpo, unsub, ("el \u00cdndice de Salud Financiera" if _es_idx else "la calculadora de libertad" if _es_calc else "el test del arquetipo del dinero")), "headers": hdrs}


@app.get("/api/leads")
def leads_list(key: str = ""):
    """Panel privado de leads. Requiere ?key=ADMIN_KEY."""
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="no autorizado")
    filas = []
    try:
        with db() as c:
            _ensure_leads_table(c)
            for r in c.execute("SELECT email, arquetipo, nombre, creado, paso FROM leads WHERE (oculto IS NULL OR oculto=0) ORDER BY creado DESC LIMIT 1000"):
                filas.append({"email": r["email"], "arquetipo": r["arquetipo"], "nombre": r["nombre"],
                              "creado": r["creado"], "paso": r["paso"]})
    except Exception as e:
        print("[leads] error listando:", repr(e))
    return {"total": len(filas), "leads": filas}


@app.post("/api/arq-tally")
def arq_tally(payload: TallyPayload):
    """Incrementa el contador anonimo de un arquetipo al terminar el test. Sin datos personales. Failsafe."""
    nombre = (payload.arquetipo or "").strip()
    codigo = (payload.codigo or "").strip()
    if not nombre or len(nombre) > 40:
        return {"ok": False}
    try:
        with db() as c:
            _ensure_tally_table(c)
            c.execute("INSERT INTO arq_tally (nombre, codigo, n) VALUES (?,?,1) "
                      "ON CONFLICT(nombre) DO UPDATE SET n=n+1, codigo=excluded.codigo", (nombre, codigo))
    except Exception as e:
        print("[tally] no se pudo contar:", repr(e))
    return {"ok": True}


@app.get("/api/arq-stats")
def arq_stats():
    """Distribucion publica y anonima de los 16 arquetipos (para el mapa compartible). Sin auth ni datos personales."""
    items = []
    total = 0
    try:
        with db() as c:
            _ensure_tally_table(c)
            for r in c.execute("SELECT nombre, codigo, n FROM arq_tally"):
                if not r["nombre"] or r["nombre"].startswith("__"):
                    continue  # excluir marcadores internos
                items.append({"nombre": r["nombre"], "codigo": r["codigo"], "n": r["n"] or 0})
        total = sum(x["n"] for x in items)
        for x in items:
            x["pct"] = round(100.0 * x["n"] / total, 1) if total else 0.0
        items.sort(key=lambda x: -x["n"])
    except Exception as e:
        print("[stats] error:", repr(e))
    return {"total": total, "items": items}


@app.get("/api/cron/nurture")
def cron_nurture(key: str = ""):
    """Envia los correos de seguimiento que tocan (paso 2 a >=2 dias, paso 3 a >=4 dias).
    Llamar 1 vez al dia. Requiere ?key=ADMIN_KEY. Failsafe."""
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="no autorizado")
    if not RESEND_API_KEY:
        return {"ok": False, "reason": "sin_resend"}
    ahora = datetime.datetime.utcnow()
    enviados = {"paso2": 0, "paso3": 0}
    pendientes = []
    try:
        with db() as c:
            _ensure_leads_table(c)
            for r in c.execute("SELECT rowid, email, arquetipo, nombre, creado, paso, unsub_token FROM leads WHERE (baja IS NULL OR baja<>1) AND (oculto IS NULL OR oculto=0)"):
                try:
                    creado = datetime.datetime.fromisoformat(r["creado"])
                except Exception:
                    continue
                dias = (ahora - creado).total_seconds() / 86400.0
                paso = r["paso"] or 1
                if paso < 2 and dias >= 2:
                    pendientes.append((r["rowid"], r["email"], r["arquetipo"], r["nombre"], 2, r["unsub_token"]))
                elif paso < 3 and dias >= 4:
                    pendientes.append((r["rowid"], r["email"], r["arquetipo"], r["nombre"], 3, r["unsub_token"]))
    except Exception as e:
        print("[nurture] error leyendo leads:", repr(e))
        return {"ok": False, "reason": "db"}
    for rowid, email, arquetipo, nombre, paso, unsub in pendientes:
        try:
            msg = _build_lead_followup(arquetipo, nombre, paso, unsub)
            msg["to"] = [email]
            status, _b = _resend_post(msg)
            if 200 <= status < 300:
                with db() as c:
                    c.execute("UPDATE leads SET paso=?, paso_fecha=? WHERE rowid=?",
                              (paso, datetime.datetime.utcnow().isoformat(), rowid))
                enviados["paso%d" % paso] += 1
        except Exception as e:
            print("[nurture] fallo enviando a", email, repr(e))
    return {"ok": True, "enviados": enviados, "candidatos": len(pendientes)}


@app.get("/api/leads/hide")
def leads_hide(key: str = "", like: str = ""):
    """Oculta (soft-delete reversible) leads cuyo email contenga 'like'. Requiere ?key=ADMIN_KEY."""
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="no autorizado")
    if not like:
        return {"ok": False, "reason": "sin_patron"}
    n = 0
    try:
        with db() as c:
            _ensure_leads_table(c)
            cur = c.execute("UPDATE leads SET oculto=1 WHERE email LIKE ?", ("%" + like + "%",))
            n = cur.rowcount
    except Exception as e:
        print("[leads_hide]", repr(e)); return {"ok": False}
    return {"ok": True, "ocultados": n}


@app.post("/api/checkout/{session_id}")
def checkout(session_id: str, consent: int = 0, codigo: str = ""):
    """Crea una sesion de Stripe Checkout para esta sesion concreta y devuelve la URL de pago.
    Inyecta client_reference_id=session_id (lo que el webhook usa para marcar pagado) y habilita
    el campo de codigo promocional (cupon ADAPTA100). Degrada con elegancia si falta la clave."""
    if not STRIPE_SECRET_KEY:
        raise HTTPException(503, "Pago no configurado: falta STRIPE_SECRET_KEY en el servidor.")
    with db() as c:
        row = c.execute("SELECT email,nombre,tier,pagado,respuestas FROM sesiones WHERE id=?", (session_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Sesion no encontrada.")
    if row["respuestas"] in (None, "{}", ""):
        raise HTTPException(409, "Completa el cuestionario antes de pagar.")
    if row["pagado"]:
        return {"url": None, "ya_pagado": True, "report_url": "/api/report/%s" % session_id}
    # Registro del consentimiento de entrega inmediata (renuncia al desistimiento), sello servidor.
    if consent:
        try:
            with db() as c:
                c.execute("UPDATE sesiones SET consent_pago_fecha=? WHERE id=?",
                          (datetime.datetime.utcnow().isoformat(), session_id))
        except Exception:
            pass
    tier = row["tier"] or 2
    if tier == 3 and os.environ.get("PAREJA_ACTIVA", "") != "1":
        # En el plan gratis los datos se borran al reiniciar y la pareja puede responder dias despues:
        # no se cobra algo que podria no entregarse. Se reactiva con PAREJA_ACTIVA=1 (con disco persistente).
        raise HTTPException(409, "El diagnóstico de pareja se prepara bajo petición: escríbenos por WhatsApp al +34 683 34 35 31.")
    precio = PRECIOS.get(tier, PRECIOS[2])
    nombre_prod = "ITAP - %s" % TIER_NOMBRE.get(tier, "Diagnostico")
    sep = "&" if ("?" in PUBLIC_BASE_URL) else "?"
    # Incluimos {CHECKOUT_SESSION_ID} (Stripe lo sustituye al volver) para poder VERIFICAR
    # el pago en el servidor sin depender del webhook.
    success_url = "%s%ssid=%s&paid=1&cs={CHECKOUT_SESSION_ID}" % (PUBLIC_BASE_URL, sep, session_id)
    cancel_url = "%s%ssid=%s&paid=0" % (PUBLIC_BASE_URL, sep, session_id)
    try:
        import stripe
        stripe.api_key = STRIPE_SECRET_KEY
        # Usar el Price REAL de Stripe que coincida con el importe del tier (19/39/54 €),
        # para que el cupon QCADAPTA (restringido a esos productos) aplique. Si no hay match,
        # crea un precio al vuelo (retrocompatible).
        line_item = None
        try:
            for p in stripe.Price.list(active=True, currency="eur", limit=100, expand=["data.product"]).data:
                if int((p.unit_amount or 0)) != precio:
                    continue
                prod = p.product
                pname = (prod if isinstance(prod, str) else getattr(prod, "name", "")) or ""
                # Saltar los productos creados al vuelo por versiones anteriores (empiezan por "ITAP"),
                # para quedarnos con el producto REAL del catalogo (al que aplica el cupon).
                if pname.strip().upper().startswith("ITAP"):
                    continue
                nombre_prod = pname or nombre_prod
                line_item = {"price": p.id, "quantity": 1}
                break
        except Exception as _e:
            line_item = None
        if not line_item:
            line_item = {"price_data": {"currency": "eur", "unit_amount": precio,
                                        "product_data": {"name": nombre_prod,
                                                         "description": "Diagnostico psicofinanciero personalizado (PDF)."}},
                         "quantity": 1}
        _discount = None
        _cod = (codigo or "").strip()
        if _cod:
            # Si el cliente TRAE un codigo y no es valido, hay que DECIRSELO. Antes se
            # ignoraba en silencio y se le mostraba el precio completo: alguien a quien
            # habias prometido el diagnostico gratis se encontraba con 39 EUR y sin
            # explicacion. Eso es peor que un error: parece un engano.
            try:
                _pcs = stripe.PromotionCode.list(code=_cod, active=True, limit=1).data
            except Exception as _ec:
                raise HTTPException(502, "No se pudo comprobar el código promocional: %s" % _ec)
            if not _pcs:
                raise HTTPException(422, "El código '%s' no existe, ha caducado o ya se ha agotado. "
                                         "Escríbenos y te damos uno nuevo." % _cod)
            _pc = _pcs[0]
            # Limite de canjes del propio codigo (no del cupon): si esta agotado, Stripe
            # lo rechazaria mas tarde con un error opaco en mitad del checkout.
            try:
                _max = getattr(_pc, "max_redemptions", None)
                _usados = getattr(_pc, "times_redeemed", 0) or 0
                if _max and _usados >= _max:
                    raise HTTPException(422, "El código '%s' ya se ha usado el máximo de veces permitido. "
                                             "Escríbenos y te damos uno nuevo." % _cod)
            except HTTPException:
                raise
            except Exception:
                pass
            _discount = [{"promotion_code": _pc.id}]
        _kwargs = dict(
            mode="payment",
            line_items=[line_item],
            client_reference_id=session_id,
            customer_email=(row["email"] or None),
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={"session_id": session_id, "tier": str(tier)},
        )
        if _discount:
            _kwargs["discounts"] = _discount
        else:
            _kwargs["allow_promotion_codes"] = True
        cs = stripe.checkout.Session.create(**_kwargs)
        return {"url": cs.url, "_prod": nombre_prod, "_li": ("price" if "price" in line_item else "inline"), "_cod": bool(_discount)}
    except HTTPException:
        # Los errores YA explicados (codigo invalido -> 422) se devuelven tal cual. Antes este
        # except general los convertia en 502 y el cliente veia "error 502" en vez del motivo.
        raise
    except Exception as e:
        raise HTTPException(502, "No se pudo crear el pago: %s" % e)

@app.post("/api/verify/{session_id}")
def verify_payment(session_id: str, background_tasks: BackgroundTasks, cs: str = ""):
    """Verifica el pago directamente con Stripe (sin depender del webhook). Marca pagado si la
    sesion de checkout esta completada o pagada (incluye 0 EUR con cupon: 'no_payment_required').
    Al confirmar el pago, envia el libro por email en segundo plano (comprador + aviso a Adapta)."""
    if not STRIPE_SECRET_KEY or not cs:
        return {"pagado": False, "reason": "sin_datos"}
    try:
        import stripe
        stripe.api_key = STRIPE_SECRET_KEY
        s = stripe.checkout.Session.retrieve(cs)
        ok = (getattr(s, "status", "") == "complete") or (getattr(s, "payment_status", "") in ("paid", "no_payment_required"))
        ref = getattr(s, "client_reference_id", None)
        if ok and ref == session_id:
            with db() as c:
                c.execute("UPDATE sesiones SET pagado=1 WHERE id=?", (session_id,))
            try: background_tasks.add_task(enviar_copia, session_id)   # entrega aunque cierre la pestana
            except Exception: pass
            return {"pagado": True}
        return {"pagado": False, "reason": "no_completado"}
    except Exception as e:
        return {"pagado": False, "reason": "error_%s" % type(e).__name__}

@app.post("/api/stripe-webhook")
async def stripe_webhook(request: Request, background_tasks: BackgroundTasks):
    if not STRIPE_WEBHOOK_SECRET:
        return {"ok": False, "reason": "webhook_no_configurado"}
    payload = await request.body()
    sig = request.headers.get("stripe-signature", "")
    try:
        import stripe
        event = stripe.Webhook.construct_event(payload, sig, STRIPE_WEBHOOK_SECRET)
    except Exception:
        raise HTTPException(400, "Firma de webhook invalida")
    if event.get("type") == "checkout.session.completed":
        ref = (event.get("data", {}).get("object", {}) or {}).get("client_reference_id")
        if ref:
            with db() as c:
                c.execute("UPDATE sesiones SET pagado=1 WHERE id=?", (ref,))
            try: background_tasks.add_task(enviar_copia, ref)   # entrega garantizada via webhook
            except Exception: pass
    return {"ok": True}

@app.get("/api/report/{session_id}")
def report(session_id: str, background_tasks: BackgroundTasks):
    if STRIPE_WEBHOOK_SECRET:
        with db() as c:
            prow = c.execute("SELECT pagado FROM sesiones WHERE id=?", (session_id,)).fetchone()
        if not prow or not prow["pagado"]:
            raise HTTPException(402, "Pago requerido para acceder al informe.")
    path = os.path.join(REPORTS_DIR, "itap_%s.pdf" % session_id)
    if not os.path.exists(path):
      # Candado global: solo UNA generacion a la vez (evita pico de RAM por builds concurrentes).
      with _GEN_LOCK:
        if not os.path.exists(path):
          try:
            with db() as c:
                row = c.execute("SELECT email,nombre,tier,respuestas,datos,pareja_de,sexo,sintesis,perfil,es_inic FROM sesiones WHERE id=?", (session_id,)).fetchone()
            if not row or row["respuestas"] in (None, "{}"):
                raise HTTPException(404, "Informe no encontrado")
            if row["tier"] == 3 and not row["pareja_de"]:
                raise HTTPException(409, "Aun falta que tu pareja complete su parte.")
            if row["pareja_de"]:
                with db() as c:
                    prow = c.execute("SELECT email,nombre,respuestas,datos,perfil,sintesis FROM sesiones WHERE id=?", (row["pareja_de"],)).fetchone()
                if not prow or prow["respuestas"] in (None, "{}"):
                    raise HTTPException(409, "Aun falta que tu pareja complete su parte.")
                _tmp = path + ".building"
                # El INICIADOR (es_inic) va primero en el libro de pareja.
                if row["es_inic"]:
                    _en_proceso(generar_couple, _tmp, dict(row), dict(prow))
                else:
                    _en_proceso(generar_couple, _tmp, dict(prow), dict(row))
                os.replace(_tmp, path)   # escritura atomica: nadie lee un PDF a medias
            else:
                _resp = json.loads(row["respuestas"])
                _salud = _guardar_salud(session_id, _resp)
                _en_proceso(generar_pdf, session_id, row["email"], row["nombre"], _resp, json.loads(row["datos"]), row["tier"], baremo(_salud), row["sexo"])
          except HTTPException:
            raise
          except Exception as e:
            raise HTTPException(500, "Error regenerando informe: %s" % e)
          finally:
            _liberar_memoria()
    # El PDF ya existe aqui: enviamos el email en segundo plano (comprador + aviso a Adapta).
    # enviar_copia respeta 'notificado', asi que no duplica en re-descargas.
    try:
        background_tasks.add_task(enviar_copia, session_id)
    except Exception:
        pass
    return FileResponse(path, media_type="application/pdf", filename="Tu_Libro_Financiero_ITAP.pdf")

def _asegurar_pdf(session_id):
    path = os.path.join(REPORTS_DIR, "itap_%s.pdf" % session_id)
    if os.path.exists(path):
        return path
    with _GEN_LOCK:
        if os.path.exists(path):
            return path
        with db() as c:
            row = c.execute("SELECT email,nombre,tier,respuestas,datos,pareja_de,sexo,sintesis,perfil,es_inic FROM sesiones WHERE id=?", (session_id,)).fetchone()
        if not row or row["respuestas"] in (None, "{}"):
            return None
        if row["tier"] == 3 and not row["pareja_de"]:
            return None
        try:
            if row["pareja_de"]:
                with db() as c:
                    prow = c.execute("SELECT email,nombre,respuestas,datos,perfil,sintesis FROM sesiones WHERE id=?", (row["pareja_de"],)).fetchone()
                if not prow or prow["respuestas"] in (None, "{}"):
                    return None
                _tmp = path + ".building"
                if row["es_inic"]:
                    _en_proceso(generar_couple, _tmp, dict(row), dict(prow))
                else:
                    _en_proceso(generar_couple, _tmp, dict(prow), dict(row))
                os.replace(_tmp, path)
            else:
                _en_proceso(generar_pdf, session_id, row["email"], row["nombre"], json.loads(row["respuestas"]), json.loads(row["datos"]), row["tier"])
            return path if os.path.exists(path) else None
        except Exception:
            return None
        finally:
            _liberar_memoria()

def _plan_adjuntos(pdf_path):
    """Plan imprimible (<libro>_plan72.pdf) + recordatorios .ics a 1, 30 y 90 dias, si el libro los genero.
    Devuelve [(nombre, bytes)]. Nunca falla: si no hay plan, lista vacia."""
    out = []
    try:
        base = os.path.splitext(pdf_path)[0]
        if os.path.exists(base + "_plan72.pdf"):
            with open(base + "_plan72.pdf", "rb") as f:
                out.append(("Plan_72h_para_imprimir_Adapta.pdf", f.read()))
        if not os.path.exists(base + "_plan72.json"):
            return out
        with open(base + "_plan72.json", encoding="utf-8") as f:
            plan = json.load(f)
        fases = plan.get("fases") or []
        vos = bool(plan.get("vos"))
        def _txt(i):
            try:
                return " / ".join(fases[i]["acciones"])
            except Exception:
                return ""
        wa = "https://wa.me/34683343531"
        eventos = [(1, "Hoy toca: %s primer paso (Adapta)" % ("vuestro" if vos else "tu"),
                    (_txt(0) or "El primer paso de la Parte 1 de %s libro." % ("vuestro" if vos else "tu"))),
                   (30, "Revisión a 30 días de %s plan (Adapta)" % ("vuestro" if vos else "tu"),
                    "Fase 2: " + (_txt(1) or "estructura y automatización.") + " ¿Lo revisamos juntos? " + wa),
                   (90, "Revisión a 90 días de %s plan (Adapta)" % ("vuestro" if vos else "tu"),
                    "Fase 3: " + (_txt(2) or "poner el patrimonio a trabajar.") + " Mira cuántos lunes has ganado. ¿Lo revisamos juntos? " + wa)]
        def _esc(t):
            return str(t).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
        def _fold(line):
            b = line.encode("utf-8"); res = []
            while len(b) > 74:
                cut = 74
                while cut > 0 and (b[cut] & 0xC0) == 0x80:
                    cut -= 1
                res.append(b[:cut].decode("utf-8")); b = b" " + b[cut:]
            res.append(b.decode("utf-8"))
            return "\r\n".join(res)
        hoy = datetime.date.today()
        stamp = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        L = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Adapta Family Office//Diagnostico//ES", "CALSCALE:GREGORIAN", "METHOD:PUBLISH"]
        for dias, titulo, desc in eventos:
            d = hoy + datetime.timedelta(days=dias)
            L += ["BEGIN:VEVENT", "UID:%s@adaptafamilyoffice.com" % uuid.uuid4(), "DTSTAMP:" + stamp,
                  "DTSTART:%s" % d.strftime("%Y%m%dT090000"), "DTEND:%s" % d.strftime("%Y%m%dT093000"),
                  "SUMMARY:" + _esc(titulo), "DESCRIPTION:" + _esc(desc),
                  "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + _esc(titulo), "TRIGGER:PT0M", "END:VALARM",
                  "END:VEVENT"]
        L.append("END:VCALENDAR")
        out.append(("Recordatorios_Adapta.ics", ("\r\n".join(_fold(x) for x in L) + "\r\n").encode("utf-8")))
    except Exception as e:
        print("[PLAN72] adjuntos no generados: %s" % e, flush=True)
    return out


def _resend_email(asunto, html, pdf_bytes, filename, to=None, extra=None):
    _att = [{"filename": filename, "content": base64.b64encode(pdf_bytes).decode("ascii")}]
    for _fn, _by in (extra or []):
        try: _att.append({"filename": _fn, "content": base64.b64encode(_by).decode("ascii")})
        except Exception: pass
    payload = {
        "from": RESEND_FROM,
        "to": to or [NOTIFY_EMAIL],
        "subject": asunto,
        "html": html,
        "attachments": _att,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request("https://api.resend.com/emails", data=data, method="POST",
        headers={"Authorization": "Bearer %s" % RESEND_API_KEY, "Content-Type": "application/json",
                 "Accept": "application/json",
                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status, r.read().decode("utf-8", "ignore")

def _pdf_fallback(path, cliente, tier):
    """PDF de respaldo de 1 pagina: el cliente SIEMPRE recibe algo aunque la generacion del libro falle."""
    try:
        from reportlab.pdfgen import canvas
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        c=canvas.Canvas(path, pagesize=A4); W,H=A4
        c.setFillColorRGB(0.055,0.063,0.094); c.rect(0,0,W,H,fill=1,stroke=0)
        c.setFillColorRGB(0.91,0.78,0.38); c.setFont("Helvetica-Bold",22); c.drawString(26*mm,H-40*mm,"ADAPTA FAMILY OFFICE")
        c.setFillColorRGB(0.93,0.92,0.89); c.setFont("Helvetica-Bold",16); c.drawString(26*mm,H-56*mm,"Tu Libro Financiero esta en preparacion")
        c.setFont("Helvetica",11.5); c.setFillColorRGB(0.62,0.65,0.71)
        if tier==3:
            _lineas=["Hola %s,"%(cliente or ""),"","Tu pago se ha recibido correctamente.",
                "Recibireis vuestro Libro de Pareja por email en cuanto tu pareja complete su parte.","",
                "Si tras completarlo ambos no lo recibis en una hora, escribenos y te lo entregamos al instante:",
                "info@adaptafamilyoffice.com","","Gracias por confiar en Adapta Family Office."]
        else:
            _lineas=["Hola %s,"%(cliente or ""),"","Tu pago se ha recibido correctamente y tu informe se esta generando.",
                "Te lo enviaremos a este mismo correo en cuanto este listo (unos minutos).","",
                "Si en una hora no lo has recibido, escribenos y te lo entregamos al instante:",
                "info@adaptafamilyoffice.com","","Gracias por confiar en Adapta Family Office."]
        for i,ln in enumerate(_lineas):
            c.drawString(26*mm, H-76*mm-i*7*mm, ln)
        c.showPage(); c.save()
        return path if os.path.exists(path) else None
    except Exception:
        return None

def _enviar_resend(asunto, html, pdf_bytes, filename, to, reintentos=3, extra=None):
    """Envia por Resend con reintentos. Devuelve True si entrego."""
    import time
    for _i in range(reintentos):
        try:
            st,_=_resend_email(asunto, html, pdf_bytes, filename, to=to, extra=extra)
            if 200<=st<300: return True
        except Exception:
            pass
        time.sleep(2)
    return False

_ENVIANDO = set()
_ENVIO_LOCK = threading.Lock()
def enviar_copia(session_id):
    """Single-flight por sesion: una sola entrega a la vez. Evita el email duplicado
    a Adapta y la corrupcion de la tarjeta PNG por escritura concurrente del mismo fichero."""
    with _ENVIO_LOCK:
        if session_id in _ENVIANDO:
            return {"ok": True, "en_curso": True}
        _ENVIANDO.add(session_id)
    try:
        return _enviar_copia_impl(session_id)
    finally:
        with _ENVIO_LOCK:
            _ENVIANDO.discard(session_id)
        _liberar_memoria()   # la tarjeta PNG y los adjuntos en base64 no se quedan en RAM

def _enviar_copia_impl(session_id):
    """Entrega DURABLE y multicanal. notificado: 0=nada, 2=respaldo enviado (real pendiente), 1=real entregado.
    Idempotente: si ya se entrego el real, no hace nada. La pareja solo se entrega cuando esta lista."""
    if not RESEND_API_KEY:
        return {"ok": False, "reason": "resend_no_configurado"}
    with db() as c:
        row = c.execute("SELECT email,nombre,tier,respuestas,notificado,pareja_de,sexo FROM sesiones WHERE id=?", (session_id,)).fetchone()
    if not row or row["respuestas"] in (None, "{}"):
        return {"ok": False, "reason": "sesion_sin_respuestas"}
    if row["notificado"] == 1:
        return {"ok": True, "ya_enviado": True}
    if row["tier"] == 3 and not row["pareja_de"]:
        # Confirmacion de pago al iniciador (una sola vez). El libro se entrega cuando la pareja complete.
        if RESEND_API_KEY and row["notificado"] != 2:
            _cl = (row["nombre"] or "").strip() or "(sin nombre)"
            _ec = (row["email"] or "").strip()
            _from = INVITE_FROM   # misma clave 'from' que usa _build_invite_email (payload de invitacion)
            if _ec and ("@" in _ec) and not _ec.lower().endswith(".test"):
                _html_w = ("<div style='font-family:Helvetica,Arial;color:#222;max-width:560px'>"
                           "<h2 style='color:#0a0a0b'>Pago recibido</h2>"
                           "<p>Hola %s,</p>"
                           "<p>Tu pago se ha recibido correctamente. <b>Recibireis vuestro Libro de Pareja</b> por email "
                           "en cuanto tu pareja complete su parte.</p>"
                           "<p>Si aun no le has enviado la invitacion, hazlo desde la pantalla del diagnostico.</p>"
                           "<p>Gracias por confiar en Adapta Family Office.</p>"
                           "<p style='color:#888;font-size:12px'>Adapta Family Office</p></div>") % _cl
                try: _resend_post({"from": _from, "to": [_ec], "subject": "Pago recibido - Vuestro Libro de Pareja en camino - Adapta", "html": _html_w})
                except Exception: pass
            try:
                _html_a = ("<h2>Compra ITAP (Pareja) - pago recibido, esperando a la pareja</h2>"
                           "<p><b>Cliente:</b> %s<br><b>Email:</b> %s<br><b>Producto:</b> Analisis de Pareja (54 EUR)</p>"
                           "<p>El iniciador pago. Pendiente de que la pareja complete su parte.</p>") % (_cl, _ec or "(sin email)")
                _resend_post({"from": _from, "to": [NOTIFY_EMAIL], "subject": "ITAP - Pareja pagada (esperando pareja) - %s" % _cl, "html": _html_a})
            except Exception: pass
            try:
                with db() as c: c.execute("UPDATE sesiones SET notificado=2 WHERE id=?", (session_id,))
            except Exception: pass
        return {"ok": False, "reason": "pareja_pendiente"}   # no entregar hasta que la pareja complete
    cliente = (row["nombre"] or "").strip() or "(sin nombre)"
    email_cli = (row["email"] or "").strip()
    cli_valido = bool(email_cli) and ("@" in email_cli) and (not email_cli.lower().endswith(".test"))
    nuevo = (row["notificado"] != 2)   # primera vez que entramos en estado de espera
    tier_nombre = {1:"Diagnostico Rapido (19 EUR)",2:"Informe Avanzado (39 EUR)",3:"Analisis de Pareja (54 EUR)"}.get(row["tier"], "Tier %s"%row["tier"])
    # 1) Generar el PDF real; si falla, respaldo de 1 pagina (nunca dejamos al cliente sin nada)
    path = _asegurar_pdf(session_id); fallback = False
    if not path:
        path = os.path.join(REPORTS_DIR, "fallback_%s.pdf" % session_id)
        if not _pdf_fallback(path, cliente, row["tier"]):
            try: _resend_email("[CRITICO] ITAP no genera - %s"%cliente, "<p>Generacion y respaldo fallaron para %s (%s). Regenerar manualmente.</p>"%(cliente,email_cli), b"x", "aviso.txt", to=[NOTIFY_EMAIL])
            except Exception: pass
            return {"ok": False, "reason": "pdf_y_respaldo_fallaron"}
        fallback = True
    try:
        with open(path,"rb") as f: pdf_bytes=f.read()
    except Exception:
        return {"ok": False, "reason": "pdf_lectura"}
    # Control de calidad VISUAL del PDF real: nunca bloquea; si encuentra algo, Adapta lo ve en su copia.
    _qa_html = ""; _qa_grave = False
    if not fallback:
        try:
            import qa_visual
            _qa = qa_visual.revisar(path, row["tier"])
            if _qa:
                print("[QA-VISUAL] %s tier=%s\n%s" % (session_id, row["tier"], qa_visual.resumen_log(_qa)), flush=True)
                _qa_html = qa_visual.resumen_html(_qa)
                _qa_grave = any(h.get("severidad") in ("critico", "alto") for h in _qa)
        except Exception as _e:
            print("[QA-VISUAL] no ejecutado: %s" % _e, flush=True)
    # Tarjeta del arquetipo: se genera ANTES para adjuntarla tambien al cliente
    # Tarjeta del arquetipo (16 tipos) - PNG social premium, lista para redes (todos los tiers).
    def _mk_card(_respuestas, _sexo, _nombre):
        """Genera UNA tarjeta de arquetipo (filename, bytes) o None. Misma validacion PNG/tempfile/cleanup."""
        try:
            if _respuestas in (None, "{}", ""):
                return None
            _resp = json.loads(_respuestas) if isinstance(_respuestas, str) else _respuestas
            import arq16
            _code, _meta = arq16.arquetipo16(_resp)
            if not (_code and _meta):
                return None
            _traits = " \u00b7 ".join(arq16.desglose(_code))
            import tempfile as _tf
            _cfd, _cardp = _tf.mkstemp(suffix=".png", prefix="arq_", dir=REPORTS_DIR); os.close(_cfd)
            _out = None
            try:
                if rb.tarjeta_arquetipo16(_cardp, _sexo, _meta["n"], _meta["lema"], _meta["color"], _traits, _code):
                    with open(_cardp, "rb") as _cf:
                        _cbytes = _cf.read()
                    if _cbytes and _cbytes[:8] == b"\x89PNG\r\n\x1a\n" and _cbytes[-8:] and (b"IEND" in _cbytes[-12:]):
                        _out = ("Arquetipo_%s.png" % (str(_nombre or "Adapta").replace(" ", "_")), _cbytes)
            finally:
                try: os.remove(_cardp)
                except Exception: pass
            return _out
        except Exception:
            return None
    _card_extra = []
    _ic = _mk_card(row["respuestas"], row["sexo"], cliente)
    if _ic: _card_extra.append(_ic)
    if row["tier"] == 3 and row["pareja_de"]:
        try:
            with db() as c:
                _pr2 = c.execute("SELECT respuestas,sexo,nombre FROM sesiones WHERE id=?", (row["pareja_de"],)).fetchone()
            if _pr2:
                _pc = _mk_card(_pr2["respuestas"], _pr2["sexo"], (_pr2["nombre"] or "Pareja"))
                if _pc and (_pc[0] != (_ic[0] if _ic else None)):
                    _card_extra.append(_pc)
                elif _pc and _ic and _pc[0] == _ic[0]:
                    _card_extra.append(("Arquetipo_pareja.png", _pc[1]))
        except Exception:
            pass
    if not _card_extra:
        _card_extra = None
    _plan_extra = [] if fallback else _plan_adjuntos(path)
    _cli_extra = ((_card_extra or []) + _plan_extra) or None

    # 2) Entrega al CLIENTE (el real siempre; el de espera solo una vez)
    cli_ok = False
    if cli_valido:
        if fallback:
            if nuevo:
                if row["tier"]==3:
                    html_cli="<div style='font-family:Helvetica,Arial;color:#222;max-width:560px'><h2>Vuestro Libro de Pareja esta en camino</h2><p>Hola %s, tu pago se recibio correctamente. Lo recibireis los dos por email en cuanto tu pareja complete su parte. Si tras completarlo ambos no lo teneis en una hora, escribenos a info@adaptafamilyoffice.com y te lo entregamos al instante.</p><p style='color:#888;font-size:12px'>Adapta Family Office</p></div>"%cliente
                    cli_ok=_enviar_resend("Vuestro Libro de Pareja esta en camino - Adapta", html_cli, pdf_bytes, "Adapta_en_preparacion.pdf", to=[email_cli])
                else:
                    html_cli="<div style='font-family:Helvetica,Arial;color:#222;max-width:560px'><h2>Tu Libro Financiero esta en camino</h2><p>Hola %s, tu pago se recibio correctamente. Tu informe se esta terminando de generar y te llegara a este mismo correo en unos minutos. Si en una hora no lo tienes, escribenos a info@adaptafamilyoffice.com y te lo entregamos al instante.</p><p style='color:#888;font-size:12px'>Adapta Family Office</p></div>"%cliente
                    cli_ok=_enviar_resend("Tu Libro Financiero esta en camino - Adapta", html_cli, pdf_bytes, "Adapta_en_preparacion.pdf", to=[email_cli])
        else:
            # Email de entrega: le habla a la persona, le dice por donde empezar y le ofrece la sesion
            # (con el descuento del importe). Es el momento de maxima atencion: no puede ser un acuse de recibo.
            _nom1=((cliente or "").strip().split() or [""])[0]
            html_cli=("<div style='font-family:Helvetica,Arial,sans-serif;color:#1a1a17;max-width:560px;line-height:1.6'>"
                      "<div style='font-weight:800;font-size:18px;letter-spacing:.5px'>ADAPTA <span style='color:#b8860b;font-size:11px'>family office</span></div>"
                      "<h2 style='font-family:Georgia,serif;font-size:22px;margin:22px 0 6px'>Tu Libro Financiero ya es tuyo</h2>"
                      "<p>Hola %s,</p>"
                      "<p>En el PDF adjunto tienes tu diagn&oacute;stico completo. Has hecho algo que casi nadie hace: mirarte de frente con el dinero.</p>"
                      "<p><b>C&oacute;mo leerlo:</b> empieza por la <b>Parte 1 &middot; Lo esencial</b>, las cinco primeras p&aacute;ginas. En ellas est&aacute;n tu cifra, tu cuadro, las tres decisiones que m&aacute;s mueven tu n&uacute;mero, tus lunes y <b>tu primer paso</b>. Hazlo esta semana: es lo que convierte un informe en un cambio.</p>"
                      "<p>Gu&aacute;rdalo: es tu hoja de ruta a 90 d&iacute;as.</p>"
                      "<div style='margin:20px 0;padding:16px 18px;background:#fbf6e6;border-left:3px solid #c9962b;border-radius:8px'>"
                      "<b>&iquest;Lo ponemos en marcha juntos?</b><br>En una sesi&oacute;n estrat&eacute;gica de 30 minutos convertimos tu diagn&oacute;stico en decisiones con n&uacute;meros y fechas. "
                      "<b>Te descontamos el importe de este informe.</b><br>"
                      "<a href='https://wa.me/34683343531?text=Hola%%2C%%20he%%20recibido%%20mi%%20diagn%%C3%%B3stico%%20y%%20quiero%%20reservar%%20mi%%20sesi%%C3%%B3n%%20estrat%%C3%%A9gica%%20de%%2030%%20minutos' style='color:#0284c7'>Reservar mi sesi&oacute;n por WhatsApp</a> &middot; +34 683 34 35 31</div>"
                      "<p>Gracias por confiar en nosotros.<br>El equipo de Adapta Family Office</p></div>") % (_nom1 or "")
            if _plan_extra:
                html_cli=html_cli.replace("<p>Gu&aacute;rdalo: es tu hoja de ruta a 90 d&iacute;as.</p>",
                    "<p>Te adjuntamos tambi&eacute;n <b>tu plan para imprimir</b> (ponlo a la vista) y <b>tres recordatorios para tu calendario</b>: ma&ntilde;ana, a 30 y a 90 d&iacute;as. Abre el archivo y se a&ntilde;aden solos.</p>")
            cli_ok=_enviar_resend("Tu Libro Financiero - Adapta Family Office", html_cli, pdf_bytes, "Tu_Libro_Financiero_Adapta.pdf", to=[email_cli], extra=_cli_extra)
    # 2b) Pareja (tier 3): el segundo miembro recibe TAMBIEN el Libro de Pareja conjunto, en envio SEPARADO (privacidad)
    if (not fallback) and row["tier"]==3 and row["pareja_de"]:
        try:
            with db() as c:
                _pr = c.execute("SELECT email,nombre FROM sesiones WHERE id=?", (row["pareja_de"],)).fetchone()
            _pe = ((_pr["email"] if _pr else "") or "").strip()
            if _pe and "@" in _pe and not _pe.lower().endswith(".test") and _pe.lower()!=email_cli.lower():
                _pn = ((_pr["nombre"] if _pr else "") or "").strip() or "(sin nombre)"
                _html_p = ("<div style='font-family:Helvetica,Arial;color:#222;max-width:560px'><h2 style='color:#0a0a0b'>Vuestro Libro de Pareja</h2><p>Hola %s,</p><p>Aqu&iacute; ten&eacute;is vuestro <b>Diagn&oacute;stico de Pareja completo</b>, con los dos perfiles cruzados, en el PDF adjunto. Empezad por la <b>Parte 1 &middot; Lo esencial</b>.</p>" + ("<p>Tambi&eacute;n os adjuntamos <b>vuestro plan para imprimir</b> y <b>tres recordatorios para el calendario</b> (ma&ntilde;ana, a 30 y a 90 d&iacute;as).</p>" if _plan_extra else "") + "<p>Gracias por confiar en Adapta Family Office.</p><p style='color:#888;font-size:12px'>Adapta Family Office</p></div>") % _pn
                _enviar_resend("Vuestro Libro de Pareja - Adapta Family Office", _html_p, pdf_bytes, "Libro_de_Pareja_Adapta.pdf", to=[_pe], extra=_cli_extra)
        except Exception:
            pass
    # 3) Adapta SIEMPRE recibe copia + estado (al entregar real, o la primera vez que algo va mal)
    if (not fallback) or nuevo:
        estado = "[REGENERAR-GENERACION-FALLO] " if fallback else ("[EMAIL-CLIENTE-FALLO] " if (cli_valido and not cli_ok) else ("[SIN-EMAIL-CLIENTE] " if not cli_valido else ""))
        html_adm="<h2>%sCompra ITAP</h2><p><b>Cliente:</b> %s<br><b>Email:</b> %s<br><b>Producto:</b> %s</p><p>%s</p>"%(estado or "", cliente, email_cli or "(sin email)", tier_nombre, ("ATENCION: requiere accion manual." if estado else "Copia del libro adjunta."))
        if _qa_grave and not estado: estado = "[QA-REVISAR] "
        if _qa_html: html_adm = html_adm.replace("<h2>", "<h2>%s" % ("[QA-REVISAR] " if _qa_grave and estado == "[QA-REVISAR] " else ""), 1) + _qa_html
        _enviar_resend(("%sITAP - %s - %s"%(estado, cliente, tier_nombre)).strip(), html_adm, pdf_bytes, "ITAP_%s.pdf"%cliente.replace(" ","_"), to=[NOTIFY_EMAIL], extra=_card_extra)
    # 4) Estado de entrega
    if not fallback and (cli_ok or not cli_valido):
        with db() as c: c.execute("UPDATE sesiones SET notificado=1 WHERE id=?", (session_id,))
        return {"ok": True, "entregado": "real"}
    if fallback and row["notificado"] != 2:
        with db() as c: c.execute("UPDATE sesiones SET notificado=2 WHERE id=?", (session_id,))
    return {"ok": False, "reason": ("respaldo_enviado_real_pendiente" if fallback else "email_cliente_fallo")}

@app.get("/api/rescate")
def rescate(key: str = "", email: str = ""):
    """RESCATE: busca las sesiones de un cliente por email y permite descargar su
    informe aunque no haya pagado.

    Por que existe: cuando a un cliente le falla la pasarela, o cierra la pestana
    antes de pagar, sus respuestas siguen guardadas aqui pero no habia forma de
    llegar a ellas. El panel /api/entregas solo lista los que YA pagaron.
    Sin esto, la unica salida era pedirle que repitiera el cuestionario entero.

    NO modifica nada: ni marca pagos ni envia correos. Solo busca y deja descargar.
    Protegido con ADMIN_KEY; si la clave no esta configurada, no abre (falla cerrado).
    """
    if not ADMIN_KEY or key != ADMIN_KEY:
        return HTMLResponse("<body style='font-family:sans-serif;padding:40px'>"
                            "<h3>Panel protegido</h3><p>Anade <code>?key=TU_CLAVE&amp;email=cliente@correo.com</code>"
                            "</p></body>", status_code=403)
    em = (email or "").strip().lower()
    if not em:
        return HTMLResponse("<body style='font-family:sans-serif;padding:40px'>"
                            "<h3>Falta el email</h3><p>Anade <code>&amp;email=cliente@correo.com</code> a la URL.</p>"
                            "</body>", status_code=400)
    try:
        with db() as c:
            rows = c.execute("SELECT id,nombre,email,tier,pagado,notificado,creado,"
                             "       (respuestas IS NOT NULL AND respuestas!='{}') AS tiene_resp "
                             "FROM sesiones WHERE lower(email) LIKE ? ORDER BY creado DESC LIMIT 50",
                             ("%" + em + "%",)).fetchall()
    except Exception as e:
        return HTMLResponse("<body><h3>Error: %s</h3></body>" % e, status_code=500)
    TN = {1: "T1 Rapido", 2: "T2 Avanzado", 3: "T3 Pareja"}
    filas = []
    for r in rows:
        pag = "SI" if r["pagado"] else "NO"
        comp = "completo" if r["tiene_resp"] else "<b style='color:#c53030'>sin respuestas</b>"
        enlace = ("<a href='/api/rescate/pdf?key=%s&sid=%s' style='color:#1a56db;font-weight:600'>Descargar PDF</a>"
                  % (key, r["id"])) if r["tiene_resp"] else "-"
        filas.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                     % ((r["creado"] or "")[:16].replace("T", " "), r["nombre"] or "-", r["email"] or "-",
                        TN.get(r["tier"], r["tier"]), pag, comp, enlace))
    cuerpo = "".join(filas) or "<tr><td colspan=7 style='padding:20px;text-align:center;color:#888'>Sin resultados para ese email.</td></tr>"
    return HTMLResponse(
        "<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Rescate - Adapta</title><style>"
        "body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#0e1018;color:#edeae2}"
        ".wrap{max-width:1000px;margin:0 auto;padding:24px}h1{color:#e8c861;font-size:20px;margin:0 0 4px}"
        ".sub{color:#8a93a6;font-size:13px;margin-bottom:18px}"
        "table{width:100%;border-collapse:collapse;background:#fff;color:#222;border-radius:10px;overflow:hidden;font-size:13px}"
        "th{background:#161a24;color:#e8c861;text-align:left;padding:9px 11px;font-size:11px;text-transform:uppercase}"
        "td{padding:9px 11px;border-bottom:1px solid #eee}"
        ".foot{color:#5c6470;font-size:11px;margin-top:14px}</style></head><body><div class='wrap'>"
        "<h1>Rescate de diagnosticos</h1>"
        "<div class='sub'>Sesiones que coinciden con <b>" + em + "</b>. Descargar NO marca el pago ni envia correos.</div>"
        "<table><thead><tr><th>Fecha</th><th>Cliente</th><th>Email</th><th>Producto</th><th>Pagado</th>"
        "<th>Estado</th><th>Informe</th></tr></thead><tbody>" + cuerpo + "</tbody></table>"
        "<div class='foot'>Uso interno. El PDF se genera en el momento a partir de las respuestas guardadas.</div>"
        "</div></body></html>")


@app.get("/api/rescate/pdf")
def rescate_pdf(key: str = "", sid: str = ""):
    """Devuelve el PDF de una sesion concreta, sin exigir pago. Solo lectura."""
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(403, "Clave no valida.")
    if not sid:
        raise HTTPException(400, "Falta el parametro sid.")
    try:
        path = _asegurar_pdf(sid)
    except Exception as e:
        raise HTTPException(500, "No se pudo generar el informe: %s" % e)
    if not path or not os.path.exists(path):
        raise HTTPException(404, "No hay respuestas guardadas para esa sesion (o falta la pareja).")
    return FileResponse(path, media_type="application/pdf",
                        filename="Diagnostico_Adapta_%s.pdf" % sid[:8])


@app.get("/api/entregas")
def entregas(key: str = "", limite: int = 150):
    """Panel visual de entregas: cada venta y si el cliente recibio su PDF. Abre la URL con ?key=TU_CLAVE."""
    _k = os.environ.get("FUNNEL_KEY") or os.environ.get("RECONCILE_KEY")
    if _k and key != _k:
        return HTMLResponse("<body style='font-family:sans-serif;padding:40px'><h3>Panel protegido</h3><p>Anade <code>?key=TU_CLAVE</code> a la URL.</p></body>", status_code=403)
    try:
        with db() as c:
            rows = c.execute("SELECT id,nombre,email,tier,pagado,notificado,creado FROM sesiones "
                             "WHERE pagado=1 ORDER BY creado DESC LIMIT ?", (limite,)).fetchall()
    except Exception as e:
        return HTMLResponse("<body><h3>Error: %s</h3></body>" % e, status_code=500)
    TN = {1:"T1 - Rapido (19)", 2:"T2 - Avanzado (39)", 3:"T3 - Pareja (54)"}
    def estado(n):
        if n == 1: return (0, "ENTREGADO", "#1f9d55", "#e7f6ec")
        if n == 2: return (1, "EN CURSO",  "#b7791f", "#fdf6e3")
        return (2, "PENDIENTE", "#c53030", "#fdecec")  # pagado pero sin entregar -> el reconciliador lo reintenta
    data = []
    for r in rows:
        pr, txt, col, bg = estado(r["notificado"])
        data.append((pr, txt, col, bg, r))
    data.sort(key=lambda x: (-x[0], ))  # pendientes y en curso arriba
    n_ent = sum(1 for d in data if d[1]=="ENTREGADO")
    n_cur = sum(1 for d in data if d[1]=="EN CURSO")
    n_pen = sum(1 for d in data if d[1]=="PENDIENTE")
    filas = []
    for pr, txt, col, bg, r in data:
        nom = (r["nombre"] or "-"); em = (r["email"] or "-"); cr = (r["creado"] or "")[:16].replace("T", " ")
        filas.append("<tr style='background:%s'><td><b style='color:%s'>%s</b></td><td>%s</td><td>%s</td><td>%s</td><td style='color:#888'>%s</td></tr>"
                     % (bg, col, txt, nom, em, TN.get(r["tier"], r["tier"]), cr))
    html = """<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<meta http-equiv='refresh' content='60'><title>Entregas - Adapta</title>
<style>body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#0e1018;color:#edeae2}
.wrap{max-width:920px;margin:0 auto;padding:24px}
h1{color:#e8c861;font-size:20px;margin:0 0 4px} .sub{color:#8a93a6;font-size:13px;margin-bottom:18px}
.cards{display:flex;gap:12px;margin-bottom:18px;flex-wrap:wrap}
.card{flex:1;min-width:120px;background:#161a24;border:1px solid #2a3140;border-radius:10px;padding:14px 16px}
.card .n{font-size:26px;font-weight:700} .card .l{font-size:11px;color:#8a93a6;text-transform:uppercase;letter-spacing:.05em}
table{width:100%;border-collapse:collapse;background:#fff;color:#222;border-radius:10px;overflow:hidden;font-size:13px}
th{background:#161a24;color:#e8c861;text-align:left;padding:9px 11px;font-size:11px;text-transform:uppercase;letter-spacing:.04em}
td{padding:9px 11px;border-bottom:1px solid #eee}
.foot{color:#5c6470;font-size:11px;margin-top:14px}</style></head>
<body><div class='wrap'>
<h1>Entregas - Adapta Family Office</h1>
<div class='sub'>Cada venta y si el cliente recibio su PDF. Se actualiza solo cada 60 s.</div>
<div class='cards'>
<div class='card'><div class='n' style='color:#5fb98e'>__ENT__</div><div class='l'>Entregados</div></div>
<div class='card'><div class='n' style='color:#e8c861'>__CUR__</div><div class='l'>En curso</div></div>
<div class='card'><div class='n' style='color:#d9755b'>__PEN__</div><div class='l'>Pendientes</div></div>
</div>
<table><thead><tr><th>Estado</th><th>Cliente</th><th>Email</th><th>Producto</th><th>Fecha</th></tr></thead>
<tbody>__FILAS__</tbody></table>
<div class='foot'>Total pagados: __TOT__ . Los pendientes se reintentan solos cada 10 min. Si alguno sigue rojo, escribe al cliente o avisame.</div>
</div></body></html>"""
    html = (html.replace("__ENT__", str(n_ent)).replace("__CUR__", str(n_cur)).replace("__PEN__", str(n_pen))
                .replace("__TOT__", str(len(data))).replace("__FILAS__", "".join(filas) or "<tr><td colspan=5 style='padding:20px;text-align:center;color:#888'>Aun no hay ventas.</td></tr>"))
    return HTMLResponse(html)

@app.get("/api/reconciliar")
def reconciliar(key: str = "", limite: int = 100):
    """Barre sesiones PAGADAS sin entrega confirmada y reintenta la entrega garantizada.
    Pensado para ejecutarse cada pocos minutos (tarea programada). Idempotente y seguro."""
    _k = os.environ.get("FUNNEL_KEY") or os.environ.get("RECONCILE_KEY")
    if _k and key != _k:
        return {"error": "protegido"}
    res = {"revisados": 0, "entregados": 0, "pendientes": 0, "detalle": []}
    try:
        with db() as c:
            rows = c.execute("SELECT id FROM sesiones WHERE pagado=1 AND (notificado IS NULL OR notificado<>1) "
                             "AND respuestas IS NOT NULL AND respuestas<>'{}' ORDER BY creado DESC LIMIT ?", (limite,)).fetchall()
        for r in rows:
            sid = r["id"]
            try:
                out = enviar_copia(sid)
            except Exception as e:
                out = {"ok": False, "reason": "excepcion_%s" % type(e).__name__}
            res["revisados"] += 1
            if out.get("ok") and out.get("entregado") == "real":
                res["entregados"] += 1
            else:
                res["pendientes"] += 1
            res["detalle"].append({"sid": sid[:8], "estado": out.get("reason") or ("entregado" if out.get("ok") else "?")})
    except Exception as e:
        res["error"] = "%s" % e
    return res

@app.post("/api/notify-purchase")
def notify_purchase(payload: NotifyPayload):
    try:
        return enviar_copia(payload.session_id)
    except Exception as e:
        return {"ok": False, "reason": "error_%s" % type(e).__name__}

@app.post("/api/borrar-datos")
def borrar_datos(payload: BorrarPayload):
    email = (payload.email or "").strip().lower()
    if not email or "@" not in email:
        raise HTTPException(400, "Indica un correo valido.")
    with db() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM sesiones WHERE lower(email)=?", (email,)).fetchall()]
        c.execute("DELETE FROM sesiones WHERE lower(email)=?", (email,))
    for sid in ids:
        p = os.path.join(REPORTS_DIR, "itap_%s.pdf" % sid)
        if os.path.exists(p):
            try: os.remove(p)
            except OSError: pass
    return {"ok": True, "borrados": len(ids), "mensaje": "Hemos eliminado todos los datos asociados a ese correo."}


# === Reconciliador automatico en segundo plano: garantiza la entrega sin depender de cron externo ===
def _sweeper_loop():
    import time
    time.sleep(90)   # margen tras el arranque
    while True:
        try:
            reconciliar(key=(os.environ.get("FUNNEL_KEY") or os.environ.get("RECONCILE_KEY") or ""))
        except Exception:
            pass
        time.sleep(600)   # cada 10 minutos barre pagos sin entrega y reintenta

try:
    threading.Thread(target=_sweeper_loop, daemon=True).start()
except Exception:
    pass


# ---------- Diagnostico v3 (cuestionario adaptativo nuevo; aditivo, no toca /api/complete) ----------
class DiagV3(BaseModel):
    session_id: str = ""
    email: str = ""
    nombre: str = ""
    ruta: dict = {}
    ingresos: list = []
    gastos: dict = {}
    deudas: list = []
    cartera: dict = {}
    patrimonio: dict = {}
    familia: dict = {}
    riesgo: dict = {}
    expectativas: dict = {}

def _motor_v3(p: DiagV3):
    ing = mfv3.analizar_ingresos(p.ingresos)
    gas = mfv3.analizar_gastos(p.gastos.get("ancla"), p.gastos.get("detalle"))
    deu = mfv3.analizar_deuda(p.deudas, ing.get("ingreso_mensual"))
    car = mfv3.analizar_cartera(p.cartera, gas.get("gasto_mensual"),
                                p.cartera.get("horizonte"), p.cartera.get("perfil_declarado"))
    pat = mfv3.analizar_patrimonio(p.patrimonio.get("vivienda"), p.patrimonio.get("otros"),
                                   p.patrimonio.get("hipoteca_vivienda"),
                                   car.get("inversiones_liquidas", 0), deu.get("deuda_total", 0))
    fam = mfv3.analizar_familia(p.familia.get("edades")) if p.ruta.get("hijos") else {"n_dependientes": 0}
    perfil = p.riesgo.get("perfil_riesgo")
    rent_real = p.expectativas.get("rent_real") or mfv3.RENT_REAL_POR_PERFIL.get(perfil or 3, 5.5)
    exp = mfv3.analizar_expectativas(
        p.expectativas.get("gasto"), p.expectativas.get("pension"),
        car.get("inversiones_liquidas", 0),
        max(0, (ing.get("ingreso_mensual", 0) or 0) - (gas.get("gasto_mensual", 0) or 0)),
        p.expectativas.get("horizonte") or p.cartera.get("horizonte"), rent_real,
        p.expectativas.get("rent_esperada"), p.expectativas.get("herencia_importe", 0))
    ag = mfv3.agregar(ing, gas, deu, car, pat, fam, exp, p.ruta)
    payload_ia = mfv3.construir_payload_narrativo(ag, perfil)
    return {"ok": True, "ingresos": ing, "gastos": gas, "deuda": deu, "cartera": car,
            "patrimonio": pat, "familia": fam, "expectativas": exp, "agregado": ag,
            "perfil_riesgo": perfil, "payload_ia": payload_ia}

@app.post("/api/diag-v3")
def diag_v3(p: DiagV3):
    try:
        return _motor_v3(p)
    except Exception as e:
        return {"ok": False, "error": str(e)}

@app.post("/api/diag-v3-pdf")
def diag_v3_pdf(p: DiagV3):
    """Anexo financiero v3 (7 secciones) bajo demanda. Aislado: NO toca /api/complete
    ni el disparador de entrega. Serializado con _GEN_LOCK (pico de RAM)."""
    try:
        res = _motor_v3(p)
    except Exception as e:
        raise HTTPException(500, "Error de motor v3: %s" % e)
    import tempfile
    from reportlab.platypus import SimpleDocTemplate
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    fd, tmp = tempfile.mkstemp(prefix="anexo_v3_", suffix=".pdf", dir=REPORTS_DIR)
    os.close(fd)
    with _GEN_LOCK:
        try:
            doc = SimpleDocTemplate(tmp, pagesize=A4, topMargin=18*mm, bottomMargin=18*mm,
                                    leftMargin=25*mm, rightMargin=25*mm)
            doc.build(sv3.secciones_financieras_v3(res))
        except Exception as e:
            try: os.remove(tmp)
            except Exception: pass
            raise HTTPException(500, "Error construyendo anexo: %s" % e)
        finally:
            _liberar_memoria()
    return FileResponse(tmp, media_type="application/pdf", filename="Anexo_Financiero_Adapta.pdf")
