import {useState} from 'react';
import {Aviso, Cabecera, Cifra, Lectura} from '../comp/ui';
import {useT} from '../i18n';
import {dato} from '../i18n/datos';
import type {Textos} from '../i18n/es';
import {useDatos, type ResultadoSens, type Sensibilidades} from '../lib/datos';
import {eur, eurPor, num, pct, porciento} from '../lib/formato';

/** Forma de mostrar los valores de cada parámetro del banco; nombres y ayudas están en los diccionarios. */
const FMT: Record<string, (v: unknown, t: Textos['supuestos']) => string> = {
  'comunes.bateria.coste_desgaste_eur_kwh': (v) => eurPor(v as number, 'kWh', 2),
  'comunes.bateria.rte': (v) => pct(v as number, 0),
  'precios.margen_mas_ajustes_eur_kwh': (v) => eurPor(v as number, 'kWh', 3),
  'precios.excedentes.delta_eur_kwh': (v) => eurPor(v as number, 'kWh', 3),
  cliente: (v, t) => (t.clientes as Record<string, string>)[v as string] ?? String(v),
  'comunes.frio.capacidad_termica_kwh_k': (v) => `${num(v as number, 0)} kWh/K`,
  'comunes.bateria.ventana_soc': (v) => (v as number[]).map((x) => porciento(Math.round(x * 100))).join('–'),
  'comunes.limite_vertido_kw': (v) => `${num(v as number, 0)} kW`,
  'precios.compra.coef_perdidas': (v) => pct(v as number, 0),
  escenario: (v, t) => (v === 'rd1063' ? 'RD 1063' : t.actual),
};
const BASE: Record<string, unknown> = {
  'comunes.bateria.coste_desgaste_eur_kwh': 0.06, 'comunes.bateria.rte': 0.88, 'precios.margen_mas_ajustes_eur_kwh': 0.022,
  'precios.excedentes.delta_eur_kwh': 0.01, cliente: 'mixto', 'comunes.frio.capacidad_termica_kwh_k': 40,
  'comunes.bateria.ventana_soc': [0.1, 0.9], 'comunes.limite_vertido_kw': 60, 'precios.compra.coef_perdidas': 0, escenario: 'base',
};
const igual = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
/** Coste diario de la regla simple (C*) y de Marea (D) en una variante. El ahorro es C* − D, así que C* = D + ahorro. */
const costes = (r: ResultadoSens) => {
  const d = r?.coste_eur_dia?.D;
  return r && d != null ? {regla: d + r.ahorro_D_eur_dia, marea: d} : null;
};
/** ¿El ahorro sube o baja siempre en el mismo sentido al recorrer los valores? Solo para supuestos numéricos completos. */
const monotono = (valores: unknown[], res: ResultadoSens[]) => {
  if (valores.length < 3 || !valores.every((v) => typeof v === 'number') || res.some((r) => !r)) return true;
  const dif = res.slice(1).map((r, k) => r!.ahorro_D_eur_dia - res[k]!.ahorro_D_eur_dia);
  return dif.every((x) => x >= 0) || dif.every((x) => x <= 0);
};

export function QuePasaria() {
  const {supuestos: t, comun} = useT();
  const {d: s} = useDatos<Sensibilidades>('/data/sensibilidades.json');
  const [clave, setClave] = useState('comunes.bateria.coste_desgaste_eur_kwh');
  const [pos, setPos] = useState<Record<string, number>>({});
  if (!s) return <div className="cargando alto" aria-busy="true" />;
  const p = s.una_a_una.find((x) => x.clave === clave)!;
  const iBase = Math.max(0, p.valores.findIndex((v) => igual(v, BASE[clave])));
  const i = pos[clave] ?? iBase;
  const param = (k: string) => (t.parametros as Record<string, {nombre: string; ayuda: string} | undefined>)[k] ?? {nombre: k, ayuda: ''};
  const info = param(clave), fmt = (v: unknown) => (FMT[clave] ?? String)(v, t);
  const esBase = i === iBase;
  const r: ResultadoSens = esBase ? s.base : p.resultados[i];
  const cr = costes(r), cb = costes(s.base);
  const resPar = p.resultados.map((x, k) => (k === iBase && !x ? s.base : x));
  const noMono = !monotono(p.valores, resPar);
  const comb = Object.entries(s.combinadas);
  const cp = costes(s.combinadas.pesimista?.resultado ?? null);
  const pesimistaExplica = !!(cp && cb && cp.marea > cb.marea && cp.regla - cb.regla > cp.marea - cb.marea);
  const combSobreBase = comb.length > 0 && comb.every(([, v]) => v.resultado && v.resultado.ahorro_D_eur_dia > s.base.ahorro_D_eur_dia);
  const hechos = s.una_a_una.reduce((a, x) => a + x.resultados.filter(Boolean).length, 0);
  const totales = s.una_a_una.reduce((a, x) => a + x.valores.length, 0);

  return (
    <article className="vista">
      <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
        <p>{t.entradilla}</p>
      </Cabecera>
      <Lectura>{t.lectura()}</Lectura>
      {s.estado !== 'completo' && (
        <Aviso tono="pendiente">{t.pendiente(hechos, totales)}</Aviso>
      )}

      <div className="simulador">
        <fieldset className="sim-params">
          <legend>{t.cambia}</legend>
          {s.una_a_una.map((x) => (
            <label key={x.clave} className={x.clave === clave ? 'activo' : ''}>
              <input type="radio" name="param" checked={x.clave === clave} onChange={() => setClave(x.clave)} />
              <span>{param(x.clave).nombre}</span>
              <span className="sim-hechos">{x.resultados.filter(Boolean).length}/{x.valores.length}</span>
            </label>
          ))}
        </fieldset>

        <div className="sim-panel">
          <label className="sim-desl">
            <span className="sim-nombre">{info.nombre}</span>
            <span className="sim-ayuda">{info.ayuda}</span>
            <input
              type="range" min={0} max={p.valores.length - 1} step={1} value={i}
              onChange={(e) => setPos({...pos, [clave]: Number(e.target.value)})}
              aria-valuetext={fmt(p.valores[i])}
            />
            <span className="sim-marcas" aria-hidden="true">
              {p.valores.map((v, k) => <span key={k} className={`${k === i ? 'sel' : ''}${k === iBase ? ' base' : ''}`}>{fmt(v)}{k === iBase ? ` · ${t.base}` : ''}</span>)}
            </span>
          </label>

          <div className="cifras dos" aria-live="polite">
            {r ? (
              <>
                <Cifra valor={eur(r.ahorro_D_eur_dia)} pie={t.ahorroPie(fmt(p.valores[i]), esBase)} tono="bat" />
                <Cifra valor={pct(r.fraccion_D_sobre_E, 0)} pie={t.delMaximo()} />
              </>
            ) : (
              <>
                <Cifra valor={t.sinValor} pie={t.sinCalcular(fmt(p.valores[i]))} />
                <Cifra valor={eur(s.base.ahorro_D_eur_dia)} pie={t.referencia} tono="bat" />
              </>
            )}
          </div>
          {cr && (
            <dl className="sim-costes">
              <div><dt>{t.costeRegla}</dt><dd>{comun.porDia(eur(cr.regla))}{!esBase && cb && <small> ({t.base} {eur(cb.regla)})</small>}</dd></div>
              <div><dt>{t.costeMarea}</dt><dd>{comun.porDia(eur(cr.marea))}{!esBase && cb && <small> ({t.base} {eur(cb.marea)})</small>}</dd></div>
            </dl>
          )}
          {noMono && (
            <p className="sim-aviso">{t.noMonotono}</p>
          )}
          <div className="sim-comb">
            <span>{t.combinados}</span>
            {comb.map(([k, v]) => {
              const c = costes(v.resultado);
              return (
                <span key={k} className="sello" title={c ? t.combTitulo(eur(c.regla), eur(c.marea)) : undefined}>
                  {k === 'optimista' ? t.optimista : t.pesimista}: {v.resultado ? comun.porDia(eur(v.resultado.ahorro_D_eur_dia)) : t.pendienteMin}
                </span>
              );
            })}
          </div>
          {comb.some(([, v]) => v.resultado) && (
            <p className="sim-aviso">
              {comb.map(([k, v]) => {
                const c = costes(v.resultado);
                return c ? <span key={k}>{t.combDetalle(k === 'optimista', eur(c.regla), eur(c.marea))}</span> : null;
              })}
              {combSobreBase && t.combSobreBase(eur(s.base.ahorro_D_eur_dia), pesimistaExplica)}
            </p>
          )}
          <p className="nota">{t.nota(s.campeon, s.base.dias, s.version_banco)} {dato(s.aviso)}</p>
        </div>
      </div>
    </article>
  );
}
