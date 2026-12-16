/** Idioma según la URL: español en las rutas de siempre, inglés en las mismas con prefijo /en. La URL manda. */
export type Idioma = 'es' | 'en';

export function normaliza(p: string) { return p.replace(/\/+$/, '') || '/'; }

/** Separa el idioma de la ruta. «/en-vivo» es español: solo cuenta «/en» como primer tramo completo. */
export function parte(pathname: string): {idioma: Idioma; ruta: string} {
  const p = normaliza(pathname);
  return p === '/en' || p.startsWith('/en/') ? {idioma: 'en', ruta: normaliza(p.slice(3))} : {idioma: 'es', ruta: p};
}

/** Dirección de una ruta en un idioma: ('/laboratorio', 'en') → '/en/laboratorio'. */
export const direccion = (ruta: string, idioma: Idioma) => (idioma === 'es' ? ruta : ruta === '/' ? '/en' : `/en${ruta}`);

/** Idioma de la página abierta, para funciones que no son componentes (formatos). */
export const idiomaActual = () => parte(location.pathname).idioma;
