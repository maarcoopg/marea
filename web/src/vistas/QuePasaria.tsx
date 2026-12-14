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
  const r: ResultadoSens = esBase ? {ahorro_D_eur_dia: s.base.ahorro_D_eur_dia, fraccion_D_sobre_E: s.base.fraccion_D_sobre_E} : p.resultados[i];
  const hechos = s.una_a_una.reduce((a, x) => a + x.resultados.filter(Boolean).length, 0);
  const totales = s.una_a_una.reduce((a, x) => a + x.valores.length, 0);

  return (
    <article className="vista">
      <Cabecera titulo="Qué pasaría si…" etiqueta="Sensibilidades predefinidas del banco de pruebas">
        <p>Los supuestos del banco (coste de la batería, rendimiento, tarifa, tipo de cliente, regulación) se fijaron antes de comparar modelos. Aquí se mueve uno cada vez y se ve cómo cambia el ahorro de la versión vigente de Marea. Se publican todas, también las que salen mal.</p>
      </Cabecera>
      <Lectura>
        Elige a la izquierda un supuesto y mueve el deslizador. Las cifras dicen cuánto ahorraría Marea al día frente a la regla simple <Ayuda t="regla" /> con ese valor.
        El valor subrayado («base») es el que se usa en el resto de la web.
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
          <div className="sim-comb">
            <span>Casos combinados:</span>
            {Object.entries(s.combinadas).map(([k, v]) => (
              <span key={k} className="sello">{k === 'optimista' ? 'Optimista' : 'Pesimista'}: {v.resultado ? eur(v.resultado.ahorro_D_eur_dia) + '/día' : 'pendiente'}</span>
            ))}
          </div>
          <p className="nota">Base: versión {s.campeon}, {s.base.dias} días de Desarrollo, banco {s.version_banco}. {s.aviso}</p>
        </div>
      </div>
    </article>
  );
}
