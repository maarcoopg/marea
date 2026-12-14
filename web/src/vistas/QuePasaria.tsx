import {useState} from 'react';
import {Aviso, Cabecera, Cifra, Lectura} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {useDatos, type ResultadoSens, type Sensibilidades} from '../lib/datos';
import {eur, num, pct} from '../lib/formato';

/** Nombre, unidad y forma de mostrar cada parámetro del banco. */
const PARAM: Record<string, {nombre: string; ayuda: string; fmt: (v: unknown) => string}> = {
  'comunes.bateria.coste_desgaste_eur_kwh': {nombre: 'Desgaste de la batería', ayuda: 'Coste por kWh descargado', fmt: (v) => `${num(v as number, 2)} €/kWh`},
  'comunes.bateria.rte': {nombre: 'Rendimiento de ida y vuelta', ayuda: 'Energía que vuelve de cada kWh guardado', fmt: (v) => `${num((v as number) * 100, 0)} %`},
  'precios.margen_mas_ajustes_eur_kwh': {nombre: 'Margen de la comercializadora', ayuda: 'Margen y ajustes sobre el precio mayorista', fmt: (v) => `${num(v as number, 3)} €/kWh`},
  'precios.excedentes.delta_eur_kwh': {nombre: 'Descuento en la venta de excedentes', ayuda: 'Lo que se resta al precio de los excedentes', fmt: (v) => `${num(v as number, 3)} €/kWh`},
  cliente: {nombre: 'Tipo de cliente', ayuda: 'Las tres naves hipotéticas del banco', fmt: (v) => ({mixto: 'Frío + flota', solo_frio: 'Solo frío', solo_flota: 'Solo flota'} as Record<string, string>)[v as string] ?? String(v)},
  'comunes.frio.capacidad_termica_kwh_k': {nombre: 'Inercia de la cámara de frío', ayuda: 'Capacidad térmica: cuánto aguanta sin compresor', fmt: (v) => `${num(v as number, 0)} kWh/K`},
  'comunes.bateria.ventana_soc': {nombre: 'Ventana de carga permitida', ayuda: 'Mínimo y máximo de la batería', fmt: (v) => (v as number[]).map((x) => `${Math.round(x * 100)} %`).join('–')},
  'comunes.limite_vertido_kw': {nombre: 'Límite de vertido a la red', ayuda: 'Potencia máxima de excedentes', fmt: (v) => `${num(v as number, 0)} kW`},
  'precios.compra.coef_perdidas': {nombre: 'Coeficiente de pérdidas', ayuda: 'Pérdidas de red aplicadas a la compra', fmt: (v) => `${num((v as number) * 100, 0)} %`},
  escenario: {nombre: 'Escenario regulatorio', ayuda: 'RD 1063: la carga de la batería no paga peajes ni cargos', fmt: (v) => (v === 'rd1063' ? 'RD 1063' : 'Actual')},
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
  const {d: s} = useDatos<Sensibilidades>('/data/sensibilidades.json');
  const [clave, setClave] = useState('comunes.bateria.coste_desgaste_eur_kwh');
  const [pos, setPos] = useState<Record<string, number>>({});
  if (!s) return <div className="cargando alto" aria-busy="true" />;
  const p = s.una_a_una.find((x) => x.clave === clave)!;
  const iBase = Math.max(0, p.valores.findIndex((v) => igual(v, BASE[clave])));
  const i = pos[clave] ?? iBase;
  const info = PARAM[clave] ?? {nombre: clave, ayuda: '', fmt: String};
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
      <Cabecera titulo="Qué pasaría si…" etiqueta="Sensibilidades predefinidas del banco de pruebas">
        <p>Los supuestos del banco (coste de la batería, rendimiento, tarifa, tipo de cliente, regulación) se fijaron antes de comparar modelos. Aquí se mueve uno cada vez y se ve cómo cambia el ahorro de la versión vigente de Marea. Se publican todas, también las que salen mal.</p>
      </Cabecera>
      <Lectura>
        Elige un supuesto de la lista y mueve el deslizador. Las cifras dicen cuánto ahorraría Marea al día frente a la regla simple <Ayuda t="regla" /> con ese valor.
        El valor subrayado («base») es el que se usa en el resto de la web.
        Ojo: el ahorro no va en línea recta. En cada valor se recalculan los dos costes (con Marea y con la regla simple) y el ahorro es la diferencia;
        si un supuesto perjudica más a la regla que a Marea, el ahorro crece aunque el supuesto sea peor para todos. Debajo se ven los dos costes.
      </Lectura>
      {s.estado !== 'completo' && (
        <Aviso tono="pendiente"><b>Cálculo pendiente.</b> {hechos} de {totales} puntos calculados. El valor base es el resultado real de Desarrollo; los demás aparecerán cuando se ejecuten las sensibilidades sobre el campeón.</Aviso>
      )}

      <div className="simulador">
        <fieldset className="sim-params">
          <legend>Supuesto que cambia</legend>
          {s.una_a_una.map((x) => (
            <label key={x.clave} className={x.clave === clave ? 'activo' : ''}>
              <input type="radio" name="param" checked={x.clave === clave} onChange={() => setClave(x.clave)} />
              <span>{PARAM[x.clave]?.nombre ?? x.clave}</span>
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
              aria-valuetext={info.fmt(p.valores[i])}
            />
            <span className="sim-marcas" aria-hidden="true">
              {p.valores.map((v, k) => <span key={k} className={`${k === i ? 'sel' : ''}${k === iBase ? ' base' : ''}`}>{info.fmt(v)}{k === iBase ? ' · base' : ''}</span>)}
            </span>
          </label>

          <div className="cifras dos" aria-live="polite">
            {r ? (
              <>
                <Cifra valor={eur(r.ahorro_D_eur_dia)} pie={`ahorro por día frente a la regla simple con ${info.fmt(p.valores[i])}${esBase ? ' (base)' : ''}`} tono="bat" />
                <Cifra valor={pct(r.fraccion_D_sobre_E, 0)} pie={<>del ahorro máximo teórico, solo como techo de referencia <Ayuda t="oraculo" /></>} />
              </>
            ) : (
              <>
                <Cifra valor="Pendiente" pie={`sin calcular para ${info.fmt(p.valores[i])}`} />
                <Cifra valor={eur(s.base.ahorro_D_eur_dia)} pie="referencia: valor base (calculado)" tono="bat" />
              </>
            )}
          </div>
          {cr && (
            <dl className="sim-costes">
              <div><dt>Coste con la regla simple</dt><dd>{eur(cr.regla)}/día{!esBase && cb && <small> (base {eur(cb.regla)})</small>}</dd></div>
              <div><dt>Coste con Marea</dt><dd>{eur(cr.marea)}/día{!esBase && cb && <small> (base {eur(cb.marea)})</small>}</dd></div>
            </dl>
          )}
          {noMono && (
            <p className="sim-aviso">Aquí el ahorro no sigue el orden de los valores. No es un error: en algún tramo el coste de la regla simple cambia más que el de Marea. Compara los dos costes al mover el deslizador.</p>
          )}
          <div className="sim-comb">
            <span>Casos combinados:</span>
            {comb.map(([k, v]) => {
              const c = costes(v.resultado);
              return (
                <span key={k} className="sello" title={c ? `Regla simple ${eur(c.regla)}/día · Marea ${eur(c.marea)}/día` : undefined}>
                  {k === 'optimista' ? 'Optimista' : 'Pesimista'}: {v.resultado ? eur(v.resultado.ahorro_D_eur_dia) + '/día' : 'pendiente'}
                </span>
              );
            })}
          </div>
          {comb.some(([, v]) => v.resultado) && (
            <p className="sim-aviso">
              {comb.map(([k, v]) => {
                const c = costes(v.resultado);
                return c ? <span key={k}>{k === 'optimista' ? 'Optimista (batería más barata y eficiente)' : 'Pesimista (batería más cara y menos eficiente)'}: regla simple {eur(c.regla)}/día, Marea {eur(c.marea)}/día. </span> : null;
              })}
              {combSobreBase && <>Los dos ahorran más que la base ({eur(s.base.ahorro_D_eur_dia)}/día) porque el ahorro es la diferencia entre ambos costes{pesimistaExplica ? ': en el pesimista todo sale más caro, pero la regla simple se encarece más que Marea.' : '.'}</>}
            </p>
          )}
          <p className="nota">Base: versión {s.campeon}, {s.base.dias} días de Desarrollo, banco {s.version_banco}. {s.aviso}</p>
        </div>
      </div>
    </article>
  );
}
