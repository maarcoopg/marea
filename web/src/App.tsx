import {lazy, Suspense, useEffect, useRef} from 'react';
import {Enlace, RUTAS, useRuta} from './lib/ruta';
import {Portada} from './vistas/Portada';

const Aporte = lazy(() => import('./vistas/Aporte').then((m) => ({default: m.Aporte})));
const Laboratorio = lazy(() => import('./vistas/Laboratorio').then((m) => ({default: m.Laboratorio})));
const EnVivo = lazy(() => import('./vistas/EnVivo').then((m) => ({default: m.EnVivo})));
const Examen = lazy(() => import('./vistas/Examen').then((m) => ({default: m.Examen})));
const QuePasaria = lazy(() => import('./vistas/QuePasaria').then((m) => ({default: m.QuePasaria})));
const Como = lazy(() => import('./vistas/Como').then((m) => ({default: m.Como})));

const VISTAS: Record<string, () => React.ReactNode> = {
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

export function App() {
  const ruta = useRuta();
  const vista = VISTAS[ruta];
  const actual = RUTAS.find((r) => r.ruta === ruta);
  useEffect(() => {
    document.title = actual && actual.ruta !== '/' ? `${actual.nombre} · Marea` : 'Marea · Batería de una nave industrial con previsión y optimización';
  }, [actual]);
  // En móvil la barra de secciones se desplaza en horizontal: centra la pestaña activa para que no quede cortada.
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    const n = nav.current, a = n?.querySelector<HTMLElement>('a[aria-current="page"]');
    if (!n || !a || n.scrollWidth <= n.clientWidth) return;
    const quieto = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const ra = a.getBoundingClientRect(), rn = n.getBoundingClientRect();
    n.scrollTo({left: n.scrollLeft + ra.left - rn.left - (rn.width - ra.width) / 2, behavior: quieto ? 'auto' : 'smooth'});
  }, [ruta]);
  return (
    <div className="marco">
      <a className="saltar" href="#contenido">Saltar al contenido</a>
      <aside className="lateral">
        <Enlace href="/" className="marca" aria-label="Marea, inicio"><Logo /><span>Marea</span></Enlace>
        <nav ref={nav} aria-label="Secciones">
          <ul>
            {RUTAS.map((r) => (
              <li key={r.ruta}><Enlace href={r.ruta} aria-current={r.ruta === ruta ? 'page' : undefined}><span className="nav-l">{r.nombre}</span><span className="nav-c">{r.corto}</span></Enlace></li>
            ))}
          </ul>
        </nav>
        <p className="lateral-pie">Cliente <b>hipotético y simulado</b>. Precios y meteo reales; consumo sintético. EUR sin impuestos ni término de potencia.</p>
      </aside>
      <main id="contenido" tabIndex={-1}>
        <Suspense fallback={<div className="cargando alto" aria-busy="true" />}>
          {vista ? vista() : (
            <article className="vista"><h1>Página no encontrada</h1><p><Enlace href="/">Volver a la nave</Enlace></p></article>
          )}
        </Suspense>
        <footer className="pie">
          <p>Marea es un proyecto de portfolio de <a href="https://maarcoopg.es">Marco Padilla Gómez</a>. La nave, su consumo, la cámara de frío y la flota son hipotéticos y simulados; los resultados de Desarrollo son exploratorios.</p>
          <p>Precios: OMIE (Operador del Mercado Ibérico de Energía, Polo Español). Meteo: <a href="https://open-meteo.com/">Open-Meteo.com</a> (CC BY 4.0), modelos ECMWF e ICON; producción FV con pvlib. Perfiles de consumo: KIT y GoiEner (Zenodo).</p>
        </footer>
      </main>
    </div>
  );
}
