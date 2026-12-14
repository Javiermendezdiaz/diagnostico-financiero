# -*- coding: utf-8 -*-
"""Legado Financiero — generadores de páginas-imagen 'hero' (banca privada, navy + azul eléctrico)."""
import os, numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import gc as _gc, ctypes as _ct
try: _LIBC=_ct.CDLL("libc.so.6")
except Exception: _LIBC=None
def _cerrar(fig):
    # Memoria: cerrar la figura no basta; matplotlib y numpy dejan bloques retenidos y el
    # proceso crecia ~40 MB por pagina oscura. gc + malloc_trim devuelven esa memoria al sistema.
    try: plt.close(fig)
    except Exception: pass
    _gc.collect()
    try:
        if _LIBC is not None: _LIBC.malloc_trim(0)
    except Exception: pass
plt.rcParams['svg.fonttype']='path'   # glifos como trazos vectoriales: nitidez total, sin depender de fuentes del visor
from matplotlib.font_manager import FontProperties
from matplotlib.patches import FancyBboxPatch, Rectangle

_FD=os.path.join(os.path.dirname(os.path.abspath(__file__)),"fonts")
def _fp(f,sz): return FontProperties(fname=os.path.join(_FD,f),size=sz)
def L(sz):  return _fp("Lora-Bold.ttf",sz)        # serif display
def Lr(sz): return _fp("Lora-Regular.ttf",sz)
def Li(sz): return _fp("Lora-Italic.ttf",sz)
# Legibilidad: en fondo oscuro el cuerpo pequeño se pierde. Todo texto < 10,5 pt sube un punto.
def _lg(sz): return sz+1.0 if sz<10.5 else sz
def P(sz):  return _fp("Poppins-Regular.ttf",_lg(sz))
def Pm(sz): return _fp("Poppins-Medium.ttf",sz)
def Pb(sz): return _fp("Poppins-Bold.ttf",sz)
def Pl(sz): return _fp("Poppins-Regular.ttf",_lg(sz))   # Light era ilegible sobre negro

BG0="#0A0A0C"; BG1="#121215"; GLOW="#2A2410"
BLUE="#E3B341"; BLUE_L="#F0CC6A"; WHITE="#F4F1E8"; MUTE="#DDD8CC"; FAINT="#B4AEA1"; RULE="#33312A"
GOLD="#E3B341"; GREEN="#3FB984"
A4=(8.27,11.69)  # portrait inches

def _bg(ax, glow_xy=(0.78,0.84), tint=GLOW):
    # Mismo degradado y mismo halo, en float32 y sin temporales de 600x600x3 en float64
    # (antes ~50 MB por pagina; con 512 MB de servidor el libro de pareja se quedaba sin memoria).
    n=600
    import matplotlib.colors as mc
    yy,xx=np.mgrid[0:1:n*1j,0:1:n*1j].astype(np.float32)
    c0=np.array(mc.to_rgb(BG0),dtype=np.float32); c1=np.array(mc.to_rgb(BG1),dtype=np.float32); cg=np.array(mc.to_rgb(tint),dtype=np.float32)
    halo=np.clip(1-np.sqrt((xx-glow_xy[0])**2+(yy-glow_xy[1])**2)/0.55,0,1)**2.2*0.55
    del xx
    img=np.empty((n,n,3),dtype=np.float32)
    for k in range(3):
        img[...,k]=(c0[k]*(1-yy)+c1[k]*yy)*(1-halo)+cg[k]*halo
    del yy, halo
    np.clip(img,0,1,out=img)
    ax.imshow(img,extent=[0,1,0,1],origin="lower",zorder=0,aspect="auto")

def _canvas():
    fig=plt.figure(figsize=A4,dpi=100); ax=fig.add_axes([0,0,1,1]); ax.set_xlim(0,1); ax.set_ylim(0,1); ax.axis("off")
    return fig,ax

def _emblem(ax,x,y,s=0.030):
    # marca Adapta: wordmark (sin triángulo placeholder)
    ax.text(x,y,"ADAPTA",ha="center",va="center",color=BLUE,fontproperties=Pb(16),transform=ax.transAxes,zorder=6)

def _spaced(t,n=3): return (" "*n).join(list(t))

def cover(out, cliente, fecha, tier_txt="Informe Avanzado", ref="ITAP", linea=None):
    fig,ax=_canvas(); _bg(ax,(0.80,0.86))
    _emblem(ax,0.5,0.845)
    ax.text(0.5,0.78,_spaced("FAMILY  OFFICE",1),ha="center",va="center",color=MUTE,fontproperties=P(8.5),transform=ax.transAxes)
    ax.text(0.5,0.66,_spaced("TU LIBRO FINANCIERO"),ha="center",va="center",color=BLUE_L,fontproperties=Pm(10),transform=ax.transAxes)
    ax.text(0.5,0.575,"DIAGNÓSTICO",ha="center",va="center",color=WHITE,fontproperties=L(43),transform=ax.transAxes)
    ax.text(0.5,0.485,"PATRIMONIAL",ha="center",va="center",color=BLUE,fontproperties=L(43),transform=ax.transAxes)
    ax.plot([0.42,0.58],[0.43,0.43],color=BLUE,lw=1.6,transform=ax.transAxes)
    if cliente:
        ax.text(0.5,0.375,"Preparado para %s"%cliente,ha="center",va="center",color=WHITE,fontproperties=Li(17),transform=ax.transAxes)
    if linea:
        ax.text(0.5,0.325,linea,ha="center",va="center",color=BLUE_L,fontproperties=Pm(12),transform=ax.transAxes)
    if not cliente and not linea:
        ax.text(0.5,0.385,_spaced("PASADO · PRESENTE · FUTURO",1),ha="center",va="center",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes)
    ax.text(0.5,0.15,"Una lectura honesta de tu relación con el dinero",ha="center",va="center",color=FAINT,fontproperties=P(10),transform=ax.transAxes)
    ax.text(0.5,0.075,_spaced("DOCUMENTO CONFIDENCIAL · %s · USO PRIVADO"%ref,0).replace("  "," "),ha="center",va="center",color=FAINT,fontproperties=P(7),transform=ax.transAxes)
    ax.text(0.5,0.05,fecha,ha="center",va="center",color=FAINT,fontproperties=P(7.5),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def divider(out, seccion, titulo_lines, subtitle, tint=GLOW, accent=BLUE):
    fig,ax=_canvas(); _bg(ax,(0.82,0.80),tint)
    ax.text(0.5,0.66,_spaced(seccion.upper()),ha="center",va="center",color=accent,fontproperties=Pm(12),transform=ax.transAxes)
    ys=0.55 if len(titulo_lines)>1 else 0.50
    for i,ln in enumerate(titulo_lines):
        ax.text(0.5,ys-i*0.085,ln.upper(),ha="center",va="center",color=WHITE,fontproperties=L(40),transform=ax.transAxes)
    ry=ys-len(titulo_lines)*0.085+0.02
    ax.plot([0.45,0.55],[ry,ry],color=accent,lw=1.4,transform=ax.transAxes)
    # subtitle (wrap)
    import textwrap
    wl=textwrap.wrap(subtitle,46)
    for i,ln in enumerate(wl):
        ax.text(0.5,ry-0.05-i*0.034,ln,ha="center",va="center",color=MUTE,fontproperties=P(11.5),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def bignum(out, titulo, numero, sufijo, caption, side_head, side_body, bullets, accent=BLUE):
    fig,ax=_canvas(); _bg(ax,(0.85,0.82))
    # título con barra vertical de acento (arriba-izq)
    ax.add_patch(Rectangle((0.085,0.85),0.006,0.055,color=accent,transform=ax.transAxes,zorder=5))
    ax.text(0.11,0.878,titulo.upper(),ha="left",va="center",color=WHITE,fontproperties=L(26),transform=ax.transAxes)
    # número gigante (izq) — medimos su ancho REAL para que el sufijo no se solape
    _tn=ax.text(0.10,0.46,numero,ha="left",va="center",color=WHITE,fontproperties=L(96),transform=ax.transAxes,zorder=5)
    fig.canvas.draw()
    try:
        _bb=_tn.get_window_extent(renderer=fig.canvas.get_renderer())
        _xr=ax.transAxes.inverted().transform((_bb.x1,_bb.y0))[0]
    except Exception:
        _xr=0.10+0.060*len(str(numero))
    if sufijo:
        ax.text(_xr+0.012,0.46,sufijo,ha="left",va="center",color=accent,fontproperties=L(96),transform=ax.transAxes,zorder=5)
    ax.text(0.11,0.345,_spaced(caption.upper(),1),ha="left",va="center",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes)
    # columna derecha
    x=0.56
    ax.text(x,0.60,side_head,ha="left",va="top",color=accent,fontproperties=Pm(13),transform=ax.transAxes)
    import textwrap
    yy=0.55
    for ln in textwrap.wrap(side_body,40):
        ax.text(x,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes); yy-=0.032
    yy-=0.02
    for b in bullets:
        ax.text(x,yy,"•",ha="left",va="top",color=accent,fontproperties=Pb(11),transform=ax.transAxes)
        for j,ln in enumerate(textwrap.wrap(b,38)):
            ax.text(x+0.022,yy,ln,ha="left",va="top",color=WHITE if j==0 else MUTE,fontproperties=P(10),transform=ax.transAxes); yy-=0.030
        yy-=0.012
    fig.savefig(out,dpi=130); _cerrar(fig); return out

if __name__=="__main__":
    O="/sessions/jolly-beautiful-cray/mnt/outputs/"
    cover(O+"d_cover.png","Javier Méndez","17 de junio de 2026",ref="AFO-X-00CBD")
    divider(O+"d_div1.png","Sección I",
            ["Arqueología del","Comportamiento"],
            "Las decisiones y creencias heredadas que construyeron, en silencio, tus cimientos de hoy.")
    bignum(O+"d_big.png","Tu número de libertad","1,21","M","euros de patrimonio que te liberan",
           "El objetivo de seguridad",
           "Es el capital que, al 4% de retiro prudente, genera tus 3.500 € de vida ideal sin que tengas que trabajar.",
           ["Escenario base: lo alcanzas en 9 años.","Con disciplina extra: en 6 años.","Hoy ya tienes el 74% del camino hecho."])
    print("OK demo pngs")

# ============ páginas-joya (maqueta vertical) ============
import textwrap as _tw
from matplotlib.patches import Wedge, Circle, FancyArrow

def _vbar(ax,x,y,title,accent=BLUE,sz=24):
    ax.add_patch(Rectangle((x,y),0.006,0.052,color=accent,transform=ax.transAxes,zorder=5))
    ax.text(x+0.022,y+0.027,title.upper(),ha="left",va="center",color=WHITE,fontproperties=L(sz),transform=ax.transAxes,zorder=6)

def efecto_espejo(out, kicker, frase, dato_num, dato_txt, cierre, accent=BLUE):
    fig,ax=_canvas(); _bg(ax,(0.82,0.85))
    ax.text(0.10,0.86,_spaced(kicker.upper()),ha="left",va="center",color=accent,fontproperties=Pm(11),transform=ax.transAxes)
    ax.text(0.10,0.78,"Dijiste",ha="left",va="center",color=MUTE,fontproperties=Pm(12),transform=ax.transAxes)
    yy=0.71
    for ln in _tw.wrap("«"+frase+"»",34):
        ax.text(0.10,yy,ln,ha="left",va="top",color=WHITE,fontproperties=Li(25),transform=ax.transAxes); yy-=0.052
    yy-=0.03
    ax.plot([0.10,0.34],[yy,yy],color=RULE,lw=1.2,transform=ax.transAxes); yy-=0.06
    ax.text(0.10,yy,"Tus datos dicen",ha="left",va="center",color=MUTE,fontproperties=Pm(12),transform=ax.transAxes); yy-=0.10
    ax.text(0.10,yy,dato_num,ha="left",va="center",color=accent,fontproperties=L(62),transform=ax.transAxes); yy-=0.085
    for ln in _tw.wrap(dato_txt,52):
        ax.text(0.10,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(11),transform=ax.transAxes); yy-=0.034
    ax.text(0.10,0.10,cierre,ha="left",va="center",color=WHITE,fontproperties=L(20),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def guion_dinero(out, arq_nombre, arq_lema, parrafos, cierre, accent=GOLD):
    """Raíz emocional del Pasado: el 'guion del dinero' derivado del arquetipo. Página editorial narrativa."""
    fig,ax=_canvas(); _bg(ax,(0.80,0.84),tint="#121215")
    ax.text(0.10,0.865,_spaced("TU GUION DEL DINERO"),ha="left",va="center",color=accent,fontproperties=Pm(11),transform=ax.transAxes)
    ax.text(0.10,0.775,(arq_nombre or "").upper(),ha="left",va="center",color=WHITE,fontproperties=L(38),transform=ax.transAxes)
    if arq_lema:
        ax.text(0.10,0.705,"«"+arq_lema+"»",ha="left",va="center",color=accent,fontproperties=Li(16),transform=ax.transAxes)
    ax.plot([0.10,0.28],[0.668,0.668],color=RULE,lw=1.2,transform=ax.transAxes)
    yy=0.61
    for par in parrafos:
        if not par: continue
        for ln in _tw.wrap(par,60):
            ax.text(0.10,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(11.5),transform=ax.transAxes); yy-=0.0345
        yy-=0.028
    ax.text(0.10,0.115,cierre,ha="left",va="center",color=WHITE,fontproperties=L(19),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def el_salto(out, arq_nombre, hoy, manana, cierre, accent=GOLD):
    """El salto: misma identidad, sin el punto ciego. HOY (apagado) -> EN 12 MESES (vivo)."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.16),tint="#121215")
    ax.text(0.10,0.90,_spaced("EL SALTO"),ha="left",va="center",color=accent,fontproperties=Pm(11),transform=ax.transAxes)
    ax.text(0.10,0.825,"La misma raíz, sin el peaje.",ha="left",va="center",color=WHITE,fontproperties=L(32),transform=ax.transAxes)
    # ---- HOY (apagado) ----
    ax.text(0.10,0.715,_spaced("HOY"),ha="left",va="center",color=FAINT,fontproperties=Pm(11),transform=ax.transAxes)
    ax.text(0.105,0.675,(arq_nombre or "").upper(),ha="left",va="center",color=MUTE,fontproperties=Lr(15),transform=ax.transAxes)
    yy=0.625
    for ln in _tw.wrap(hoy,58):
        ax.text(0.10,yy,ln,ha="left",va="top",color="#8A857A",fontproperties=P(11.5),transform=ax.transAxes); yy-=0.0345
    # ---- flecha de salto ----
    ax.plot([0.12,0.12],[0.47,0.40],color=accent,lw=2.2,transform=ax.transAxes,zorder=4)
    ax.fill([0.108,0.132,0.12],[0.402,0.402,0.382],color=accent,transform=ax.transAxes,zorder=4)
    # ---- EN 12 MESES (vivo) ----
    ax.text(0.10,0.345,_spaced("EN 12 MESES"),ha="left",va="center",color=accent,fontproperties=Pm(11),transform=ax.transAxes)
    ax.text(0.105,0.305,(arq_nombre or "").upper(),ha="left",va="center",color=WHITE,fontproperties=Lr(15),transform=ax.transAxes)
    yy=0.255
    for ln in _tw.wrap(manana,58):
        ax.text(0.10,yy,ln,ha="left",va="top",color="#E6E1D5",fontproperties=P(11.5),transform=ax.transAxes); yy-=0.0345
    ax.text(0.10,0.10,cierre,ha="left",va="center",color=WHITE,fontproperties=Li(18),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def termometro(out, titulo, indice, etiqueta, drivers, accent=BLUE):
    # indice 0..100 (vulnerabilidad). gauge semicircular verde->ambar->rojo
    fig,ax=_canvas(); _bg(ax,(0.84,0.84))
    _vbar(ax,0.085,0.85,titulo,accent,sz=18)
    cx,cy,Rr=0.39,0.50,0.25
    segs=[(180,180-0.4*180,GREEN),(180-0.4*180,180-0.7*180,GOLD),(180-0.7*180,0,"#D9534F")]
    for a0,a1,col in segs:
        ax.add_patch(Wedge((cx,cy),Rr,a1,a0,width=0.052,facecolor=col,edgecolor="none",transform=ax.transAxes,zorder=4))
    # aguja
    ang=np.radians(180-indice/100*180)
    ax.plot([cx,cx+ (Rr-0.02)*np.cos(ang)],[cy,cy+(Rr-0.02)*np.sin(ang)*A4[0]/A4[1]],
            color=WHITE,lw=2.4,transform=ax.transAxes,zorder=6,solid_capstyle="round")
    ax.add_patch(Circle((cx,cy),0.012,color=WHITE,transform=ax.transAxes,zorder=7))
    ax.text(cx,cy-0.10,str(int(indice)),ha="center",va="center",color=WHITE,fontproperties=L(50),transform=ax.transAxes)
    ax.text(cx,cy-0.165,_spaced(etiqueta.upper(),1),ha="center",va="center",color=accent,fontproperties=Pm(10),transform=ax.transAxes)
    ax.text(cx,cy-0.215,"0 = BLINDADO   ·   100 = EXPUESTO",ha="center",va="center",color=MUTE,fontproperties=P(7.5),transform=ax.transAxes)
    ax.text(cx,cy+Rr+0.03,"ÍNDICE DE VULNERABILIDAD",ha="center",va="center",color=MUTE,fontproperties=P(9.5),transform=ax.transAxes)
    # drivers columna derecha
    x=0.655; yy=0.62
    ax.text(x,yy+0.06,"Qué lo mueve",ha="left",va="center",color=accent,fontproperties=Pm(12),transform=ax.transAxes)
    ax.text(x,yy+0.028,"barra llena = factor sano",ha="left",va="center",color=MUTE,fontproperties=Li(8.5),transform=ax.transAxes)
    for nombre,val,estado in drivers:  # val 0..1, estado color
        ax.text(x,yy,nombre,ha="left",va="center",color=WHITE,fontproperties=P(8.8),transform=ax.transAxes)
        ax.add_patch(Rectangle((x,yy-0.028),0.25,0.012,color="#2A2A30",transform=ax.transAxes))
        ax.add_patch(Rectangle((x,yy-0.028),0.25*val,0.012,color=estado,transform=ax.transAxes))
        yy-=0.085
    import textwrap as _tw2
    _expv="Mide cuánto te afectaría un imprevisto —un paro, un gasto grande—. Cuanto más alto el número, más expuesto estás; cuanto más bajo, más blindado."
    _ey=0.155
    for _ln in _tw2.wrap(_expv,90):
        ax.text(0.085,_ey,_ln,ha="left",va="top",color=MUTE,fontproperties=P(9),transform=ax.transAxes); _ey-=0.028
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def constitucion(out, reglas, subtit, accent=GOLD, titulo="TU CONSTITUCIÓN", kicker="TU LIBRO FINANCIERO · EL CIERRE"):
    fig,ax=_canvas(); _bg(ax,(0.80,0.82),tint="#14202E")
    ax.text(0.5,0.88,_spaced(kicker),ha="center",va="center",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
    ax.text(0.5,0.80,titulo,ha="center",va="center",color=WHITE,fontproperties=L(34),transform=ax.transAxes)
    ax.text(0.5,0.735,"FINANCIERA",ha="center",va="center",color=accent,fontproperties=L(34),transform=ax.transAxes)
    ax.plot([0.45,0.55],[0.70,0.70],color=accent,lw=1.3,transform=ax.transAxes)
    yy=0.63
    for i,r in enumerate(reglas,1):
        ax.text(0.13,yy,"%02d"%i,ha="left",va="top",color=accent,fontproperties=L(22),transform=ax.transAxes)
        for j,ln in enumerate(_tw.wrap(r,58)):
            ax.text(0.20,yy-j*0.030,ln,ha="left",va="top",color=WHITE if j==0 else MUTE,fontproperties=(Lr(12.5) if j==0 else P(10.5)),transform=ax.transAxes)
        yy-=0.030*(len(_tw.wrap(r,58)))+0.028
    ax.text(0.5,0.06,subtit,ha="center",va="center",color=FAINT,fontproperties=Li(11),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

# ============ joyas adicionales ============
def matriz_tiempo(out, pct_pasivo, ing_activo, ing_pasivo, accent=BLUE):
    """¿Trabajas tú o trabaja tu dinero? Barra activo (sangre) vs pasivo (libre)."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.84))
    _vbar(ax,0.085,0.85,"¿Trabajas tú, o trabaja tu dinero?",accent,sz=17)
    ax.text(0.10,0.715,"De cada euro que ganas hoy: cuánto exige tu tiempo (rojo) y cuánto trabaja sin ti (oro).",ha="left",va="center",color=MUTE,fontproperties=P(9.5),transform=ax.transAxes)
    pp=max(0.0,min(1.0,pct_pasivo)); pa=1-pp
    x0,w,y,h=0.10,0.80,0.52,0.075
    ax.add_patch(Rectangle((x0,y),w*pa,h,color="#C65C4E",transform=ax.transAxes,zorder=4))
    ax.add_patch(Rectangle((x0+w*pa,y),w*pp,h,color=GOLD,transform=ax.transAxes,zorder=4))
    # etiquetas grandes
    ax.text(x0,y+0.13,"%d%%"%round(pa*100),ha="left",va="center",color="#E2796B",fontproperties=L(40),transform=ax.transAxes)
    ax.text(x0+w,y+0.13,"%d%%"%round(pp*100),ha="right",va="center",color=GOLD,fontproperties=L(40),transform=ax.transAxes)
    ax.text(x0,y-0.04,"DEPENDE DE TU ESFUERZO",ha="left",va="top",color=MUTE,fontproperties=P(9.5),transform=ax.transAxes)
    ax.text(x0+w,y-0.04,"TRABAJA SIN TI",ha="right",va="top",color=MUTE,fontproperties=P(9.5),transform=ax.transAxes)
    # interpretación
    import textwrap
    if pp<0.05:
        txt="Hoy, prácticamente cada euro que entra lo cambias por tu tiempo: es sangre, sudor y horas. Nada trabaja por ti todavía. Esa es, exactamente, la palanca que cambia una vida: convertir parte de ese esfuerzo en activos que generen renta mientras duermes."
    elif pp<0.4:
        txt="Has empezado a construir ingresos que no dependen de tu tiempo, pero el grueso sigue siendo esfuerzo directo. Cada punto que muevas de rojo a oro es una hora de tu vida que recuperas."
    else:
        txt="Una parte importante de tu dinero ya trabaja sin ti. Estás cerca del punto en que tu tiempo deja de ser la fuente y pasa a ser la elección. Protégelo y amplíalo."
    yy=0.40
    for ln in textwrap.wrap(txt,72):
        ax.text(0.10,yy,ln,ha="left",va="top",color=WHITE if yy>0.37 else MUTE,fontproperties=P(11),transform=ax.transAxes); yy-=0.036
    # Tesis incómoda: la razón de fondo por la que esta página existe
    ax.plot([0.10,0.17],[0.265,0.265],color=accent,lw=1.4,transform=ax.transAxes)
    ax.text(0.10,0.225,"Nadie ha logrado nada grande dependiendo solo de su esfuerzo.",ha="left",va="center",color=WHITE,fontproperties=Lr(12.5),transform=ax.transAxes)
    ax.text(0.10,0.185,"La libertad empieza cuando tu dinero trabaja sin ti.",ha="left",va="center",color=accent,fontproperties=Lr(12.5),transform=ax.transAxes)
    ax.text(0.10,0.10,"Donde tu dinero pierde el tiempo.",ha="left",va="center",color=accent,fontproperties=Li(15),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def mapa_100(out, hitos, accent=GOLD):
    """Tu mapa de escape: los próximos 90 días. hitos=[(dia,titulo,detalle),...]"""
    fig,ax=_canvas(); _bg(ax,(0.82,0.82),tint="#141417")
    _vbar(ax,0.085,0.85,"Tu mapa de escape",accent,sz=22)
    ax.text(0.107,0.79,_spaced("LOS PRÓXIMOS 90 DÍAS",1),ha="left",va="center",color=MUTE,fontproperties=P(9.5),transform=ax.transAxes)
    import textwrap
    xline=0.16; ytop=0.66; ybot=0.20
    ax.plot([xline,xline],[ybot,ytop],color="#3A3A41",lw=2,transform=ax.transAxes,zorder=3)
    n=len(hitos)
    for i,(dia,titulo,det) in enumerate(hitos):
        y=ytop-(ytop-ybot)*(i/(max(1,n-1)))
        ax.add_patch(Circle((xline,y),0.013,color=accent,transform=ax.transAxes,zorder=5))
        ax.text(xline-0.02,y,dia,ha="right",va="center",color=accent,fontproperties=L(15),transform=ax.transAxes)
        _tl=textwrap.wrap(titulo,46)[:2]
        for k,_tln in enumerate(_tl):
            ax.text(xline+0.04,y+0.026-k*0.030,_tln,ha="left",va="top",color=WHITE,fontproperties=Lr(13.5),transform=ax.transAxes)
        _dy=y+0.026-len(_tl)*0.030-0.006
        for j,ln in enumerate(textwrap.wrap(det,58)):
            ax.text(xline+0.04,_dy-j*0.026,ln,ha="left",va="top",color=MUTE,fontproperties=P(10),transform=ax.transAxes)
    ax.text(0.10,0.10,"No es una lista de deseos. Son tres movimientos con fecha.",ha="left",va="center",color=accent,fontproperties=Li(14),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def qr_golden(out, url, titulo, sub, accent=GOLD):
    """Golden Ticket: QR al simulador, sobre panel claro para escaneo."""
    import qrcode
    qr=qrcode.QRCode(border=1,box_size=10,error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url); qr.make(fit=True)
    img=qr.make_image(fill_color="#0B1A39",back_color="#F3F0E6").convert("RGB")
    qpath=out.replace(".png","_qr.png"); img.save(qpath)
    fig,ax=_canvas(); _bg(ax,(0.84,0.20),tint="#1A1A1F")
    ax.text(0.5,0.82,_spaced("ACCESO EXCLUSIVO",2),ha="center",va="center",color=accent,fontproperties=Pm(11),transform=ax.transAxes)
    ax.text(0.5,0.73,titulo,ha="center",va="center",color=WHITE,fontproperties=L(30),transform=ax.transAxes)
    # panel claro con QR
    from matplotlib.patches import FancyBboxPatch
    ax.add_patch(FancyBboxPatch((0.37,0.36),0.26,0.26,boxstyle="round,pad=0.012,rounding_size=0.02",
                 facecolor="#F3F0E6",edgecolor=accent,lw=1.2,transform=ax.transAxes,zorder=4))
    ax.imshow(np.asarray(img),extent=[0.385,0.615,0.375,0.605],transform=ax.transAxes,zorder=5,aspect="auto")
    import textwrap
    yy=0.28
    for ln in textwrap.wrap(sub,60):
        ax.text(0.5,yy,ln,ha="center",va="top",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes); yy-=0.034
    ax.text(0.5,0.08,_spaced("ADAPTA FAMILY OFFICE",1),ha="center",va="center",color=FAINT,fontproperties=P(8),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def sistema_scorecard(out, items, weakest, accent=BLUE):
    """Scorecard del método S.I.S.T.E.M.A. items=[(letra,nombre,health|None,status),...]; weakest=idx."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.84))
    _vbar(ax,0.085,0.88,"Tu S.I.S.T.E.M.A.",accent,sz=24)
    ax.text(0.107,0.825,_spaced("LOS 7 PASOS DEL MÉTODO ADAPTA, MEDIDOS EN TI",0).replace("  "," "),
            ha="left",va="center",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
    x0=0.10; ytop=0.74; row=0.092
    barx=0.40; barw=0.34
    def hc(h): return "#3FB984" if h>=67 else ("#E3B341" if h>=34 else "#D9534F")
    for i,(letra,nombre,health,status) in enumerate(items):
        y=ytop-i*row
        ax.text(x0,y,letra,ha="left",va="center",color=accent,fontproperties=L(30),transform=ax.transAxes)
        ax.text(x0+0.075,y+0.012,nombre,ha="left",va="center",color=WHITE,fontproperties=Lr(13.5),transform=ax.transAxes)
        if health is None:
            # capa que se revisa en tu sesion (no la puntua el test): etiqueta intencional, nunca barra vacia
            ax.add_patch(Rectangle((barx,y-0.013),barw,0.026,facecolor=accent,alpha=0.12,edgecolor=accent,lw=0.7,transform=ax.transAxes,zorder=3))
            ax.text(barx+barw/2.0,y,"Revisión personalizada",ha="center",va="center",color=accent,fontproperties=Pm(8.5),transform=ax.transAxes,zorder=4)
            ax.text(barx+barw+0.03,y,status,ha="left",va="center",color=accent,fontproperties=P(9),transform=ax.transAxes)
        else:
            ax.add_patch(Rectangle((barx,y-0.006),barw,0.010,color="#2A2A30",transform=ax.transAxes,zorder=3))
            ax.add_patch(Rectangle((barx,y-0.006),barw*max(.04,health/100.0),0.010,color=hc(health),transform=ax.transAxes,zorder=4))
            ax.text(barx+barw+0.03,y,status,ha="left",va="center",color=hc(health),fontproperties=Pm(9.5),transform=ax.transAxes)
        ax.text(x0+0.075,y-0.018,_SIS_SUB[i],ha="left",va="center",color=FAINT,fontproperties=P(8.5),transform=ax.transAxes)
        if i==weakest:
            ax.text(barx+barw+0.03,y-0.020,"« tu eslabón más débil",ha="left",va="center",color="#D9534F",fontproperties=Li(9),transform=ax.transAxes)
    ax.text(0.10,0.075,"Una cadena se rompe por su eslabón más débil. Ahí empieza tu plan.",
            ha="left",va="center",color=accent,fontproperties=Li(13),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

_SIS_SUB=["Limpiar deuda cara y fugas","Cuántas fuentes te sostienen","Proteger el suelo antes de optimizar",
          "La capa fiscal de cada decisión","Asignar el excedente, no dejarlo parado","Revisar, reequilibrar, repensar",
          "Tener con quién pensar"]

# ============ joyas 0,001% ============
RED="#C9514049"; SANGRE="#C0473B"
def blood_money(out, eur_hora, coste_items, mensaje, accent="#C0473B"):
    """€/hora real vs coste de salud. coste_items=[(etiqueta,sev 0..1),...]"""
    fig,ax=_canvas(); _bg(ax,(0.84,0.84),tint="#231019")
    _vbar(ax,0.085,0.86,"El precio real de tu hora",accent,sz=22)
    ax.text(0.10,0.70,"Te pagan",ha="left",va="center",color=MUTE,fontproperties=P(12),transform=ax.transAxes)
    ax.text(0.10,0.59,"%d"%round(eur_hora),ha="left",va="center",color=WHITE,fontproperties=L(78),transform=ax.transAxes)
    ax.text(0.10+0.030+0.060*len(str(round(eur_hora))),0.585,"€/hora",ha="left",va="center",color=accent,fontproperties=L(30),transform=ax.transAxes)
    ax.text(0.10,0.47,"…pero esa hora te cuesta:",ha="left",va="center",color=MUTE,fontproperties=Pm(12),transform=ax.transAxes)
    yy=0.40; barx=0.10; barw=0.46
    for et,sev in coste_items:
        col="#3FB984" if sev<0.34 else ("#E3B341" if sev<0.67 else accent)
        ax.text(barx,yy+0.018,et,ha="left",va="center",color=WHITE,fontproperties=P(10.5),transform=ax.transAxes)
        ax.add_patch(Rectangle((barx,yy-0.006),barw,0.010,color="#2A1C22",transform=ax.transAxes,zorder=3))
        ax.add_patch(Rectangle((barx,yy-0.006),barw*max(.05,sev),0.010,color=col,transform=ax.transAxes,zorder=4))
        yy-=0.072
    import textwrap; yy-=0.01
    for ln in textwrap.wrap(mensaje,74):
        ax.text(0.10,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes); yy-=0.034
    ax.text(0.10,0.075,"Cambias salud por un capital que luego gastas en recuperar la salud.",
            ha="left",va="center",color=accent,fontproperties=Li(13),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def escudo(out, escenarios, accent=BLUE):
    """escenarios=[(nombre,detalle,salud 0..1),...] 3 elementos. Escudo dividido en bandas."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.82))
    _vbar(ax,0.085,0.88,"Tu escudo financiero",accent,sz=22)
    ax.text(0.107,0.825,_spaced("TRES GOLPES QUE LA VIDA PUEDE DAR, Y CÓMO RESISTES",0).replace("  "," "),
            ha="left",va="center",color=MUTE,fontproperties=P(8.5),transform=ax.transAxes)
    # Paleta APAGADA a proposito. Con los colores saturados anteriores, un cliente con
    # las tres bandas en verde veia un unico bloque verde chillon del tamano de media
    # pagina: parecia un marcador de posicion, no un grafico. Tonos profundos + una
    # ligera degradacion de opacidad hacen que las tres bandas se lean como TRES
    # aunque compartan color.
    def col(s): return "#2E7D5B" if s>=0.6 else ("#A8801F" if s>=0.34 else "#8E3A30")
    ALFA=(0.96,0.80,0.64)
    cx=0.27; top=0.70; w=0.155
    # bandas del escudo (de arriba a abajo): 2 trapecios + triángulo punta
    bands=[(top,top-0.13),(top-0.13,top-0.26)]
    tip_y=top-0.26
    for i,(y0,y1) in enumerate(bands):
        s=escenarios[i][2]; c=col(s)
        ax.add_patch(plt.Polygon([(cx-w,y0),(cx+w,y0),(cx+w,y1),(cx-w,y1)],closed=True,
                     facecolor=c,alpha=ALFA[i],edgecolor="#0F0F12",lw=2.0,
                     transform=ax.transAxes,zorder=4))
    s3=escenarios[2][2]; c3=col(s3)
    ax.add_patch(plt.Polygon([(cx-w,tip_y),(cx+w,tip_y),(cx,tip_y-0.16)],closed=True,
                 facecolor=c3,alpha=ALFA[2],edgecolor="#0F0F12",lw=2.0,
                 transform=ax.transAxes,zorder=4))
    # contorno escudo
    ax.add_patch(plt.Polygon([(cx-w,top),(cx+w,top),(cx+w,tip_y),(cx,tip_y-0.16),(cx-w,tip_y)],
                 closed=True,fill=False,edgecolor=GOLD,lw=1.6,transform=ax.transAxes,zorder=6))
    # etiquetas a la derecha
    import textwrap
    lx=0.52; ys=[0.635,0.50,0.365]
    for i,(nombre,det,s) in enumerate(escenarios):
        c=col(s)
        ax.add_patch(Circle((lx-0.03,ys[i]+0.008),0.009,color=c,transform=ax.transAxes,zorder=5))
        ax.text(lx,ys[i]+0.02,nombre,ha="left",va="center",color=WHITE,fontproperties=Lr(13),transform=ax.transAxes)
        for j,ln in enumerate(textwrap.wrap(det,46)):
            ax.text(lx,ys[i]-0.008-j*0.026,ln,ha="left",va="top",color=MUTE,fontproperties=P(9.3),transform=ax.transAxes)
    ax.text(0.10,0.085,"Un escudo no se forja en la tormenta. Se forja antes.",
            ha="left",va="center",color=accent,fontproperties=Li(13),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def coste_ego(out, gasto_mes, anos, capital, n_anos=25, accent=GOLD):
    fig,ax=_canvas(); _bg(ax,(0.84,0.82),tint="#16151A")
    _vbar(ax,0.085,0.86,"El precio que pagas por parecer rico",accent,sz=19)
    ax.text(0.10,0.62,"Ese gasto de imagen te roba",ha="left",va="center",color=MUTE,fontproperties=P(12),transform=ax.transAxes)
    txt=("%.1f"%anos).replace(".",",").replace(",0","")
    ax.text(0.10,0.50,txt,ha="left",va="center",color=accent,fontproperties=L(86),transform=ax.transAxes)
    ax.text(0.12+0.066*len(txt)+0.02,0.495,("AÑO" if txt=="1" else "AÑOS"),ha="left",va="center",color=WHITE,fontproperties=L(30),transform=ax.transAxes)
    ax.text(0.10,0.40,_spaced("DE TU LIBERTAD, RETRASADA",1),ha="left",va="center",color=MUTE,fontproperties=P(10),transform=ax.transAxes)
    import textwrap
    msg=("Gastas %s €/mes en sostener una imagen. Invertido al 5%% real hasta tu jubilación (unos %d años), ese mismo "
         "dinero sumaría unos %s y adelantaría tu libertad %s. Ese coche, esa marca, esa mesa del mejor "
         "restaurante: su precio real no es lo que pagaste, son los años de tu vida que cuestan.") % (
         "{:,.0f}".format(gasto_mes).replace(",","."), int(n_anos), "{:,.0f} €".format(capital).replace(",","."),
         (txt+" año" if txt in ("1","1,0") else txt+" años"))
    yy=0.30
    for ln in textwrap.wrap(msg,74):
        ax.text(0.10,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes); yy-=0.034
    ax.text(0.10,0.085,"No pagas por el objeto. Pagas por los años.",ha="left",va="center",color=accent,fontproperties=Li(13),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def arrepentimiento(out, findes, edad_hijo, accent=GOLD):
    fig,ax=_canvas(); _bg(ax,(0.82,0.80),tint="#14202A")
    _vbar(ax,0.085,0.87,"Lo que el dinero no te devuelve",accent,sz=20)
    ax.text(0.10,0.70,"Te quedan, aproximadamente,",ha="left",va="center",color=MUTE,fontproperties=P(12),transform=ax.transAxes)
    ax.text(0.10,0.575,"{:,}".format(findes).replace(",","."),ha="left",va="center",color=accent,fontproperties=L(86),transform=ax.transAxes)
    ax.text(0.10,0.475,_spaced("FINES DE SEMANA DE SU INFANCIA",1),ha="left",va="center",color=WHITE,fontproperties=P(11),transform=ax.transAxes)
    # puntos: findes restantes vs vividos (hasta 18*52)
    total=18*52; viv=max(0,total-findes)
    import numpy as _np
    cols=14; rows=12; n=cols*rows
    for k in range(n):
        rx=0.10+(k%cols)*0.018; ry=0.38-(k//cols)*0.020
        frac=k/n
        c=accent if frac>=viv/total else "#303037"
        ax.add_patch(Circle((rx,ry),0.004,color=c,transform=ax.transAxes,zorder=4))
    import textwrap
    msg=("Tu hijo tiene %d años. Cada fin de semana que cambias por una hora más de trabajo para pagar algo más grande, no vuelve. El patrimonio se reconstruye; estos sábados, no.") % edad_hijo
    yy=0.37
    for ln in textwrap.wrap(msg,30):
        ax.text(0.55,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes); yy-=0.036
    ax.text(0.10,0.085,"Tu libertad financiera no es para ti: es para estar.",ha="left",va="center",color=accent,fontproperties=Li(13),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def acelerador_10x10(out, cilindros, anos_delta, enemy_nombre, enemy_motivo, accent=GOLD, y_plan=None, inalcanzable=False, topado=False):
    """4 cilindros (panel de control) + payoff en años. cilindros=[(nombre,actual,objetivo,signo),...]"""
    fig,ax=_canvas(); _bg(ax,(0.84,0.20),tint="#141417")
    _vbar(ax,0.085,0.90,"El Acelerador 10×10",accent,sz=23)
    ax.text(0.107,0.85,"Cuatro ajustes del 10% que no se suman: se multiplican.",
            ha="left",va="center",color=MUTE,fontproperties=Li(12),transform=ax.transAxes)
    # 4 cilindros
    xs=[0.16,0.37,0.58,0.79]; cy0=0.50; cy1=0.74; w=0.052
    for i,(nombre,actual,objetivo,signo) in enumerate(cilindros):
        x=xs[i]
        ax.text(x,0.80,nombre.upper(),ha="center",va="center",color=WHITE,fontproperties=Pm(9.5),transform=ax.transAxes)
        ax.text(x,0.768,signo,ha="center",va="center",color=accent,fontproperties=Pm(9),transform=ax.transAxes)
        ax.add_patch(FancyBboxPatch((x-w,cy0),2*w,cy1-cy0,boxstyle="round,pad=0.002,rounding_size=0.014",
                     facecolor="#1C1C21",edgecolor="#34343B",lw=1.2,transform=ax.transAxes,zorder=3))
        fillh=(cy1-cy0)*0.45
        ax.add_patch(Rectangle((x-w+0.004,cy0+0.004),2*w-0.008,fillh,color=BLUE,alpha=0.55,transform=ax.transAxes,zorder=4))
        ax.plot([x-w,x+w],[cy0+(cy1-cy0)*0.82]*2,color=accent,lw=2,transform=ax.transAxes,zorder=5)
        ax.text(x,cy0-0.035,actual,ha="center",va="center",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
        ax.fill([x-0.008,x+0.008,x],[cy0-0.058,cy0-0.058,cy0-0.072],color=accent,transform=ax.transAxes,zorder=5)
        ax.text(x,cy0-0.098,objetivo,ha="center",va="center",color=WHITE,fontproperties=Pm(10),transform=ax.transAxes)
    # payoff
    if inalcanzable and y_plan is not None and y_plan<80:
        ax.text(0.5,0.30,"Hoy, a tu ritmo actual, tu libertad no llega.",ha="center",va="center",color=MUTE,fontproperties=P(12),transform=ax.transAxes)
        ax.text(0.5,0.205,"Con el plan: en ~%d años"%int(round(y_plan)),ha="center",va="center",color=accent,fontproperties=L(40),transform=ax.transAxes)
    else:
        ax.text(0.5,0.30,"Resultado: tu libertad llega",ha="center",va="center",color=MUTE,fontproperties=P(12),transform=ax.transAxes)
        # Sin decimales: "23,4 años antes" no se dice, y en cuerpo 46 el decimal
        # solo resta. Si la cifra viene topada por el horizonte del cliente, se
        # escribe "mas de N": es lo unico honesto cuando el calculo daba mas.
        txt="%d"%round(anos_delta)
        _uni="año antes" if txt=="1" else "años antes"
        _pre="más de " if topado else ""
        ax.text(0.5,0.205,_pre+txt+" "+_uni,ha="center",va="center",color=accent,fontproperties=L(46 if not topado else 38),transform=ax.transAxes)
    import textwrap
    cap="Tu cilindro más difícil será %s: %s. Ahí es donde se gana o se pierde la fórmula."%(enemy_nombre,enemy_motivo)
    _lineas = textwrap.wrap(cap, 86)
    # El parrafo crecia hacia ABAJO desde un punto fijo y la nota legal estaba clavada
    # en 0.04: con tres lineas se montaban una encima de otra. Ahora el bloque se
    # coloca contando desde la nota hacia arriba, asi que nunca se pisan.
    _alto = 0.028 * len(_lineas)
    yy = 0.075 + _alto
    for ln in _lineas:
        ax.text(0.5,yy,ln,ha="center",va="top",color=MUTE,fontproperties=P(9.5),transform=ax.transAxes); yy-=0.028
    ax.text(0.5,0.035,"Objetivo de rentabilidad ilustrativo; no es una garantía.",ha="center",va="center",color=FAINT,fontproperties=P(7.5),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

PLAN_R = 0.07   # rentabilidad REAL del plan, la misma en todo el libro

def plan10_serie(cap0, ing_m, gas_m, anos, r=PLAN_R):
    """UNICA definicion del plan de las 4 palancas: ingresos +10%/año los 10 primeros años,
    gasto -10% una vez, todo el excedente reinvertido al 7% real. La usan la tabla año a
    año, la pagina del acelerador y el grafico "El mapa de tu futuro": antes cada una tenia
    su propio modelo y daban edades de libertad distintas (55, 59...)."""
    w=float(cap0 or 0); ig=float(ing_m or 0)*12.0; gs=float(gas_m or 0)*12.0; out=[w]
    for t in range(int(anos)):
        if t<10: ig*=1.10
        if t==0: gs*=0.90
        w=w*(1+r)+max(0.0,ig-gs); out.append(w)
    return out

def plan10_anios(cap0, ing_m, gas_m, num, max_anos=80):
    s=plan10_serie(cap0, ing_m, gas_m, max_anos)
    for i,v in enumerate(s):
        if num and v>=num: return i
    return max_anos+1

def acelerador_tabla(out, ing_m, gas_m, pat, num, accent=GOLD, vos=False):
    """Proyección a 10 años con las 4 palancas: ingresos +10%/año, gasto −10% (una vez),
    rentabilidad 10% (media histórica del S&P 500), patrimonio compuesto. Tabla año a año."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.20),tint="#141417")
    _vbar(ax,0.085,0.91,("Vuestro" if vos else "Tu")+" acelerador, año a año",accent,sz=20)
    ax.text(0.107,0.862,_spaced("PROYECCIÓN A 10 AÑOS",1),ha="left",va="center",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
    ax.text(0.107,0.832,"Si cumples las 4 palancas: ingresos +10%/año · gasto −10% una vez · rentabilidad ~7% real (bolsa mundial, histórico) · todo reinvertido.",
            ha="left",va="center",color=FAINT,fontproperties=P(7.6),transform=ax.transAxes)
    _ser=plan10_serie(pat, ing_m, gas_m, 10)
    rows=[]; ig=float(ing_m or 0)*12.0; gs=float(gas_m or 0)*12.0; y_lib=None
    for t in range(1,11):
        ig*=1.10
        if t==1: gs*=0.90
        aho=max(0.0,ig-gs)
        w=_ser[t]
        pc=int(round(100*w/num)) if num else 0
        if y_lib is None and num and w>=num: y_lib=t
        rows.append((t,ig/12.0,gs/12.0,aho,w,pc))
    def _e(n): return ("{:,.0f}".format(n).replace(",","."))+" €"
    def _ek(n): return (("{:,.0f}".format(n/1000.0).replace(",","."))+"k €") if n>=1000 else _e(n)
    cols=[("AÑO",0.11,"left"),("INGRESO",0.31,"right"),("GASTO",0.47,"right"),("AHORRO/AÑO",0.67,"right"),("CAPITAL",0.86,"right"),("%",0.965,"right")]
    ytop=0.78; rh=0.0505
    for (h,x,al) in cols:
        ax.text(x,ytop,h,ha=al,va="center",color=accent,fontproperties=Pm(8),transform=ax.transAxes)
    ax.plot([0.10,0.97],[ytop-0.020,ytop-0.020],color="#3A3A40",lw=0.8,transform=ax.transAxes)
    for i,(t,im,gm,ah,pw,pc) in enumerate(rows):
        yy=ytop-0.044-i*rh
        hl=(y_lib is not None and t==y_lib)
        ax.text(0.11,yy,"Año %d"%t,ha="left",va="center",color=(accent if hl else MUTE),fontproperties=(Pm(9) if hl else P(9)),transform=ax.transAxes)
        ax.text(0.31,yy,_e(im),ha="right",va="center",color=WHITE,fontproperties=P(8.4),transform=ax.transAxes)
        ax.text(0.47,yy,_e(gm),ha="right",va="center",color=MUTE,fontproperties=P(8.4),transform=ax.transAxes)
        ax.text(0.67,yy,_e(ah),ha="right",va="center",color=WHITE,fontproperties=P(8.4),transform=ax.transAxes)
        ax.text(0.86,yy,_ek(pw),ha="right",va="center",color=accent,fontproperties=Pm(9),transform=ax.transAxes)
        ax.text(0.965,yy,("%d%%"%pc if pc<100 else "100%"),ha="right",va="center",color=(accent if pc>=100 else MUTE),fontproperties=P(8.4),transform=ax.transAxes)
    final=rows[-1]
    if y_lib:
        head=(("Con las 4 palancas, vuestra" if vos else "Con las 4 palancas, tu")+" libertad llegaría en el año %d.") % y_lib
    else:
        head=(("En 10 años recorréis el %d%% del camino a vuestra libertad." if vos else "En 10 años recorres el %d%% del camino a tu libertad.")) % final[5]
    ax.text(0.11,0.140,head,ha="left",va="center",color=WHITE,fontproperties=L(19),transform=ax.transAxes)
    ax.text(0.11,0.098,"Cuatro palancas que no se suman: se multiplican. De %s a %s de capital invertido en una década."
            % (_ek(float(pat or 0)),_ek(final[4])),ha="left",va="top",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
    ax.text(0.11,0.034,"Proyección ilustrativa con objetivos exigentes; no es una garantía. La rentabilidad real varía cada año.",
            ha="left",va="center",color=FAINT,fontproperties=P(7),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def barrera_100k(out, p0, aho_m, r, valle_caption, accent=GOLD):
    """El gráfico de la inflexión cruzada: aportaciones (esfuerzo) vs interés (tu dinero)."""
    import numpy as _np
    aho_y=aho_m*12.0; rr=r/100.0
    YRS=25
    aport=[]; total=[]; w=p0; ac=p0
    for t in range(YRS+1):
        aport.append(ac); total.append(w)
        w=w*(1+rr)+aho_y; ac=ac+aho_y
    aport=_np.array(aport); total=_np.array(total); interes=_np.clip(total-aport,0,None)
    # punto de inflexión: interés anual > aportación anual  => patrimonio = aho_y/rr
    infl=aho_y/rr if rr>0 else None
    # año en que se alcanza 100k
    y100=next((t for t in range(YRS+1) if total[t]>=100000),None)
    fig=plt.figure(figsize=A4,dpi=100); axm=fig.add_axes([0,0,1,1]); axm.set_xlim(0,1); axm.set_ylim(0,1); axm.axis("off")
    _bg(axm,(0.84,0.20),tint="#141417")
    _vbar(axm,0.085,0.90,"El nacimiento de tu empleado invisible",accent,sz=18)
    axm.text(0.107,0.85,_spaced("LA BARRERA DE LOS 100.000 €",1),ha="left",va="center",color=MUTE,fontproperties=P(9),transform=axm.transAxes)
    # Se parte en DOS lineas: en una sola se salia del papel y quedaba cortada a media
    # palabra en el borde derecho ("...trabaja mas que t"). Un texto cortado por el
    # margen destruye mas credibilidad que cualquier problema de color.
    for _i,_ln in enumerate(["Gris: lo que aportas tú. Oro: lo que tu dinero genera solo, por interés compuesto al ~%d%%."%round(r),
                             "Donde se cruzan, tu dinero trabaja más que tú."]):
        axm.text(0.107,0.812-_i*0.022,_ln,ha="left",va="center",color=FAINT,
                 fontproperties=P(8),transform=axm.transAxes)
    # eje del gráfico
    # Sube el suelo del grafico: con bottom=0.30 la etiqueta del eje "años" y la leyenda
    # se montaban encima del titular de abajo. Mismo techo (0.75), mas aire debajo.
    ax=fig.add_axes([0.11,0.325,0.80,0.425]); ax.set_facecolor("none")
    yrs=_np.arange(YRS+1)
    ax.fill_between(yrs,0,aport,color="#7A7466",alpha=0.45,zorder=3,label="Tu esfuerzo (lo que aportas)")
    ax.fill_between(yrs,aport,total,color=accent,alpha=0.55,zorder=4,label="El esfuerzo de tu dinero (interés)")
    ax.plot(yrs,total,color="#FFFFFF",lw=1.4,zorder=5)
    ax.axhline(100000,color=accent,lw=1,ls=(0,(4,3)),zorder=6)
    # Separado del eje Y y con fondo propio: pegado al margen se montaba con las marcas
    # del eje y se leia como un numero duplicado.
    ax.text(YRS*0.07,104000,"100.000 €",color=accent,fontproperties=P(8.5),
            bbox=dict(facecolor="#0B1520",edgecolor="none",pad=1.6,alpha=0.85),zorder=7)
    if y100 is not None:
        ax.scatter([y100],[total[y100]],s=42,color="#FFFFFF",zorder=8)
    for sp in ax.spines.values(): sp.set_color("#323239")
    ax.tick_params(colors="#A39E92",labelsize=7.5)
    ax.set_xlabel("años",color="#A39E92",fontsize=8); ax.set_xlim(0,YRS)
    ax.set_ylim(0,max(total)*1.05)
    import matplotlib.ticker as _mt
    ax.yaxis.set_major_formatter(_mt.FuncFormatter(lambda v,_: ("%dk"%(v/1000)) if v>=1000 else "0"))
    # leyenda manual
    axm.add_patch(Rectangle((0.12,0.245),0.018,0.010,color="#7A7466",alpha=0.7,transform=axm.transAxes))
    axm.text(0.145,0.25,"Tu esfuerzo (lo que aportas de tu bolsillo)",ha="left",va="center",color=MUTE,fontproperties=P(8.5),transform=axm.transAxes)
    axm.add_patch(Rectangle((0.55,0.245),0.018,0.010,color=accent,alpha=0.8,transform=axm.transAxes))
    axm.text(0.575,0.25,"El esfuerzo de tu dinero (interés compuesto)",ha="left",va="center",color=MUTE,fontproperties=P(8.5),transform=axm.transAxes)
    # === El empleado invisible (personalizado): cada uno aporta lo que tú ahorras al año ===
    import textwrap
    def _yr_to(target):
        ww=p0
        for t in range(0,61):
            if ww>=target: return t
            ww=ww*(1+rr)+aho_y
        return None
    def _ck(n): return ("%.0fk"%(n/1000.0)) if n>=1000 else ("%.0f"%n)
    emp_cap=(aho_y/rr) if (rr>0 and aho_y>0) else 0.0   # 1 empleado = capital que genera tu ahorro anual
    amts=[emp_cap,2*emp_cap,3*emp_cap] if emp_cap>0 else [100000,200000,300000]
    yr1=_yr_to(amts[0]); yr2=_yr_to(amts[1]); yr3=_yr_to(amts[2])
    _aho_fmt=("{:,.0f} €".format(aho_y).replace(",",".")) if aho_y>0 else "—"
    if p0>=amts[0]:
        head="Tu primer empleado invisible ya trabaja para ti."
    elif yr1 is not None:
        head="Contratas tu primer empleado invisible en %d años." % yr1
    else:
        head="Tu primer empleado invisible: tu próximo gran hito."
    axm.text(0.11,0.212,head,ha="left",va="center",color=WHITE,fontproperties=L(20),transform=axm.transAxes)
    sub=("Un «empleado invisible» es el capital que, él solo, te aporta cada año lo mismo que ahorras tú (~%s). "
         "El primero iguala tu esfuerzo; con tres, tu dinero rinde el triple que tú. Los 100.000 € de Munger son la "
         "barrera donde ese compuesto se vuelve imparable." % _aho_fmt)
    yy=0.192
    for ln in textwrap.wrap(sub,104):
        axm.text(0.11,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(8.6),transform=axm.transAxes); yy-=0.022
    def _yrtxt(yr):
        if yr is None: return "a largo plazo"
        if yr<=0: return "ya lo tienes"
        return "en %d años" % yr
    cards=[("1.er EMPLEADO",_ck(amts[0]),yr1),("2.º EMPLEADO",_ck(amts[1]),yr2),("3.er EMPLEADO",_ck(amts[2]),yr3)]
    for (tit,amt,yr),x in zip(cards,[0.13,0.40,0.67]):
        axm.text(x,0.118,tit,ha="left",va="center",color=accent,fontproperties=Pm(9),transform=axm.transAxes)
        axm.text(x,0.086,amt,ha="left",va="center",color=WHITE,fontproperties=L(19),transform=axm.transAxes)
        axm.text(x,0.056,_yrtxt(yr),ha="left",va="center",color=MUTE,fontproperties=P(8.5),transform=axm.transAxes)
    axm.text(0.11,0.024,"Cada empleado aporta ~%s/año (lo que ahorras tú) a un ~%d%% anual. Ilustrativo, no garantizado."
             % (_aho_fmt,round(r)),ha="left",va="center",color=FAINT,fontproperties=P(7),transform=axm.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def mapa_friccion(out, nA, nB, zonas, accent=BLUE):
    """Zonas €-exactas de conflicto de la pareja. zonas=[(titulo,a_stance,b_stance,trigger),...]"""
    fig,ax=_canvas(); _bg(ax,(0.84,0.84))
    _vbar(ax,0.085,0.90,"Vuestro Mapa de Fricción",accent,sz=21)
    ax.text(0.107,0.85,"Las zonas exactas donde el dinero os enfrenta — y el momento en que salta.",
            ha="left",va="center",color=MUTE,fontproperties=Li(11.5),transform=ax.transAxes)
    cA="#8C8577"; cB="#E3B341"
    # cabecera nombres
    ax.text(0.27,0.795,nA.upper(),ha="center",va="center",color=cA,fontproperties=Pm(10),transform=ax.transAxes)
    ax.text(0.73,0.795,nB.upper(),ha="center",va="center",color=cB,fontproperties=Pm(10),transform=ax.transAxes)
    import textwrap
    top=0.74; h=0.205
    for i,(tit,a,b,trig) in enumerate(zonas[:3]):
        y=top-i*h
        ax.add_patch(FancyBboxPatch((0.09,y-h+0.03),0.82,h-0.04,boxstyle="round,pad=0.004,rounding_size=0.012",
                     facecolor="#17171B",edgecolor="#2E2E35",lw=1,transform=ax.transAxes,zorder=2))
        ax.text(0.5,y-0.005,tit,ha="center",va="center",color=WHITE,fontproperties=Lr(14),transform=ax.transAxes)
        # stances enfrentados
        ax.fill([0.49,0.51,0.50],[y-0.055,y-0.055,y-0.075],color="#C0473B",transform=ax.transAxes,zorder=4)
        ax.text(0.495,y-0.048,"",ha="center")
        yy=y-0.05
        for j,ln in enumerate(textwrap.wrap("«%s»"%a,30)):
            ax.text(0.27,yy-j*0.026,ln,ha="center",va="top",color="#E6DAB8",fontproperties=P(9.3),transform=ax.transAxes)
        for j,ln in enumerate(textwrap.wrap("«%s»"%b,30)):
            ax.text(0.73,yy-j*0.026,ln,ha="center",va="top",color="#F0D79A",fontproperties=P(9.3),transform=ax.transAxes)
        # detonante
        ax.text(0.5,y-h+0.072,"SALTA CUANDO  ·  %s"%trig.upper(),ha="center",va="center",
                color="#C9756A",fontproperties=Pm(8),transform=ax.transAxes)
    ax.text(0.10,0.06,"Ver la grieta no la abre: la desactiva. Lo que se nombra, se puede negociar.",
            ha="left",va="center",color=accent,fontproperties=Li(12),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def _eur0(n):
    try: return "{:,.0f} €".format(float(n)).replace(",",".")
    except Exception: return "—"

def esfuerzo_vital(out, nA, nB, pctA, pctB, modelo, micro, accent=BLUE, capA=None, capB=None):
    """50/50 en dinero != 50/50 en esfuerzo. Barras: % del sueldo en lo comun + capacidad de ahorro restante."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.84))
    _vbar(ax,0.085,0.90,"El esfuerzo no se reparte como el dinero",accent,sz=18)
    ax.text(0.107,0.852,_spaced("VUESTRO MODELO: %s"%modelo.upper(),0).replace("  "," "),
            ha="left",va="center",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
    ax.text(0.10,0.79,"Qué porcentaje del sueldo de cada uno se evapora en los gastos comunes:",
            ha="left",va="center",color=MUTE,fontproperties=P(10.5),transform=ax.transAxes)
    cA="#8C8577"; cB="#E3B341"
    def row(y,nombre,pct,c):
        ax.text(0.10,y+0.035,nombre,ha="left",va="center",color=WHITE,fontproperties=Lr(13),transform=ax.transAxes)
        ax.text(0.90,y+0.035,"%d%%"%round(pct),ha="right",va="center",color=c,fontproperties=L(24),transform=ax.transAxes)
        ax.add_patch(Rectangle((0.10,y),0.80,0.026,color="#16243A",transform=ax.transAxes,zorder=3))
        ax.add_patch(Rectangle((0.10,y),0.80*max(.02,min(1,pct/100.0)),0.026,color=c,transform=ax.transAxes,zorder=4))
    row(0.665,nA,pctA,cA); row(0.565,nB,pctB,cB)
    my=0.40
    if capA is not None and capB is not None:
        ax.text(0.10,0.485,"Y LO QUE LE QUEDA A CADA UNO PARA AHORRAR LO SUYO, TRAS LO COMÚN:",
                ha="left",va="center",color="#C9B98F",fontproperties=P(8.5),transform=ax.transAxes)
        def cap(x,nombre,val,c):
            ax.text(x,0.435,nombre,ha="left",va="center",color=c,fontproperties=Pm(9.5),transform=ax.transAxes)
            ax.text(x,0.388,_eur0(val),ha="left",va="center",color=WHITE,fontproperties=L(23),transform=ax.transAxes)
        cap(0.10,nA,capA,cA); cap(0.52,nB,capB,cB)
        my=0.31
    import textwrap; yy=my
    for ln in textwrap.wrap(micro,84):
        ax.text(0.10,yy,ln,ha="left",va="top",color=MUTE,fontproperties=P(10),transform=ax.transAxes); yy-=0.030
    ax.text(0.10,0.075,"Un reparto justo de dinero puede ser un reparto injusto de futuro.",
            ha="left",va="center",color=accent,fontproperties=Li(13),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def balanza_aportacion(out, nA, nB, econA, econB, hogarA, hogarB, verdict, accent=BLUE):
    """Las dos monedas: aportación económica (%) y aportación al hogar (%). econA+econB=100, idem hogar."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.84))
    _vbar(ax,0.085,0.90,"Las dos monedas de una familia",accent,sz=20)
    ax.text(0.107,0.85,"Una casa no se sostiene solo con dinero. Esto es lo que cada uno aporta de verdad.",
            ha="left",va="center",color=MUTE,fontproperties=Li(11.5),transform=ax.transAxes)
    cA="#8C8577"; cB="#E3B341"
    ax.text(0.27,0.80,nA.upper(),ha="center",va="center",color=cA,fontproperties=Pm(10),transform=ax.transAxes)
    ax.text(0.73,0.80,nB.upper(),ha="center",va="center",color=cB,fontproperties=Pm(10),transform=ax.transAxes)
    def split(y,titulo,a,b):
        ax.text(0.10,y+0.052,titulo,ha="left",va="center",color=WHITE,fontproperties=Lr(13),transform=ax.transAxes)
        ax.add_patch(Rectangle((0.10,y),0.80*(a/100.0),0.034,color=cA,transform=ax.transAxes,zorder=4))
        ax.add_patch(Rectangle((0.10+0.80*(a/100.0),y),0.80*(b/100.0),0.034,color=cB,transform=ax.transAxes,zorder=4))
        ax.text(0.11,y+0.017,"%d%%"%round(a),ha="left",va="center",color="#0C0C0E",fontproperties=Pb(10),transform=ax.transAxes)
        ax.text(0.89,y+0.017,"%d%%"%round(b),ha="right",va="center",color="#0C0C0E",fontproperties=Pb(10),transform=ax.transAxes)
    split(0.64,"Aportación económica",econA,econB)
    split(0.50,"Aportación al hogar y los cuidados",hogarA,hogarB)
    # veredicto
    import textwrap
    ax.add_patch(FancyBboxPatch((0.09,0.20),0.82,0.16,boxstyle="round,pad=0.006,rounding_size=0.012",
                 facecolor="#17171B",edgecolor="#2E2E35",lw=1,transform=ax.transAxes,zorder=2))
    yy=0.325
    for ln in textwrap.wrap(verdict,84):
        ax.text(0.12,yy,ln,ha="left",va="top",color=WHITE,fontproperties=P(10),transform=ax.transAxes); yy-=0.030
    ax.text(0.10,0.10,"Antes de repartir el dinero, reconoced las dos monedas. Ahí empieza la justicia real.",
            ha="left",va="center",color=accent,fontproperties=Li(12),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def anzuelo(out, items, url, accent=GOLD):
    """Página-anzuelo T1: lo que espera en el Libro completo (T2)."""
    fig,ax=_canvas(); _bg(ax,(0.84,0.20),tint="#1A1A1F")
    _vbar(ax,0.085,0.86,"Has visto tu diagnóstico.",accent,sz=21)
    ax.text(0.107,0.805,"No has visto tu Libro.",ha="left",va="center",color=WHITE,fontproperties=L(21),transform=ax.transAxes)
    ax.text(0.10,0.73,"Esto es solo el espejo. El Libro Financiero completo abre, con tus mismos datos:",
            ha="left",va="top",color=MUTE,fontproperties=P(11),transform=ax.transAxes)
    yy=0.66
    for it in items:
        ax.fill([0.105,0.119,0.112],[yy-0.004,yy-0.004,yy+0.010],color=accent,transform=ax.transAxes,zorder=5)
        ax.text(0.14,yy+0.004,it,ha="left",va="center",color=WHITE,fontproperties=P(10.5),transform=ax.transAxes); yy-=0.048
    ax.add_patch(FancyBboxPatch((0.09,0.10),0.82,0.12,boxstyle="round,pad=0.006,rounding_size=0.012",
                 facecolor="#17171B",edgecolor=accent,lw=1.2,transform=ax.transAxes,zorder=2))
    ax.text(0.5,0.175,"Desbloquea El Libro Financiero completo",ha="center",va="center",color=accent,fontproperties=L(15),transform=ax.transAxes)
    ax.text(0.5,0.135,url,ha="center",va="center",color=MUTE,fontproperties=P(9),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out

def cover_pareja(out, nA, nB, fecha, ref="ITAP", linea=None):
    fig,ax=_canvas(); _bg(ax,(0.80,0.86))
    _emblem(ax,0.5,0.845)
    ax.text(0.5,0.78,_spaced("ADAPTA  FAMILY  OFFICE",1),ha="center",va="center",color=MUTE,fontproperties=P(8.5),transform=ax.transAxes)
    ax.text(0.5,0.66,_spaced("VUESTRO LIBRO FINANCIERO"),ha="center",va="center",color=BLUE_L,fontproperties=Pm(10),transform=ax.transAxes)
    ax.text(0.5,0.565,"EL LIBRO DE",ha="center",va="center",color=WHITE,fontproperties=L(30),transform=ax.transAxes)
    nombres=("%s  &  %s"%(nA.upper(),nB.upper()))
    fs=34 if len(nombres)<=22 else (26 if len(nombres)<=30 else 20)
    ax.text(0.5,0.475,nombres,ha="center",va="center",color=BLUE,fontproperties=L(fs),transform=ax.transAxes)
    ax.plot([0.42,0.58],[0.42,0.42],color=BLUE,lw=1.6,transform=ax.transAxes)
    ax.text(0.5,0.375,_spaced("DOS VIDAS · UNA ECONOMÍA",1),ha="center",va="center",color=MUTE,fontproperties=P(10),transform=ax.transAxes)
    if linea:
        ax.text(0.5,0.30,linea,ha="center",va="center",color=BLUE_L,fontproperties=Pm(12),transform=ax.transAxes)
    ax.text(0.5,0.17,"Edición de Pareja",ha="center",va="center",color=FAINT,fontproperties=P(9.5),transform=ax.transAxes)
    ax.text(0.5,0.075,"DOCUMENTO CONFIDENCIAL · %s · USO PRIVADO"%ref,ha="center",va="center",color=FAINT,fontproperties=P(7),transform=ax.transAxes)
    ax.text(0.5,0.05,fecha,ha="center",va="center",color=FAINT,fontproperties=P(7.5),transform=ax.transAxes)
    fig.savefig(out,dpi=130); _cerrar(fig); return out
