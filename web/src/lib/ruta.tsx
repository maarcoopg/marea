import {useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent} from 'react';
import {direccion, parte, type Idioma} from '../i18n/idioma';

// Rutas limpias con History API (sin #). Netlify sirve index.html en cualquier ruta (en.html bajo /en).
const avisa = new Set<() => void>();
addEventListener('popstate', () => avisa.forEach((f) => f()));
const suscribe = (f: () => void) => { avisa.add(f); return () => { avisa.delete(f); }; };

/** Rutas sin prefijo de idioma; sus nombres están en los diccionarios (src/i18n). */
export const RUTAS = ['/', '/cuanto-aporta', '/laboratorio', '/en-vivo', '/examen-final', '/que-pasaria-si', '/como-se-evalua'] as const;
export type Ruta = (typeof RUTAS)[number];

export function ir(a: string, mantienePosicion = false) {
  if (a === location.pathname) { scrollTo({top: 0, behavior: 'smooth'}); return; }
  history.pushState(null, '', a);
  if (!mantienePosicion) scrollTo(0, 0);
  avisa.forEach((f) => f());
}
const usePathname = () => useSyncExternalStore(suscribe, () => location.pathname);
/** Ruta sin el prefijo de idioma. */
export const useRuta = () => parte(usePathname()).ruta;
export const useIdioma = (): Idioma => parte(usePathname()).idioma;

/**
 * Enlace que navega sin recargar; respeta abrir en otra pestaña. `href` va sin prefijo: se queda en el
 * idioma abierto salvo que se pida otro con `idioma` (misma página traducida, sin mover el scroll).
 */
export function Enlace({href, idioma, onClick, ...p}: AnchorHTMLAttributes<HTMLAnchorElement> & {href: string; idioma?: Idioma}) {
  const actual = useIdioma();
  const destino = direccion(href, idioma ?? actual);
  const pulsa = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault(); ir(destino, idioma != null && idioma !== actual);
  };
  return <a href={destino} onClick={pulsa} {...p} />;
}
