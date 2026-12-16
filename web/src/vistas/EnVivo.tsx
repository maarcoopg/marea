import {Aviso, Cabecera, Cifra, EnObras, Lectura} from '../comp/ui';
import {useT} from '../i18n';
import {dato} from '../i18n/datos';
import {REPO, useVivo} from '../lib/datos';
import {eur, fecha, fechaCorta, hashCorto, num, porciento} from '../lib/formato';

export function EnVivo() {
  const {vivo: t} = useT();
  const v = useVivo();
  if (v.error) return <article className="vista"><Aviso>{t.error}</Aviso></article>;
  if (!v.d) return <div className="cargando alto" aria-busy="true" />;
  const {vivo, sellos, resultados, ensayo} = v.d;
  if (ensayo) {
    return (
      <article className="vista">
        <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
          <p>{t.antes()}</p>
        </Cabecera>
        <EnObras cuando={t.empieza}>
          {t.obras}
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
      <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
        <p>{t.entradilla(fecha(vivo.inicio_vivo))}</p>
      </Cabecera>

      <Lectura>{t.lectura()}</Lectura>
      <div className="cifras">
        <Cifra valor={String(dias.length)} pie={t.puntuados} />
        <Cifra valor={opt?.ahorro_eur_dia != null ? eur(opt.ahorro_eur_dia) : '—'} pie={t.ahorroMedio(opt?.version, ref)} tono="bat" />
        <Cifra valor={planes.length ? porciento(num((aTiempo / planes.length) * 100, 0)) : '—'} pie={t.aTiempoPie(aTiempo, planes.length)} />
        <Cifra valor={String(vivo.respaldos_total)} pie={t.respaldosPie} />
      </div>

      {ahorros.length > 0 && (
        <figure className="barras-dia">
          <svg viewBox={`0 0 ${ahorros.length * 40} 150`} role="img" aria-label={t.svg}>
            <line x1={0} x2={ahorros.length * 40} y1={75} y2={75} className="rej" />
            {ahorros.map(({d, a}, i) => {
              const h = (Math.abs(a) / aMax) * 62;
              return (
                <g key={d}>
                  <rect x={i * 40 + 8} y={a >= 0 ? 75 - h : 75} width={24} height={Math.max(1, h)} rx={2} className={a >= 0 ? 'h-pos' : 'h-neg'}><title>{`${d}: ${eur(a)}`}</title></rect>
                  <text x={i * 40 + 20} y={146} textAnchor="middle" className="eje">{fechaCorta(d).replace('.', '')}</text>
                </g>
              );
            })}
          </svg>
          <figcaption>{t.pie(opt?.version, ref)}</figcaption>
        </figure>
      )}

      <section className="bloque" aria-labelledby="t-clas">
        <h2 id="t-clas">{t.clasificacion}</h2>
        <div className="tabla-scroll">
          <table className="tabla">
            <thead><tr><th scope="col">{t.version}</th><th scope="col">{t.desde}</th><th scope="col" className="n">{t.dias}</th><th scope="col" className="n">{t.respaldos}</th><th scope="col" className="n">{t.coste}</th><th scope="col" className="n">{t.ahorroRegla}</th></tr></thead>
            <tbody>
              {vivo.clasificacion.map((c) => (
                <tr key={c.version}><td>{c.version}</td><td>{fechaCorta(c.desde)}</td><td className="n">{c.dias}</td><td className="n">{c.dias_respaldo}</td><td className="n">{eur(c.coste_eur)}</td><td className="n">{c.ahorro_eur != null ? `${eur(c.ahorro_eur)} (${c.comparador})` : '—'}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="nota">{t.versiones(versiones.join(', '))}</p>
      </section>

      <section className="bloque" aria-labelledby="t-sellos">
        <h2 id="t-sellos">{t.sellos}</h2>
        <div className="tabla-scroll">
          <table className="tabla">
            <thead><tr><th scope="col">#</th><th scope="col">{t.dia}</th><th scope="col">{t.version}</th><th scope="col">{t.sellado}</th><th scope="col">{t.aTiempo}</th><th scope="col">{t.huella}</th></tr></thead>
            <tbody>
              {[...planes].reverse().map((s) => (
                <tr key={s.n}>
                  <td className="mono">{s.n}</td><td>{s.dia}</td><td>{s.version}</td>
                  <td className="mono">{s.ts_utc.replace('T', ' ').replace('Z', '')}</td>
                  <td>{s.a_tiempo ? t.si : t.no}</td>
                  <td className="mono">{s.commit_version ? <a href={`${REPO}/commit/${s.commit_version}`} title={s.plan_sha256}>{hashCorto(s.plan_sha256)}</a> : <span title={s.plan_sha256}>{hashCorto(s.plan_sha256)}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <p className="nota">{dato(vivo.aviso)} {t.generado(vivo.generado_utc.replace('T', ' ').replace('Z', ' UTC'))}</p>
    </article>
  );
}
