# Diagnóstico Adapta · en pausa (diciembre 2026)

Estado a 14-12-2026. Todo el trabajo está en este repositorio (GitHub `Javiermendezdiaz/diagnostico-financiero`, rama `main`) y en esta carpeta de OneDrive. Nada depende del servidor para conservarse.

## Por qué se pausa
- Del 27-oct al 2-dic: unas 10 visitas reales al mes, 1 test empezado, 0 terminados, 0 compras.
- El producto funciona (probado de punta a punta en producción); lo que faltó fue tráfico.
- Se baja el servidor a coste 0 para no pagar mientras no entre nadie.

## Qué hay construido (listo para usar)
- **Web** (GitHub Pages, gratis): `inicio.html` (portada + calculadora), `indice.html` (nota gratis con captura de email), `planes.html`, `metodologia.html` (fuentes verificadas), `visitas.html` (panel privado, requiere ADMIN_KEY).
- **Cuestionario** `empezar2.html`: sin muro de entrada, números primero, primer resultado (Número de Libertad) hacia la pregunta 18, nombre y email al final, pago con Stripe en el adelanto.
- **Servidor** `app.py` (FastAPI en Render): genera los PDF, cobra (Stripe), envía emails (Resend), mide visitas.
- **Informes**: individual (~70 págs., 3 partes, crema) y pareja (~55 págs., 3 partes). Plan de 72 h imprimible + recordatorios .ics. Control de calidad visual antes de enviar (`qa_visual.py`).
- **Tests**: `python test_numeros.py` (54 comprobaciones de cifras) y `python probar_pareja.py`.

## Cómo retomarlo (unos 10-15 minutos)
1. Render → servicio `diagnostico-financiero-app` → si está en plan Free, subirlo a **Starter** (evita la espera de ~1 min del primer visitante).
2. Si se quiere guardar datos entre reinicios: añadir un **Disk** de 1 GB y la variable de entorno `ITAP_DATA_DIR` con su ruta de montaje.
3. Comprobar variables de entorno: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `RESEND_API_KEY`, `ADMIN_KEY`, `NOTIFY_EMAIL`.
4. Compra de prueba con el código **ADAPTAVIP** (0 €) y un email real para ver que llega el libro con sus adjuntos.

## Pareja: en pausa (14-12-2026)
- En el plan gratis el servidor borra sus datos al reiniciarse (tras 15 min sin uso o al actualizar la web). La pareja puede responder días después, así que la compra del primero se perdería: **inasumible**. Por eso:
  - La web ya no vende el de pareja: los botones llevan a WhatsApp («lo preparamos con vosotros») y `empezar2.html?tier=3` muestra ese aviso.
  - El servidor rechaza cobrar el de pareja salvo que exista la variable `PAREJA_ACTIVA=1`.
  - Se quitó el enlace «Leerlo en el móvil» (también caducaba con los reinicios); el PDF va adjunto al email.
- Para reactivarlo: plan Starter + disco 1 GB + `ITAP_DATA_DIR` + `PAREJA_ACTIVA=1`, devolver los botones a `empezar2.html?tier=3` y probar una pareja con días de diferencia.
- Individual: sigue a la venta. Si el servidor se reinicia mientras la persona mira su adelanto, al pagar se rehace su sesión sola con sus respuestas (no repite nada). Es 100 % individual: solo sus cifras, aunque viva en pareja.

## Memoria (resuelto el 14-12-2026)
- La primera prueba de pareja en el plan Free (512 MB) reventó la memoria. Se optimizó sin cambiar un píxel (tema_claro por franjas y en el sitio; fondos en float32): pareja 254 → 200 MB, individual 271 → 192 MB.
- Repetida en producción tras el cambio: individual (70 págs.) y pareja (54 págs.) generados y enviados, sin reinicios.
- Si un día crece el informe o el tráfico y vuelve a avisar Render de memoria: instancia de 2 GB o seguir optimizando.

## Lo que aprendimos (para no repetirlo)
- La gente de LinkedIn hace el test gratis de la nota, no el de pago: en frío, gratis sí; pagar, no.
- El diagnóstico vale más como **puerta a reuniones** (Javier cierra ~100 % al sentarse) que como producto de 19-39 €.
- Si se retoma: regalarlo con ADAPTAVIP a contactos cálidos y prescriptores («hazte esto antes de vernos»), con enlaces etiquetados `?de=wa-…` / `?de=presc-…` para medir.
