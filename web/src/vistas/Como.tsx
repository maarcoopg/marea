import {Cabecera, Lectura} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {useDatos, type Laboratorio} from '../lib/datos';
import {Enlace} from '../lib/ruta';

const ZONAS = [
  {id: 'pre', nombre: 'Pre-entrenamiento', desde: '2021-01-01', hasta: '2024-03-06', texto: 'Solo para entrenar previsores.'},
  {id: 'dev', nombre: 'Desarrollo', desde: '2024-03-07', hasta: '2025-12-31', texto: 'Se prueban ideas sin límite y se elige la versión vigente. Exploratorio. Se exige mejorar en 2024 y en 2025 por separado.'},
  {id: 'caja', nombre: 'Caja fuerte', desde: '2026-01-01', hasta: '2026-12-13', texto: 'Una sola apertura, que puntúa hasta el 9 de diciembre, con candidato y comparador congelados. Se publica salga como salga.'},
  {id: 'puente', nombre: 'Puente', desde: '2026-12-14', hasta: '2027-01-03', texto: 'Solo para entrenar el vivo; nunca se puntúa.'},
  {id: 'vivo', nombre: 'Vivo', desde: '2027-01-04', hasta: '2027-06-30', texto: 'Planes sellados cada día antes del corte.'},
];
const t = (s: string) => new Date(s + 'T00:00:00Z').getTime();

export function Como() {
  const lab = useDatos<Laboratorio>('/data/laboratorio.json').d;
  const t0 = t(ZONAS[0].desde), t1 = t(ZONAS[ZONAS.length - 1].hasta);
  const x = (s: string) => ((t(s) - t0) / (t1 - t0)) * 100;
  return (
    <article className="vista">
      <Cabecera titulo="Cómo se evalúa" etiqueta="Protocolo en sencillo">
        <p>Es fácil que un modelo parezca bueno si se le deja mirar los datos con los que se le juzga. El protocolo de Marea separa el tiempo en zonas, cuenta cada intento y sella cada plan antes de conocer el resultado.</p>
      </Cabecera>

      <Lectura>
        La barra es el calendario de datos de 2021 a 2027, dividido en zonas. Cada zona tiene un uso permitido: con unas se entrena,
        con otras se elige el modelo y otras se guardan intactas para medirlo de verdad.
      </Lectura>
      <figure className="zonas">
        <div className="zonas-barra" role="img" aria-label="Zonas de datos de 2021 a 2027">
          {ZONAS.map((z) => (
            <div key={z.id} className={`zona z-${z.id}`} style={{left: `${x(z.desde)}%`, width: `${x(z.hasta) - x(z.desde)}%`}}>
              <span>{z.nombre}</span>
            </div>
          ))}
        </div>
        <div className="zonas-anios" aria-hidden="true">
          {[2021, 2022, 2023, 2024, 2025, 2026, 2027].map((a) => <span key={a} style={{left: `${x(`${a}-01-01`)}%`}}>{a}</span>)}
        </div>
        <dl className="zonas-ley">
          {ZONAS.map((z) => (
            <div key={z.id}><dt><i className={`z-${z.id}`} />{z.nombre}</dt><dd>{new Date(z.desde).toLocaleDateString('es-ES')} – {z.id === 'vivo' ? 'en adelante' : new Date(z.hasta).toLocaleDateString('es-ES')}. {z.texto}{z.id === 'caja' && lab ? ` Aperturas: ${lab.aperturas_caja}/1.` : ''}</dd></div>
          ))}
        </dl>
      </figure>

      <ol className="reglas">
        <li><h3>Decidir con lo que se sabía a las 14:00</h3><p>El plan de cada día se calcula a las 14:00 del anterior, con los precios ya publicados y la meteo prevista disponible a esa hora. Ningún dato posterior entra en la decisión; el simulador ejecuta luego el día con los datos reales.</p></li>
        <li><h3>Comparar contra la mejor regla, no contra la peor</h3><p>Marea (versión D) se mide frente a la mejor de dos reglas simples: la de tramos horarios de un instalador (C) y una que usa los precios del día siguiente (C2); la mejor de las dos se llama C* <Ayuda t="regla" />. El techo teórico con previsión perfecta (E, «oráculo») es solo una referencia de cuánto queda por ganar, nunca un resultado.</p></li>
        <li><h3>Contar todos los intentos</h3><p>Cada experimento se registra con su hipótesis antes de ejecutarse y suma en N aunque salga mal. El registro está encadenado por hash: no se puede borrar un intento sin que se note.</p></li>
        <li><h3>Promover con margen</h3><p>Una idea nueva solo sustituye a la versión vigente si mejora en 2024 y en 2025, supera un margen mínimo fijado de antemano y resiste la prueba de margen por bloques de 7 y 14 días <Ayuda t="bootstrap" />.</p></li>
        <li><h3>Abrir la caja una sola vez</h3><p>2026 se guardó aparte. Se abrió una vez, el 15 de diciembre de 2026, con un evaluador aislado que reproduce el año día a día, y con el compromiso de publicar el resultado fuera cual fuera. Un fallo técnico que no llega a dar resultado no gasta la apertura, pero queda registrado.</p></li>
        <li><h3>Sellar antes del resultado</h3><p>En vivo, la huella (hash) de cada plan se sella antes del corte <Ayuda t="sello" />; la hora la certifica una entidad independiente, no el proyecto. Todos los días cuentan, también los que fallan (con la regla C de respaldo).</p></li>
        <li><h3>Un cliente simulado, dicho siempre</h3><p>La nave es hipotética: consumo sintético a partir de perfiles públicos, cámara de frío y flota modeladas, batería con fichas técnicas reales. Los precios y la meteo sí son reales. Por eso las cifras se dan en € por día y con su contexto, nunca como promesa de ahorro.</p></li>
      </ol>
      <p className="mas"><Enlace href="/laboratorio">Ver el registro de experimentos</Enlace><Enlace href="/examen-final">Ver el examen final</Enlace></p>
    </article>
  );
}
