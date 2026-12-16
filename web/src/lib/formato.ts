import {idiomaActual, type Idioma} from '../i18n/idioma';

// El formato depende del idioma de la URL: es-ES (8,45 € · 34 %) o en-GB (€8.45 · 34%).
const LOC: Record<Idioma, string> = {es: 'es-ES', en: 'en-GB'};
const loc = () => LOC[idiomaActual()];
const enIngles = () => idiomaActual() === 'en';

const nf = (l: string, d: number) => new Intl.NumberFormat(l, {minimumFractionDigits: d, maximumFractionDigits: d});
const cache = new Map<string, Intl.NumberFormat>();
export const num = (x: number | null | undefined, d = 2) => {
  if (x == null || !Number.isFinite(x)) return '—';
  const l = loc(), k = l + d;
  if (!cache.has(k)) cache.set(k, nf(l, d));
  return cache.get(k)!.format(x).replace('-', '−');
};
/** Pone el símbolo del euro a un número ya formateado: «8,45 €» o «€8.45» (el signo, delante del símbolo). */
const euro = (n: string) => (enIngles() ? (n === '—' ? n : n.replace(/^([−+]?)/, '$1€')) : `${n} €`);
export const eur = (x: number | null | undefined, d = 2) => euro(num(x, d));
/** Con «+» delante si no es negativo. */
export const eurSigno = (x: number, d = 2) => euro(`${x >= 0 ? '+' : ''}${num(x, d)}`);
/** Importe por unidad: «0,143 €/kWh» o «€0.143/kWh». */
export const eurPor = (x: number | null | undefined, unidad: string, d = 2) => `${eur(x, d)}/${unidad}`;
/** Porcentaje a partir de un número ya en tanto por ciento. */
export const porciento = (n: number | string) => (enIngles() ? `${n}%` : `${n} %`);
export const pct = (x: number | null | undefined, d = 1) => (x == null ? '—' : porciento(num(x * 100, d)));
export const fecha = (iso: string) =>
  new Date(iso + (iso.length === 10 ? 'T12:00:00' : '')).toLocaleDateString(loc(), {day: 'numeric', month: 'long', year: 'numeric'});
export const fechaCorta = (iso: string) =>
  new Date(iso + 'T12:00:00').toLocaleDateString(loc(), {day: 'numeric', month: 'short'});
export const fechaCortaAnio = (iso: string) =>
  new Date(iso + 'T12:00:00').toLocaleDateString(loc(), {day: 'numeric', month: 'short', year: '2-digit'});
export const fechaNum = (iso: string) => new Date(iso).toLocaleDateString(loc());
export const diaSemana = (iso: string) =>
  new Date(iso + 'T12:00:00').toLocaleDateString(loc(), {weekday: 'long'});
export const hashCorto = (h?: string | null) => (h ? `${h.slice(0, 10)}…` : '—');

/** Pasa a lenguaje llano los títulos que vienen de los datos con letras internas (D, C*). */
export const llano = (t: string) =>
  t.replace(/\bD (pierde|gana) frente a C\*/g, 'Marea $1 frente a la regla simple')
    .replace(/C\*/g, 'la regla simple');
