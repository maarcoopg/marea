import {Aviso, Cabecera, Cifra, Conclusion, Lectura} from '../comp/ui';
import {useT} from '../i18n';
import {dato} from '../i18n/datos';
import {useDatos, type Escalones, type ExamenRes} from '../lib/datos';
import {eur, hashCorto, num, pct} from '../lib/formato';
import {Enlace} from '../lib/ruta';

/** Examen de 2026 (la «caja fuerte»): resultado único, leído del registro encadenado. */
export function Examen() {
  const {examen: t} = useT();
  const {d: x, error} = useDatos<ExamenRes>('/data/examen.json');
  const dev = useDatos<Escalones>('/data/escalones.json').d?.periodos.total;
  if (error) return <article className="vista"><Aviso>{t.error}</Aviso></article>;
  if (!x) return <div className="cargando alto" aria-busy="true" />;
  const a = x.ahorro_D_vs_Cstar_eur_dia, regla = x.coste_eur_dia['C*'], marea = x.coste_eur_dia.D;
  const [bajo, alto] = x.ic95_ahorro_D_vs_Cstar_eur_dia['14'];
  const aprueba = x.ic_supera_cero_ambos_bloques;
  const max = Math.max(...x.mensual.map((m) => Math.abs(m.ahorro_D_vs_Cstar_eur_dia)));
  const gana = x.dias_evaluados - x.dias_D_peor_que_Cstar;

  return (
    <article className="vista">
      <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
        <p>{t.entradilla()}</p>
      </Cabecera>

      <section className="nota-examen" aria-labelledby="t-nota">
        <span className="nota-sello">{aprueba ? t.aprobado : t.noConcluyente}</span>
        <h2 id="t-nota">{t.ahorro(eur(a))}</h2>
        <p>{t.detalle(eur(marea), eur(regla), pct(a / regla, 0))}</p>
      </section>

      <div className="cifras">
        <Cifra valor={String(x.dias_evaluados)} pie={t.dias} />
        <Cifra valor={String(gana)} pie={t.gana(x.dias_D_peor_que_Cstar)} tono="bat" />
        <Cifra valor={t.rango(num(bajo, 1), num(alto, 1))} pie={t.margen()} />
        <Cifra valor={pct(x.fraccion_D_sobre_E, 0)} pie={t.delMaximo()} />
      </div>

      <section className="bloque" aria-labelledby="t-mes">
        <h2 id="t-mes">{t.mesTitulo}</h2>
        <Lectura>{t.mesLectura}</Lectura>
        <figure className="barras-dia">
          <svg viewBox={`0 0 ${x.mensual.length * 62} 220`} role="img" aria-label={t.mesSvg(x.mensual.map((m) => `${t.meses[+m.mes.slice(5) - 1]} ${eur(m.ahorro_D_vs_Cstar_eur_dia, 1)}`).join(', '))}>
            <line x1={0} x2={x.mensual.length * 62} y1={190} y2={190} className="rej" />
            {x.mensual.map((m, i) => {
              const v = m.ahorro_D_vs_Cstar_eur_dia, h = Math.max(1, (v / max) * 155);
              return (
                <g key={m.mes}>
                  <rect x={i * 62 + 8} y={190 - h} width={46} height={h} rx={3} className="h-pos" />
                  <text x={i * 62 + 31} y={183 - h} textAnchor="middle" className="eje">{num(v, 1)}</text>
                  <text x={i * 62 + 31} y={212} textAnchor="middle" className="eje">{t.meses[+m.mes.slice(5) - 1]}</text>
                </g>
              );
            })}
          </svg>
          <figcaption>{t.mesPie}</figcaption>
        </figure>
        <Conclusion>{t.mesConclusion(num(Math.min(...x.mensual.map((m) => m.ahorro_D_vs_Cstar_eur_dia)), 1), num(max, 1))}</Conclusion>
      </section>

      <section className="bloque" aria-labelledby="t-cuidado">
        <h2 id="t-cuidado">{t.interpretar}</h2>
        <ol className="reglas">
          <li><h3>{t.simulado.t}</h3><p>{t.simulado.d}</p></li>
          <li><h3>{t.masQueAntes.t}</h3><p>{dev ? t.masQueAntes.dev(eur(dev.ahorro_D_eur_dia)) : ''}{t.masQueAntes.d}</p></li>
          <li><h3>{t.malos.t}</h3><p>{t.malos.d(x.dias_D_peor_que_Cstar)}</p></li>
          <li><h3>{t.unaVez.t}</h3><p>{t.unaVez.d}</p></li>
        </ol>
        <p className="nota">{t.enmienda}</p>
        <p className="nota">{t.modelo(x.candidato, x.abierto_utc.replace('T', ' ').replace('Z', ' UTC'))}<span className="mono" title={x.registro_hash}>{hashCorto(x.registro_hash)}</span>. {dato(x.aviso)}</p>
        <p className="mas"><Enlace href="/como-se-evalua">{t.mas1}</Enlace><Enlace href="/cuanto-aporta">{t.mas2}</Enlace></p>
      </section>
    </article>
  );
}
