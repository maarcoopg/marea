import {Aviso, Cabecera, Cifra} from '../comp/ui';
import {REPO, useDatos, type Experimento, type Laboratorio as Lab} from '../lib/datos';
import {eur, fecha, hashCorto, num, pct} from '../lib/formato';

const NOMBRES: Record<string, string> = {
  fv: 'FV perfecta', precio: 'Precio perfecto', consumo: 'Consumo perfecto', series: 'Todas las series perfectas',
};
const HITOS: Record<string, string> = {
  zonas_bloqueadas: 'Zonas de datos bloqueadas (zonas-v1)',
  banco_bloqueado: 'Banco de pruebas congelado (banco-v1)',
};

function titulo(e: Experimento) {
  const h = e.hipotesis ?? '';
  const k = h.indexOf(':');
  return {codigo: k > 0 ? h.slice(0, k) : e.id, resto: k > 0 ? h.slice(k + 1).trim() : h};
}

function Veredicto({e, campeon}: {e: Experimento; campeon: string | null}) {
  const p = e.promocion;
  if (e.id === campeon) return <span className="sello s-campeon">Campeón vigente</span>;
  if (!p) return <span className="sello">Sin decisión</span>;
  if (p.aceptada) return <span className="sello s-ok">Promovido{p.campeon_anterior ? '' : ' (inicial)'}; después superado</span>;
  return <span className="sello s-no">No promovido</span>;
}

export function Laboratorio() {
  const {d: lab} = useDatos<Lab>('/data/laboratorio.json');
  if (!lab) return <div className="cargando alto" aria-busy="true" />;
  const exps = lab.experimentos;
  const analisis = lab.eventos.filter((e) => e.tipo === 'analisis');
  const hitos = lab.eventos.filter((e) => e.tipo in HITOS);
  const reglas = lab.eventos.filter((e) => e.tipo !== 'analisis' && !(e.tipo in HITOS));
  const camp = exps.find((e) => e.id === lab.campeon);
  const codigoBase = (analisis[0]?.analisis ?? '').split('-').pop() ?? '';
  const baseDiag = exps.find((e) => titulo(e).codigo === codigoBase) ?? camp;

  return (
    <article className="vista">
      <Cabecera titulo="Laboratorio" etiqueta="Registro de experimentos · encadenado por hash">
        <p>Cada idea se registra con su hipótesis <em>antes</em> de ejecutarla y cuenta en N aunque salga mal. Un candidato solo sustituye al campeón si mejora en Dev-A y en Dev-B, supera el efecto mínimo y el límite inferior del bootstrap por bloques (7 y 14 días) es positivo.</p>
      </Cabecera>

      <div className="cifras">
        <Cifra valor={String(lab.n_global)} pie="candidatos evaluados (N global, no se reinicia)" />
        <Cifra valor={camp ? titulo(camp).codigo : '—'} pie={`campeón vigente (${lab.campeon ?? '—'})`} tono="bat" />
        <Cifra valor={camp?.resultado ? eur(camp.resultado.ahorro_total_eur_dia) : '—'} pie="ahorro del campeón por día frente a C*, Desarrollo" />
        <Cifra valor={`${lab.aperturas_caja}/1`} pie="aperturas de la caja fuerte" />
      </div>

      <ol className="exps">
        {exps.map((e) => {
          const t = titulo(e), r = e.resultado, p = e.promocion;
          return (
            <li key={e.id} className={`exp${e.id === lab.campeon ? ' exp-campeon' : ''}`}>
              <div className="exp-cab">
                <span className="exp-id">{e.id}</span>
                <h3>{t.codigo}{r ? <span className="exp-nombre"> · {r.nombre}</span> : null}</h3>
                <Veredicto e={e} campeon={lab.campeon} />
              </div>
              <p className="exp-hip"><b>Hipótesis registrada</b>{e.registrado_utc ? ` el ${fecha(e.registrado_utc.slice(0, 10))}` : ''}: {t.resto}</p>
              {r && (
                <dl className="exp-num">
                  <div><dt>Ahorro Dev-A</dt><dd>{eur(r.ahorro_dev_a_eur_dia)}/día</dd></div>
                  <div><dt>Ahorro Dev-B</dt><dd>{eur(r.ahorro_dev_b_eur_dia)}/día</dd></div>
                  <div><dt>Fracción de E</dt><dd>{pct(r.fraccion_vs_E, 1)}</dd></div>
                  <div><dt>MAE precio D+1</dt><dd>{num(r.nivel1.precio_d1_mae_eur_mwh ?? null, 1)} €/MWh</dd></div>
                  <div><dt>nMAE FV</dt><dd>{num(r.nivel1.fv_d_nmae ?? null, 3)}</dd></div>
                  <div><dt>nMAE consumo</dt><dd>{num(r.nivel1.consumo_d_nmae ?? null, 3)}</dd></div>
                </dl>
              )}
              {p && !p.aceptada && p.motivos.length > 0 && (
                <p className="exp-motivo">Motivo: mejora de {eur(p.efecto_eur_dia, 3)}/día sobre el campeón, por debajo del mínimo de {eur(p.umbral_eur_dia ?? null, 2)}/día{p.limite_inferior['7'] != null ? ` (límite inferior bootstrap 7 días: ${eur(p.limite_inferior['7'], 3)})` : ''}.</p>
              )}
              {p?.aceptada && p.campeon_anterior && (
                <p className="exp-motivo ok">Promovido frente a {p.campeon_anterior}: +{eur(p.efecto_eur_dia, 3)}/día, límite inferior bootstrap {eur(p.limite_inferior['7'], 3)} (7 días) y {eur(p.limite_inferior['14'], 3)} (14 días).</p>
              )}
              <p className="exp-meta">
                {e.commit && <>Commit <a className="mono" href={`${REPO}/commit/${e.commit}`}>{e.commit.slice(0, 10)}</a></>}
                {e.verificaciones?.length ? <> · Re-ejecutado con el código actual: {e.verificaciones.every((v) => v.coincide) ? 'cifras idénticas' : 'difiere'}</> : null}
              </p>
            </li>
          );
        })}
      </ol>

      <section className="bloque" aria-labelledby="t-reglas">
        <div className="bloque-cab">
          <h2 id="t-reglas">Cambios de regla</h2>
          <p>Si cambia una regla del protocolo (por ejemplo, el umbral de promoción), queda aquí con su fecha y su hash; las comparaciones anteriores no se reescriben.</p>
        </div>
        {reglas.length ? (
          <ul className="eventos">
            {reglas.map((e) => (
              <li key={e.n} className="evento">
                <p><span className="mono">#{e.n}</span> <b>{String(e.datos?.titulo ?? e.datos?.id ?? e.tipo.replace(/_/g, ' '))}</b> · {fecha(e.ts_utc.slice(0, 10))} · <span className="mono">{hashCorto(e.hash)}</span></p>
                {e.datos?.motivo ? <p className="evento-mot">{String(e.datos.motivo)}</p> : null}
                {e.datos?.aprobado_por ? <p className="nota">Aprobado por {String(e.datos.aprobado_por)}{e.datos.aplica_a ? `. Aplica a: ${String(e.datos.aplica_a)}` : ''}.</p> : null}
              </li>
            ))}
          </ul>
        ) : <Aviso tono="pendiente">Ningún cambio de regla registrado todavía. Umbral de promoción vigente: {eur(exps.find((x) => x.promocion?.umbral_eur_dia)?.promocion?.umbral_eur_dia ?? null)}/día de efecto mínimo.</Aviso>}
      </section>

      <section className="bloque" aria-labelledby="t-diag">
        <div className="bloque-cab">
          <h2 id="t-diag">Diagnóstico: ¿qué previsión pesa más?</h2>
          <p>{baseDiag ? `${titulo(baseDiag).codigo} (${baseDiag.id}, campeón cuando se hizo el análisis)` : 'El campeón'} con una sola serie sustituida por la real. No son candidatos ni cuentan en N: indican dónde merece la pena mejorar.</p>
        </div>
        <table className="tabla">
          <thead><tr><th scope="col">Variante</th><th scope="col" className="n">Ahorro €/día</th><th scope="col" className="n">Fracción de E</th></tr></thead>
          <tbody>
            {baseDiag?.resultado && <tr className="fila-base"><td>{titulo(baseDiag).codigo} tal cual</td><td className="n">{num(baseDiag.resultado.ahorro_total_eur_dia, 2)}</td><td className="n">{pct(baseDiag.resultado.fraccion_vs_E, 1)}</td></tr>}
            {analisis.map((a) => (
              <tr key={a.n}><td>{NOMBRES[a.variante ?? ''] ?? a.variante}</td><td className="n">{num(a.ahorro_total_eur_dia ?? null, 2)}</td><td className="n">{pct(a.fraccion_vs_E ?? null, 1)}</td></tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="bloque" aria-labelledby="t-hitos">
        <h2 id="t-hitos" className="h-peq">Hitos del registro</h2>
        <ul className="eventos">
          {hitos.map((e) => <li key={e.n}><span className="mono">#{e.n}</span> {HITOS[e.tipo]} · {fecha(e.ts_utc.slice(0, 10))} · <span className="mono">{hashCorto(e.hash)}</span></li>)}
          <li>{lab.registro_entradas} entradas en total; última <span className="mono">{hashCorto(lab.registro_ultimo_hash)}</span></li>
        </ul>
      </section>
      <p className="nota">{lab.aviso}</p>
    </article>
  );
}
