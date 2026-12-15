import {Aviso, Cabecera, Cifra, Conclusion, Lectura} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {useDatos, type Escalones, type ExamenRes} from '../lib/datos';
import {eur, hashCorto, num, pct} from '../lib/formato';
import {Enlace} from '../lib/ruta';

const MESES = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic'];

/** Examen de 2026 (la «caja fuerte»): resultado único, leído del registro encadenado. */
export function Examen() {
  const {d: x, error} = useDatos<ExamenRes>('/data/examen.json');
  const dev = useDatos<Escalones>('/data/escalones.json').d?.periodos.total;
  if (error) return <article className="vista"><Aviso>No se pudo leer el resultado del examen.</Aviso></article>;
  if (!x) return <div className="cargando alto" aria-busy="true" />;
  const a = x.ahorro_D_vs_Cstar_eur_dia, regla = x.coste_eur_dia['C*'], marea = x.coste_eur_dia.D;
  const [bajo, alto] = x.ic95_ahorro_D_vs_Cstar_eur_dia['14'];
  const aprueba = x.ic_supera_cero_ambos_bloques;
  const max = Math.max(...x.mensual.map((m) => Math.abs(m.ahorro_D_vs_Cstar_eur_dia)));
  const gana = x.dias_evaluados - x.dias_D_peor_que_Cstar;

  return (
    <article className="vista">
      <Cabecera titulo="Examen final" etiqueta="Año 2026 · una sola oportunidad">
        <p>Marea se diseñó con datos de 2024 y 2025. Los de 2026 se guardaron aparte <Ayuda t="caja" /> para examinarla una sola vez con días que no se usaron para diseñarla. Cada decisión solo usa lo que se sabía la víspera. Este es el resultado.</p>
      </Cabecera>

      <section className="nota-examen" aria-labelledby="t-nota">
        <span className="nota-sello">{aprueba ? 'Aprobado' : 'No concluyente'}</span>
        <h2 id="t-nota">{eur(a)} de ahorro al día</h2>
        <p>Con Marea, la energía de la nave costó {eur(marea)} al día. Con la mejor regla simple <Ayuda t="regla" />, {eur(regla)}. Es un {pct(a / regla, 0)} menos.</p>
      </section>

      <div className="cifras">
        <Cifra valor={String(x.dias_evaluados)} pie="días de examen, del 1 de enero al 9 de diciembre de 2026" />
        <Cifra valor={String(gana)} pie={`días en que Marea salió más barata; en los otros ${x.dias_D_peor_que_Cstar} ganó la regla`} tono="bat" />
        <Cifra valor={`${num(bajo, 1)} a ${num(alto, 1)} €`} pie={<>margen del ahorro diario al 95 % <Ayuda t="bootstrap" />. Para aprobar, todo el margen debía quedar por encima de cero</>} />
        <Cifra valor={pct(x.fraccion_D_sobre_E, 0)} pie={<>del ahorro máximo teórico <Ayuda t="oraculo" />, solo como referencia</>} />
      </div>

      <section className="bloque" aria-labelledby="t-mes">
        <h2 id="t-mes">Mes a mes</h2>
        <Lectura>Cada barra es el ahorro medio por día de ese mes frente a la regla simple. Diciembre solo tiene 9 días.</Lectura>
        <figure className="barras-dia">
          <svg viewBox={`0 0 ${x.mensual.length * 62} 220`} role="img" aria-label={`Ahorro medio por día de cada mes: ${x.mensual.map((m) => `${MESES[+m.mes.slice(5) - 1]} ${num(m.ahorro_D_vs_Cstar_eur_dia, 1)} €`).join(', ')}`}>
            <line x1={0} x2={x.mensual.length * 62} y1={190} y2={190} className="rej" />
            {x.mensual.map((m, i) => {
              const v = m.ahorro_D_vs_Cstar_eur_dia, h = Math.max(1, (v / max) * 155);
              return (
                <g key={m.mes}>
                  <rect x={i * 62 + 8} y={190 - h} width={46} height={h} rx={3} className="h-pos" />
                  <text x={i * 62 + 31} y={183 - h} textAnchor="middle" className="eje">{num(v, 1)}</text>
                  <text x={i * 62 + 31} y={212} textAnchor="middle" className="eje">{MESES[+m.mes.slice(5) - 1]}</text>
                </g>
              );
            })}
          </svg>
          <figcaption>Euros de ahorro por día, media de cada mes.</figcaption>
        </figure>
        <Conclusion>Ahorró en los doce meses, entre {num(Math.min(...x.mensual.map((m) => m.ahorro_D_vs_Cstar_eur_dia)), 1)} y {num(max, 1)} € al día.</Conclusion>
      </section>

      <section className="bloque" aria-labelledby="t-cuidado">
        <h2 id="t-cuidado">Cómo interpretarlo</h2>
        <ol className="reglas">
          <li><h3>Es un cliente simulado</h3><p>La nave y su consumo son inventados. Los precios de la luz y el tiempo son los reales de 2026. No es una promesa de ahorro para una nave de verdad.</p></li>
          <li><h3>Ahorra más que en las pruebas</h3><p>{dev ? `En 2024 y 2025 eran ${eur(dev.ahorro_D_eur_dia)} al día. ` : ''}El examen usa otro año de precios y otro consumo simulado, y la propia regla simple también pagó más. La diferencia no significa que el modelo haya mejorado.</p></li>
          <li><h3>También tuvo días malos</h3><p>En {x.dias_D_peor_que_Cstar} días la regla salió más barata. En los dos peores, unos 35 € más barata.</p></li>
          <li><h3>Ya no se puede repetir</h3><p>El único intento está gastado. La siguiente prueba es el periodo en vivo, desde el 4 de enero de 2027.</p></li>
        </ol>
        <p className="nota">Cambio declarado el 15 de diciembre de 2026, antes de abrir y sin haber visto ningún resultado: el examen termina el 9 de diciembre y no el 13, porque la meteorología observada de los últimos días aún no estaba publicada.</p>
        <p className="nota">Modelo examinado: {x.candidato}. Abierto el {x.abierto_utc.replace('T', ' ').replace('Z', ' UTC')}. Huella en el registro: <span className="mono" title={x.registro_hash}>{hashCorto(x.registro_hash)}</span>. {x.aviso}</p>
        <p className="mas"><Enlace href="/como-se-evalua">Ver el método completo</Enlace><Enlace href="/cuanto-aporta">Ver los resultados de 2024 y 2025</Enlace></p>
      </section>
    </article>
  );
}
