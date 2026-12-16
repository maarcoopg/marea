import {Cabecera, Lectura} from '../comp/ui';
import {useDatos, type Laboratorio} from '../lib/datos';
import {fechaNum} from '../lib/formato';
import {Enlace} from '../lib/ruta';
import {useT} from '../i18n';

const ZONAS = [
  {id: 'pre', desde: '2021-01-01', hasta: '2024-03-06'},
  {id: 'dev', desde: '2024-03-07', hasta: '2025-12-31'},
  {id: 'caja', desde: '2026-01-01', hasta: '2026-12-13'},
  {id: 'puente', desde: '2026-12-14', hasta: '2027-01-03'},
  {id: 'vivo', desde: '2027-01-04', hasta: '2027-06-30'},
] as const;
const ms = (s: string) => new Date(s + 'T00:00:00Z').getTime();

export function Como() {
  const {como: t} = useT();
  const lab = useDatos<Laboratorio>('/data/laboratorio.json').d;
  const t0 = ms(ZONAS[0].desde), t1 = ms(ZONAS[ZONAS.length - 1].hasta);
  const x = (s: string) => ((ms(s) - t0) / (t1 - t0)) * 100;
  return (
    <article className="vista">
      <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
        <p>{t.entradilla}</p>
      </Cabecera>

      <Lectura>{t.lectura}</Lectura>
      <figure className="zonas">
        <div className="zonas-barra" role="img" aria-label={t.barra}>
          {ZONAS.map((z) => (
            <div key={z.id} className={`zona z-${z.id}`} style={{left: `${x(z.desde)}%`, width: `${x(z.hasta) - x(z.desde)}%`}}>
              <span>{t.zonas[z.id].nombre}</span>
            </div>
          ))}
        </div>
        <div className="zonas-anios" aria-hidden="true">
          {[2021, 2022, 2023, 2024, 2025, 2026, 2027].map((a) => <span key={a} style={{left: `${x(`${a}-01-01`)}%`}}>{a}</span>)}
        </div>
        <dl className="zonas-ley">
          {ZONAS.map((z) => (
            <div key={z.id}><dt><i className={`z-${z.id}`} />{t.zonas[z.id].nombre}</dt><dd>{fechaNum(z.desde)} – {z.id === 'vivo' ? t.enAdelante : fechaNum(z.hasta)}. {t.zonas[z.id].texto}{z.id === 'caja' && lab ? t.aperturas(lab.aperturas_caja) : ''}</dd></div>
          ))}
        </dl>
      </figure>

      <ol className="reglas">
        {t.reglas.map((r) => <li key={r.t}><h3>{r.t}</h3><p>{r.d()}</p></li>)}
      </ol>
      <p className="mas"><Enlace href="/laboratorio">{t.mas1}</Enlace><Enlace href="/examen-final">{t.mas2}</Enlace></p>
    </article>
  );
}
