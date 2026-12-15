import {useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent} from 'react';

// Rutas limpias con History API (sin #). Netlify sirve index.html en cualquier ruta.
const avisa = new Set<() => void>();
addEventListener('popstate', () => avisa.forEach((f) => f()));
const suscribe = (f: () => void) => { avisa.add(f); return () => { avisa.delete(f); }; };

export const RUTAS = [
  {ruta: '/', nombre: 'La nave', corto: 'Nave'},
  {ruta: '/cuanto-aporta', nombre: 'De dónde sale el ahorro', corto: 'Ahorro'},
  {ruta: '/laboratorio', nombre: 'Ideas probadas', corto: 'Ideas'},
  {ruta: '/en-vivo', nombre: 'En vivo', corto: 'En vivo'},
  {ruta: '/examen-final', nombre: 'Examen final', corto: 'Examen'},
  {ruta: '/que-pasaria-si', nombre: 'Qué pasaría si', corto: 'Supuestos'},
  {ruta: '/como-se-evalua', nombre: 'Cómo se evalúa', corto: 'Método'},
] as const;

export function normaliza(p: string) { return p.replace(/\/+$/, '') || '/'; }

export function ir(a: string) {
  if (a === location.pathname) { scrollTo({top: 0, behavior: 'smooth'}); return; }
  history.pushState(null, '', a);
  scrollTo(0, 0);
  avisa.forEach((f) => f());
}
export const useRuta = () => normaliza(useSyncExternalStore(suscribe, () => location.pathname));

/** Enlace que navega sin recargar; respeta abrir en otra pestaña. */
export function Enlace({href, onClick, ...p}: AnchorHTMLAttributes<HTMLAnchorElement> & {href: string}) {
  const pulsa = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault(); ir(href);
  };
  return <a href={href} onClick={pulsa} {...p} />;
}
