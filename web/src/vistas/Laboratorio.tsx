import {Aviso, Cabecera, Cifra, Lectura} from '../comp/ui';
import {useT} from '../i18n';
import {cambio, dato, hipotesis} from '../i18n/datos';
import {REPO, useDatos, type Experimento, type Laboratorio as Lab} from '../lib/datos';
import {eur, eurPor, eurSigno, fecha, hashCorto, num, pct} from '../lib/formato';

function titulo(e: Experimento) {
  const h = hipotesis(e.id, e.hipotesis ?? '');
  const k = h.indexOf(':');
  return {codigo: k > 0 ? h.slice(0, k) : e.id, resto: k > 0 ? h.slice(k + 1).trim() : h};
}

function Veredicto({e, campeon}: {e: Experimento; campeon: string | null}) {
  const {laboratorio: t} = useT();
  const p = e.promocion;
  if (e.id === campeon) return <span className="sello s-campeon">{t.campeon}</span>;
  if (!p) return <span className="sello">{t.sinDecision}</span>;
  if (p.aceptada) return <span className="sello s-ok">{t.promovido(!p.campeon_anterior)}</span>;
  return <span className="sello s-no">{t.noPromovido}</span>;
}

export function Laboratorio() {
  const {laboratorio: t, comun} = useT();
  const hito = (tipo: string) => (t.hitos as Record<string, string | undefined>)[tipo];
  const {d: lab} = useDatos<Lab>('/data/laboratorio.json');
  if (!lab) return <div className="cargando alto" aria-busy="true" />;
  const exps = lab.experimentos;
  const analisis = lab.eventos.filter((e) => e.tipo === 'analisis');
  const hitos = lab.eventos.filter((e) => hito(e.tipo));
  const reglas = lab.eventos.filter((e) => e.tipo !== 'analisis' && !hito(e.tipo));
  const camp = exps.find((e) => e.id === lab.campeon);
  const codigoBase = (analisis[0]?.analisis ?? '').split('-').pop() ?? '';
  const baseDiag = exps.find((e) => titulo(e).codigo === codigoBase) ?? camp;

  return (
    <article className="vista">
      <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
        <p>{t.entradilla()}</p>
      </Cabecera>
      <Lectura>{t.lectura()}</Lectura>

      <div className="cifras">
        <Cifra valor={String(lab.n_global)} pie={t.nGlobal()} />
        <Cifra valor={camp ? titulo(camp).codigo : '—'} pie={t.vigente(lab.campeon ?? '—')} tono="bat" />
        <Cifra valor={camp?.resultado ? eur(camp.resultado.ahorro_total_eur_dia) : '—'} pie={t.ahorroVigente} />
        <Cifra valor={`${lab.aperturas_caja}/1`} pie={t.caja()} />
      </div>

      <ol className="exps">
        {exps.map((e) => {
          const id = titulo(e), r = e.resultado, p = e.promocion;
          return (
            <li key={e.id} className={`exp${e.id === lab.campeon ? ' exp-campeon' : ''}`}>
              <div className="exp-cab">
                <span className="exp-id">{e.id}</span>
                <h3>{id.codigo}{r ? <span className="exp-nombre"> · {dato(r.nombre)}</span> : null}</h3>
                <Veredicto e={e} campeon={lab.campeon} />
              </div>
              <p className="exp-hip"><b>{t.hipotesis}</b>{e.registrado_utc ? t.hipotesisEl(fecha(e.registrado_utc.slice(0, 10))) : ''}: {id.resto}</p>
              {r && (
                <dl className="exp-num">
                  <div><dt>{t.ahorro2024}</dt><dd>{comun.porDia(eur(r.ahorro_dev_a_eur_dia))}</dd></div>
                  <div><dt>{t.ahorro2025}</dt><dd>{comun.porDia(eur(r.ahorro_dev_b_eur_dia))}</dd></div>
                  <div><dt>{t.delTecho}</dt><dd>{pct(r.fraccion_vs_E, 1)}</dd></div>
                  <div><dt>{t.errPrecio}</dt><dd>{eurPor(r.nivel1.precio_d1_mae_eur_mwh ?? null, 'MWh', 1)}</dd></div>
                  <div><dt>{t.errSolar}</dt><dd>{num(r.nivel1.fv_d_nmae ?? null, 3)}</dd></div>
                  <div><dt>{t.errConsumo}</dt><dd>{num(r.nivel1.consumo_d_nmae ?? null, 3)}</dd></div>
                </dl>
              )}
              {p && !p.aceptada && p.motivos.length > 0 && (
                <p className="exp-motivo">{t.motivo({efecto: eur(p.efecto_eur_dia, 3), umbral: eur(p.umbral_eur_dia ?? null, 2), lim: p.limite_inferior['7'] != null ? eur(p.limite_inferior['7'], 3) : null})}</p>
              )}
              {p?.aceptada && p.campeon_anterior && (
                <p className="exp-motivo ok">{t.promovidoFrente({a: p.campeon_anterior, efecto: eurSigno(p.efecto_eur_dia ?? 0, 3), l7: eur(p.limite_inferior['7'], 3), l14: eur(p.limite_inferior['14'], 3)})}</p>
              )}
              <p className="exp-meta">
                {e.commit && <>Commit <a className="mono" href={`${REPO}/commit/${e.commit}`}>{e.commit.slice(0, 10)}</a></>}
                {e.verificaciones?.length ? <> · {t.reejecutado}{e.verificaciones.every((v) => v.coincide) ? t.identicas : t.difiere}</> : null}
              </p>
            </li>
          );
        })}
      </ol>

      <section className="bloque" aria-labelledby="t-reglas">
        <div className="bloque-cab">
          <h2 id="t-reglas">{t.reglas}</h2>
          <p>{t.reglasTexto}</p>
        </div>
        {reglas.length ? (
          <ul className="eventos">
            {reglas.map((e) => (
              <li key={e.n} className="evento">
                <p><span className="mono">#{e.n}</span> <b>{String(e.datos?.titulo ?? e.datos?.id ?? dato(e.tipo.replace(/_/g, ' ')))}</b> · {fecha(e.ts_utc.slice(0, 10))} · <span className="mono">{hashCorto(e.hash)}</span></p>
                {e.datos?.motivo ? <p className="evento-mot">{cambio(e.n, 'motivo', String(e.datos.motivo))}</p> : null}
                {e.datos?.aprobado_por ? <p className="nota">{t.aprobado(cambio(e.n, 'aprobado_por', String(e.datos.aprobado_por)), e.datos.aplica_a ? cambio(e.n, 'aplica_a', String(e.datos.aplica_a)) : null)}</p> : null}
              </li>
            ))}
          </ul>
        ) : <Aviso tono="pendiente">{t.sinReglas(eur(exps.find((x) => x.promocion?.umbral_eur_dia)?.promocion?.umbral_eur_dia ?? null))}</Aviso>}
      </section>

      <section className="bloque" aria-labelledby="t-diag">
        <div className="bloque-cab">
          <h2 id="t-diag">{t.diag}</h2>
          <Lectura>{t.diagLectura}</Lectura>
          <p>{baseDiag ? t.diagBase(titulo(baseDiag).codigo, baseDiag.id) : t.diagCampeon}{t.diagTexto}</p>
        </div>
        <table className="tabla">
          <thead><tr><th scope="col">{t.variante}</th><th scope="col" className="n">{t.ahorroDia}</th><th scope="col" className="n">{t.delTecho}</th></tr></thead>
          <tbody>
            {baseDiag?.resultado && <tr className="fila-base"><td>{t.talCual(titulo(baseDiag).codigo)}</td><td className="n">{num(baseDiag.resultado.ahorro_total_eur_dia, 2)}</td><td className="n">{pct(baseDiag.resultado.fraccion_vs_E, 1)}</td></tr>}
            {analisis.map((a) => (
              <tr key={a.n}><td>{(t.variantes as Record<string, string>)[a.variante ?? ''] ?? a.variante}</td><td className="n">{num(a.ahorro_total_eur_dia ?? null, 2)}</td><td className="n">{pct(a.fraccion_vs_E ?? null, 1)}</td></tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="bloque" aria-labelledby="t-hitos">
        <h2 id="t-hitos" className="h-peq">{t.hitosTitulo}</h2>
        <ul className="eventos">
          {hitos.map((e) => <li key={e.n}><span className="mono">#{e.n}</span> {hito(e.tipo)} · {fecha(e.ts_utc.slice(0, 10))} · <span className="mono">{hashCorto(e.hash)}</span></li>)}
          <li>{t.entradas(lab.registro_entradas)}<span className="mono">{hashCorto(lab.registro_ultimo_hash)}</span></li>
        </ul>
      </section>
      <p className="nota">{dato(lab.aviso)}</p>
    </article>
  );
}
