/* Adapta · Google Analytics 4 y Microsoft Clarity, SOLO con consentimiento.
   Mismos identificadores que adaptafamilyoffice.com para ver el recorrido completo.
   RGPD / LSSI:
   - Por defecto no se carga nada de Google ni de Microsoft: ni scripts, ni cookies, ni peticiones.
   - Se carga solo si el visitante pulsa «Aceptar». «Rechazar» tiene el mismo peso.
   - La elección se guarda un año en una cookie propia (adapta-cookie-consent), como en la web principal.
   - Clarity enmascara todo el texto en las páginas del test y del informe (data-clarity-mask en <body>):
     se ven clics y desplazamiento, nunca las respuestas.
   - Cualquier enlace con data-adapta-cookies vuelve a abrir el aviso para cambiar la elección. */
(function () {
  var GA4 = 'G-3TJNVNR1WD';
  var CLARITY = 'wlt3fb4idq';
  var KEY = 'adapta-cookie-consent';
  var UN_ANO = 60 * 60 * 24 * 365;

  function leer() {
    try {
      var c = document.cookie.split('; ').filter(function (x) { return x.indexOf(KEY + '=') === 0; })[0];
      if (!c) return null;
      var v = decodeURIComponent(c.split('=').slice(1).join('='));
      if (v === 'accept') return { m: true };
      if (v === 'reject') return { m: false };
      return { m: !!JSON.parse(v).m };
    } catch (e) { return null; }
  }

  function guardar(m) {
    var v = encodeURIComponent(JSON.stringify({ m: !!m, p: false }));
    document.cookie = KEY + '=' + v + '; max-age=' + UN_ANO + '; path=/; SameSite=Lax; Secure';
  }

  var cargado = false;
  function cargar() {
    if (cargado) return;
    cargado = true;
    // GA4
    window.dataLayer = window.dataLayer || [];
    window.gtag = window.gtag || function () { window.dataLayer.push(arguments); };
    window.gtag('consent', 'default', { ad_storage: 'denied', ad_user_data: 'denied', ad_personalization: 'denied', analytics_storage: 'granted' });
    var s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + GA4;
    document.head.appendChild(s);
    window.gtag('js', new Date());
    window.gtag('config', GA4, { cookie_domain: location.hostname, allow_google_signals: false, allow_ad_personalization_signals: false });
    // Clarity
    (function (c, l, a, r, i, t, y) {
      c[a] = c[a] || function () { (c[a].q = c[a].q || []).push(arguments); };
      t = l.createElement(r); t.async = 1; t.src = 'https://www.clarity.ms/tag/' + i;
      y = l.getElementsByTagName(r)[0]; y.parentNode.insertBefore(t, y);
    })(window, document, 'clarity', 'script', CLARITY);
  }

  function quitarAviso() {
    var a = document.getElementById('adapta-cookies');
    if (a) a.parentNode.removeChild(a);
  }

  function aviso() {
    if (document.getElementById('adapta-cookies')) return;
    var d = document.createElement('div');
    d.id = 'adapta-cookies';
    d.setAttribute('role', 'dialog');
    d.setAttribute('aria-label', 'Cookies');
    d.style.cssText = 'position:fixed;left:12px;right:12px;bottom:12px;z-index:2147483000;max-width:560px;margin:0 auto;' +
      'background:#1A1D26;color:#FAF8F3;border:1px solid rgba(201,169,97,.45);border-radius:16px;padding:16px 18px;' +
      'box-shadow:0 20px 50px -20px rgba(0,0,0,.6);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif';
    d.innerHTML =
      '<p style="margin:0 0 12px">Usamos Google Analytics y Microsoft Clarity para saber qué partes del diagnóstico se entienden mejor. ' +
      'Solo se activan si aceptas. Tus respuestas nunca se ven. ' +
      '<a href="privacidad.html" style="color:#C9A961;text-decoration:underline">Más información</a></p>' +
      '<div style="display:flex;gap:10px;flex-wrap:wrap">' +
      '<button type="button" data-c="1" style="flex:1;min-width:130px;cursor:pointer;border:0;border-radius:999px;padding:10px 16px;font-weight:600;background:#C9A961;color:#1A1D26">Aceptar</button>' +
      '<button type="button" data-c="0" style="flex:1;min-width:130px;cursor:pointer;border-radius:999px;padding:10px 16px;font-weight:600;background:transparent;color:#FAF8F3;border:1px solid rgba(250,248,243,.5)">Rechazar</button>' +
      '</div>';
    d.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('button[data-c]') : null;
      if (!b) return;
      var si = b.getAttribute('data-c') === '1';
      guardar(si);
      quitarAviso();
      if (si) cargar();
      else if (cargado) location.reload(); // si retira el consentimiento, se recarga sin medición
    });
    document.body.appendChild(d);
  }

  window.adaptaCookies = aviso;
  document.addEventListener('click', function (e) {
    var a = e.target.closest ? e.target.closest('[data-adapta-cookies]') : null;
    if (a) { e.preventDefault(); aviso(); }
  });

  function iniciar() {
    var c = leer();
    if (c && c.m) cargar();
    else if (!c) aviso();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();
})();
