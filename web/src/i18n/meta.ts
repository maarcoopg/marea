import type {Idioma} from './idioma';

type Meta = {titulo: string; descripcion: string; ogLocale: string; ogDescripcion: string; noscript: string};

/** Metadatos del HTML. Los usan la aplicación (al cambiar de ruta) y vite.config.ts (para generar en.html). */
export const META: Record<Idioma, Meta> = {
  es: {
    titulo: 'Marea · Batería de una nave industrial con previsión y optimización',
    descripcion: 'Una nave industrial hipotética con placas, batería, cámara de frío y furgonetas eléctricas: cuánto ahorra planificar la batería con previsiones, medido con un protocolo de evaluación sellado.',
    ogLocale: 'es_ES',
    ogDescripcion: 'Cliente hipotético y simulado. Escalones de ahorro, laboratorio de experimentos con N visible y planes sellados en vivo.',
    noscript: 'Marea necesita JavaScript para reproducir los días simulados.',
  },
  en: {
    titulo: 'Marea · Behind-the-meter battery for an industrial unit, with forecasting and optimisation',
    descripcion: 'A hypothetical industrial unit with solar panels, a battery, a cold room and electric vans: how much planning the battery with forecasts saves, measured under a sealed evaluation protocol.',
    ogLocale: 'en_GB',
    ogDescripcion: 'Hypothetical, simulated customer. Savings step by step, an experiment log with N on show and plans sealed live.',
    noscript: 'Marea needs JavaScript to play back the simulated days.',
  },
};

/** Pasa el index.html español al inglés. Falla si algún texto ya no coincide, para que no quede a medias. */
export function htmlEnIngles(html: string) {
  const cambios: [string, string][] = [
    ['<html lang="es">', '<html lang="en">'],
    ...(Object.keys(META.es) as (keyof Meta)[]).map((k): [string, string] => [META.es[k], META.en[k]]),
  ];
  for (const [de, a] of cambios) {
    if (!html.includes(de)) throw new Error(`index.html no contiene «${de}»: actualiza src/i18n/meta.ts`);
    html = html.replaceAll(de, a);
  }
  return html;
}
