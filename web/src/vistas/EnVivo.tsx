import {Aviso, Cabecera, Cifra, EnObras, Lectura} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {REPO, useVivo} from '../lib/datos';
import {eur, fecha, fechaCorta, hashCorto, num} from '../lib/formato';

export function EnVivo() {
  const v = useVivo();
  if (v.error) return <article className="vista"><Aviso>No se pudieron leer los datos del vivo.</Aviso></article>;
  if (!v.d) return <div className="cargando alto" aria-busy="true" />;
  const {vivo, sellos, resultados, ensayo} = v.d;
  if (ensayo) {
    return (
      <article className="vista">
        <Cabecera titulo="En vivo" etiqueta="Planes sellados antes de conocer el resultado">
          <p>Cada día a las 14:00 (hora de Madrid), Marea calculará el plan del día siguiente y lo sellará <Ayuda t="sello" />. Después se comparará con lo que de verdad costó la luz. Contarán todos los días, también los que salgan mal.</p>
        </Cabecera>
        <EnObras cuando="Empieza el 4 de enero de 2027.">
          Todavía no hay resultados en vivo. Cuando empiece, aquí se verá día a día cuánto ahorra o pierde Marea frente a la mejor regla simple.
        </EnObras>
      </article>
    );
  }
  const planes = sellos.filter((s) => s.tipo === 'sello');
  const aTiempo = planes.filter((s) => s.a_tiempo).length;
  const opt = vivo.clasificacion.find((c) => c.comparador);
  const versiones = [...new Set(resultados.map((r) => r.version))];
  const dias = [...new Set(resultados.map((r) => r.dia))].sort();
  const coste = (ver: string, d: string) => resultados.find((r) => r.version === ver && r.dia === d)?.coste;
  const ref = opt?.comparador ?? 'C2';
  const ahorros = opt ? dias.map((d) => ({d, a: (coste(ref, d) ?? 0) - (coste(opt.version, d) ?? 0)})) : [];
  const aMax = Math.max(1, ...ahorros.map((x) => Math.abs(x.a)));

  return (
    <article className="vista">
      <Cabecera titulo="En vivo" etiqueta="Planes sellados antes de conocer el resultado">
        <p>Desde el {fecha(vivo.inicio_vivo)}, cada día a las 14:00 (hora de Madrid) se calcula el plan del día siguiente con una versión congelada del modelo y se sella antes del corte con la hora certificada por una entidad independiente. Todos los días cuentan: si el proceso falla o llega tarde, se aplica la regla C de respaldo y se publica.</p>
      </Cabecera>

      <Lectura>
        Las cifras resumen los días ya puntuados. La gráfica muestra, día a día, cuánto ahorró Marea frente a la mejor regla simple <Ayuda t="regla" />:
        hacia arriba (verde) gana, hacia abajo (coral) pierde. Las tablas son el registro completo de versiones y sellos <Ayuda t="sello" />.
      </Lectura>
      <div className="cifras">
        <Cifra valor={String(dias.length)} pie={"días puntuados"} />
        <Cifra valor={opt?.ahorro_eur_dia != null ? eur(opt.ahorro_eur_dia) : '—'} pie={`ahorro medio por día de Marea (${opt?.version ?? 'versión'}) frente a la regla ${ref}`} tono="bat" />
        <Cifra valor={planes.length ? `${num((aTiempo / planes.length) * 100, 0)} %` : '—'} pie={`planes sellados a tiempo (${aTiempo} de ${planes.length})`} />
        <Cifra valor={String(vivo.respaldos_total)} pie="días en que falló el plan y se aplicó la regla de respaldo (C)" />
      </div>

      {ahorros.length > 0 && (
        <figure className="barras-dia">
          <svg viewBox={`0 0 ${ahorros.length * 40} 150`} role="img" aria-label="Ahorro diario frente a la mejor regla">
            <line x1={0} x2={ahorros.length * 40} y1={75} y2={75} className="rej" />
            {ahorros.map(({d, a}, i) => {
              const h = (Math.abs(a) / aMax) * 62;
              return (
                <g key={d}>
                  <rect x={i * 40 + 8} y={a >= 0 ? 75 - h : 75} width={24} height={Math.max(1, h)} rx={2} className={a >= 0 ? 'h-pos' : 'h-neg'}><title>{`${d}: ${num(a, 2)} €`}</title></rect>
                  <text x={i * 40 + 20} y={146} textAnchor="middle" className="eje">{fechaCorta(d).replace('.', '')}</text>
                </g>
              );
            })}
          </svg>
          <figcaption>Ahorro de Marea ({opt?.version}) frente a la regla {ref} cada día, en euros; la línea central es 0 €. Indicativo con pocas semanas: no se extrapola a un año.</figcaption>
        </figure>
      )}

      <section className="bloque" aria-labelledby="t-clas">
        <h2 id="t-clas">Clasificación por versión</h2>
        <div className="tabla-scroll">
          <table className="tabla">
            <thead><tr><th scope="col">Versión</th><th scope="col">Desde</th><th scope="col" className="n">Días</th><th scope="col" className="n">Respaldos</th><th scope="col" className="n">Coste</th><th scope="col" className="n">Ahorro frente a la regla</th></tr></thead>
            <tbody>
              {vivo.clasificacion.map((c) => (
                <tr key={c.version}><td>{c.version}</td><td>{fechaCorta(c.desde)}</td><td className="n">{c.dias}</td><td className="n">{c.dias_respaldo}</td><td className="n">{eur(c.coste_eur)}</td><td className="n">{c.ahorro_eur != null ? `${eur(c.ahorro_eur)} (${c.comparador})` : '—'}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="nota">Versiones en vivo: {versiones.join(', ')}. Cada versión se puntúa solo desde el día de su congelación.</p>
      </section>

      <section className="bloque" aria-labelledby="t-sellos">
        <h2 id="t-sellos">Sellos</h2>
        <div className="tabla-scroll">
          <table className="tabla">
            <thead><tr><th scope="col">#</th><th scope="col">Día</th><th scope="col">Versión</th><th scope="col">Sellado (UTC)</th><th scope="col">A tiempo</th><th scope="col">Huella del plan</th></tr></thead>
            <tbody>
              {[...planes].reverse().map((s) => (
                <tr key={s.n}>
                  <td className="mono">{s.n}</td><td>{s.dia}</td><td>{s.version}</td>
                  <td className="mono">{s.ts_utc.replace('T', ' ').replace('Z', '')}</td>
                  <td>{s.a_tiempo ? 'Sí' : 'No'}</td>
                  <td className="mono">{s.commit_version ? <a href={`${REPO}/commit/${s.commit_version}`} title={s.plan_sha256}>{hashCorto(s.plan_sha256)}</a> : <span title={s.plan_sha256}>{hashCorto(s.plan_sha256)}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <p className="nota">{vivo.aviso} Generado {vivo.generado_utc.replace('T', ' ').replace('Z', ' UTC')}.</p>
    </article>
  );
}
