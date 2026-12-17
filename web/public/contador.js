// Contador de visitas sin cookies: envía cada página vista a GoatCounter (https://www.goatcounter.com).
// El mismo fichero sirve para todas las webs; solo cuenta en los dominios publicados.
// Para no contar las visitas de un navegador: abrir la web con #sin-contar (y #contar para volver).
(() => {
  const ENVIO = 'https://maarcoopg.goatcounter.com/count';
  const WEBS = {
    'maarcoopg.es': 'portfolio',
    'pulso-pvpc.netlify.app': 'pulso',
    'vigia-motores.netlify.app': 'vigia',
    'marea-ems.netlify.app': 'marea',
    'collacion.netlify.app': 'collacion',
  };
  const web = WEBS[location.hostname];
  if (!web || navigator.webdriver || window.top !== window) return;

  try {
    if (location.hash === '#sin-contar') localStorage.setItem('sin-contar', '1');
    if (location.hash === '#contar') localStorage.removeItem('sin-contar');
    if (localStorage.getItem('sin-contar')) {
      if (location.hash === '#sin-contar') alert('Tus visitas a esta web ya no se cuentan en este navegador.');
      return;
    }
  } catch { /* sin almacenamiento local: se cuenta igual */ }

  let ultima = null;
  function contar() {
    const ruta = location.pathname.replace(/(.)\/$/, '$1');
    if (ruta === ultima) return;
    // La procedencia solo interesa en la primera página, y si viene de otra web.
    const externa = ultima === null && document.referrer && new URL(document.referrer).host !== location.host;
    ultima = ruta;
    const datos = new URLSearchParams({
      p: `/${web}${ruta}`,
      t: document.title,
      r: externa ? document.referrer : '',
      s: String(screen.width),
      q: location.search,
      rnd: Math.random().toString(36).slice(2, 7),
    });
    navigator.sendBeacon?.(`${ENVIO}?${datos}`);
  }

  // Al cambiar de página sin recargar se espera un momento a que se actualice el título.
  const despues = () => setTimeout(contar, 400);
  const original = history.pushState;
  history.pushState = function (...args) {
    original.apply(this, args);
    despues();
  };
  addEventListener('popstate', despues);

  // Una pestaña abierta en segundo plano cuenta cuando se mira.
  if (document.visibilityState === 'visible') despues();
  else document.addEventListener('visibilitychange', despues, { once: true });
})();
