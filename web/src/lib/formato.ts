const nf = (d: number) => new Intl.NumberFormat('es-ES', {minimumFractionDigits: d, maximumFractionDigits: d});
const cache = new Map<number, Intl.NumberFormat>();
export const num = (x: number | null | undefined, d = 2) => {
  if (x == null || !Number.isFinite(x)) return '—';
  if (!cache.has(d)) cache.set(d, nf(d));
  return cache.get(d)!.format(x).replace('-', '−');
};
export const eur = (x: number | null | undefined, d = 2) => `${num(x, d)} €`;
export const pct = (x: number | null | undefined, d = 1) => (x == null ? '—' : `${num(x * 100, d)} %`);
export const fecha = (iso: string) =>
  new Date(iso + (iso.length === 10 ? 'T12:00:00' : '')).toLocaleDateString('es-ES', {day: 'numeric', month: 'long', year: 'numeric'});
export const fechaCorta = (iso: string) =>
  new Date(iso + 'T12:00:00').toLocaleDateString('es-ES', {day: 'numeric', month: 'short'});
export const diaSemana = (iso: string) =>
  new Date(iso + 'T12:00:00').toLocaleDateString('es-ES', {weekday: 'long'});
export const hashCorto = (h?: string | null) => (h ? `${h.slice(0, 10)}…` : '—');

/** Pasa a lenguaje llano los títulos que vienen de los datos con letras internas (D, C*). */
export const llano = (t: string) =>
  t.replace(/\bD (pierde|gana) frente a C\*/g, 'Marea $1 frente a la regla simple')
    .replace(/C\*/g, 'la regla simple');
