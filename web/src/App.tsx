import {lazy, Suspense, useEffect, useRef} from 'react';
import {useT} from './i18n';
import {direccion} from './i18n/idioma';
import {META} from './i18n/meta';
import {Enlace, RUTAS, useIdioma, useRuta, type Ruta} from './lib/ruta';
import {Portada} from './vistas/Portada';

const Aporte = lazy(() => import('./vistas/Aporte').then((m) => ({default: m.Aporte})));
const Laboratorio = lazy(() => import('./vistas/Laboratorio').then((m) => ({default: m.Laboratorio})));
const EnVivo = lazy(() => import('./vistas/EnVivo').then((m) => ({default: m.EnVivo})));
const Examen = lazy(() => import('./vistas/Examen').then((m) => ({default: m.Examen})));
const QuePasaria = lazy(() => import('./vistas/QuePasaria').then((m) => ({default: m.QuePasaria})));
const Como = lazy(() => import('./vistas/Como').then((m) => ({default: m.Como})));

const VISTAS: Record<Ruta, () => React.ReactNode> = {
  '/': () => <Portada />,
  '/cuanto-aporta': () => <Aporte />,
  '/laboratorio': () => <Laboratorio />,
  '/en-vivo': () => <EnVivo />,
  '/examen-final': () => <Examen />,
  '/que-pasaria-si': () => <QuePasaria />,
  '/como-se-evalua': () => <Como />,
};

function Logo() {
  return (
    <svg className="logo" viewBox="0 0 32 32" aria-hidden="true">
      <path d="M4 19c3.5 0 3.5-4 7-4s3.5 4 7 4 3.5-4 7-4" fill="none" stroke="var(--ambar)" strokeWidth="2.6" strokeLinecap="round" />
      <path d="M4 25c3.5 0 3.5-4 7-4s3.5 4 7 4 3.5-4 7-4" fill="none" stroke="var(--teal)" strokeWidth="2.6" strokeLinecap="round" />
      <path d="M7 11V7l4.5 2.2V7l4.5 2.2V7l4.5 2.2V11" fill="none" stroke="var(--tinta)" strokeWidth="2" strokeLinejoin="round" />
    </svg>
  );
}

/** Enlace a la misma página en el otro idioma, en la esquina superior derecha. */
function CambioIdioma() {
  const ruta = useRuta(), otro = useIdioma() === 'es' ? 'en' : 'es';
  const {cambio} = useT();
  return <Enlace href={ruta} idioma={otro} className="idioma" hrefLang={otro} lang={otro} aria-label={`${cambio.corto}: ${cambio.etiqueta}`}>{cambio.corto}</Enlace>;
}

const meta = (sel: string, v: string) => document.head.querySelector(sel)?.setAttribute('content', v);
/** hreflang de la página abierta: depende de la ruta, así que no puede ir en el HTML estático. */
function alternativas(ruta: string | null) {
  document.head.querySelectorAll('link[rel="alternate"][hreflang]').forEach((l) => l.remove());
  if (ruta) for (const [lang, idioma] of [['es', 'es'], ['en', 'en'], ['x-default', 'es']] as const) {
    const l = document.createElement('link');
    l.rel = 'alternate'; l.hreflang = lang; l.href = location.origin + direccion(ruta, idioma);
    document.head.append(l);
  }
}

export function App() {
  const ruta = useRuta(), idioma = useIdioma(), t = useT();
  const actual = RUTAS.find((r) => r === ruta);
  const vista = actual && VISTAS[actual];
  useEffect(() => {
    const m = META[idioma];
    document.documentElement.lang = idioma;
    document.title = actual && actual !== '/' ? `${t.rutas[actual].nombre} · Marea` : m.titulo;
    meta('meta[name="description"]', m.descripcion);
    meta('meta[property="og:title"]', m.titulo);
    meta('meta[property="og:description"]', m.ogDescripcion);
    meta('meta[property="og:locale"]', m.ogLocale);
    alternativas(actual ?? null);
  }, [actual, idioma, t]);
  // En móvil la barra de secciones se desplaza en horizontal: centra la pestaña activa para que no quede cortada.
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    const n = nav.current, a = n?.querySelector<HTMLElement>('a[aria-current="page"]');
    if (!n || !a || n.scrollWidth <= n.clientWidth) return;
    const quieto = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const ra = a.getBoundingClientRect(), rn = n.getBoundingClientRect();
    n.scrollTo({left: n.scrollLeft + ra.left - rn.left - (rn.width - ra.width) / 2, behavior: quieto ? 'auto' : 'smooth'});
  }, [ruta, idioma]);
  return (
    <div className="marco">
      <a className="saltar" href="#contenido">{t.app.saltar}</a>
      <aside className="lateral">
        <Enlace href="/" className="marca" aria-label={t.app.inicio}><Logo /><span>Marea</span></Enlace>
        <nav ref={nav} aria-label={t.app.secciones}>
          <ul>
            {RUTAS.map((r) => (
              <li key={r}><Enlace href={r} aria-current={r === ruta ? 'page' : undefined}><span className="nav-l">{t.rutas[r].nombre}</span><span className="nav-c">{t.rutas[r].corto}</span></Enlace></li>
            ))}
          </ul>
        </nav>
        <p className="lateral-pie">{t.app.pieLateral()}</p>
      </aside>
      <CambioIdioma />
      <main id="contenido" tabIndex={-1}>
        <Suspense fallback={<div className="cargando alto" aria-busy="true" />}>
          {vista ? vista() : (
            <article className="vista"><h1>{t.app.noEncontrada}</h1><p><Enlace href="/">{t.app.volver}</Enlace></p></article>
          )}
        </Suspense>
        <footer className="pie">
          <p>{t.app.pie1()}</p>
          <p>{t.app.pie2()}</p>
        </footer>
      </main>
    </div>
  );
}
