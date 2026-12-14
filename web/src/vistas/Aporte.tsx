import {useState} from 'react';
import {Aviso, Cabecera, Conclusion, Lectura} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {useDatos, type Escalones} from '../lib/datos';
import {eur, num, pct} from '../lib/formato';

const PER = {total: '2024 y 2025', dev_a: 'Solo 2024', dev_b: 'Solo 2025'} as const;

export function Aporte() {
  const {d: esc} = useDatos<Escalones>('/data/escalones.json');
  const [per, setPer] = useState<keyof typeof PER>('total');
  const [estrecho] = useState(() => matchMedia('(max-width: 640px)').matches);
  if (!esc) return <div className="cargando alto" aria-busy="true" />;
  const p = esc.periodos[per];
  const c = p.coste_eur_dia;
  const cs = Math.min(c.C, c.C2);
  const pasos = [
    {id: 'A', corto: 'Sin nada', nombre: 'A · Sin placas ni batería', v: c.A},
    {id: 'B', corto: 'Placas', nombre: 'B · Con placas, sin batería', v: c.B, delta: c.A - c.B, que: 'Lo que ahorran las placas'},
    {id: 'C*', corto: 'Bat. + regla', nombre: `C* · Batería con la mejor regla simple (${p.comparador})`, v: cs, delta: c.B - cs, que: 'Lo que ahorra la batería con una regla simple'},
    {id: 'D', corto: 'Marea', nombre: 'D · Batería gobernada por Marea', v: c.D, delta: cs - c.D, que: 'Lo que añade Marea (previsión + optimización)'},
    {id: 'E', corto: 'Techo', nombre: 'E · Techo teórico (oráculo)', v: c.E, delta: c.D - c.E, que: 'Lo que faltaría con una previsión perfecta', oraculo: true},
  ];
  const max = c.A * 1.04;
  const total = c.A - c.D;
  const movil = estrecho;
  const H = movil ? 260 : 300, BW = movil ? 92 : 120, GAP = movil ? 12 : 44, X0 = 8;
  const y = (v: number) => H - (v / max) * H;
  const h = esc.histograma_ahorro_dia;
  const hMax = Math.max(...h.n);
  const h0a10 = h.n.reduce((a, n, k) => a + (h.bordes[k] >= 0 && h.bordes[k + 1] <= 10 ? n : 0), 0);

  return (
    <article className="vista">
      <Cabecera titulo="De dónde sale el ahorro" etiqueta="Escalones de coste · cliente hipotético y simulado">
        <p>La misma nave, cinco escenarios: sin nada, con placas, con batería y una regla simple, con Marea y, como techo, con una previsión perfecta. Así se separa lo que ahorran las placas de lo que aporta decidir bien cuándo cargar la batería.</p>
      </Cabecera>
      <Lectura>
        Cada barra es el coste medio de la energía de un día, en euros. De izquierda a derecha se añade una pieza cada vez;
        el número verde de debajo es lo que baja respecto a la barra anterior. La última barra, rayada, es un techo de referencia <Ayuda t="oraculo" />, no un resultado.
      </Lectura>

      <div className="segmentos" role="radiogroup" aria-label="Periodo">
        {(Object.keys(PER) as (keyof typeof PER)[]).map((k) => (
          <button key={k} role="radio" aria-checked={per === k} className={per === k ? 'activo' : ''} onClick={() => setPer(k)}>{PER[k]} <span className="seg-v">{esc.periodos[k].dias} días</span></button>
        ))}
      </div>

      <figure className="escalera">
        <svg viewBox={`0 0 ${X0 + 5 * BW + 4 * GAP + 52} ${H + 64}`} role="img" aria-label={`Coste medio por día: ${pasos.map((s) => `${s.id} ${num(s.v, 2)} euros`).join(', ')}`}>
          <defs>
            <pattern id="rayado" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="8" height="8" fill="var(--papel-2)" /><line x1="0" y1="0" x2="0" y2="8" stroke="var(--tinta-3)" strokeWidth="2" />
            </pattern>
          </defs>
          {[0, 10, 20, 30, 40, 50].filter((v) => v < max).map((v) => (
            <g key={v}><line x1={0} x2={X0 + 5 * BW + 4 * GAP} y1={y(v)} y2={y(v)} className="rej" /><text x={X0 + 5 * BW + 4 * GAP + 6} y={y(v) + 4} className="eje">{v} €</text></g>
          ))}
          {pasos.map((s, i) => {
            const x = X0 + i * (BW + GAP);
            return (
              <g key={s.id} className={`esc esc-${s.id.replace('*', 's')}`}>
                <rect x={x} y={y(s.v)} width={BW} height={H - y(s.v)} rx={3} fill={s.oraculo ? 'url(#rayado)' : undefined} />
                <text x={x + BW / 2} y={y(s.v) - 10} textAnchor="middle" className="esc-v">{num(s.v, 2)} €</text>
                <text x={x + BW / 2} y={H + 22} textAnchor="middle" className="esc-id">{s.corto}</text>
                {i < pasos.length - 1 && <line x1={x + BW} x2={x + BW + GAP} y1={y(pasos[i + 1].v)} y2={y(pasos[i + 1].v)} className="esc-con" />}
                {s.delta != null && (
                  <text x={x + BW / 2} y={H + 44} textAnchor="middle" className={`esc-d${s.oraculo ? ' or' : ''}`}>−{num(s.delta, 2)}</text>
                )}
              </g>
            );
          })}
        </svg>
        <figcaption>Coste medio por día en euros ({PER[per]}, {p.dias} días). Letras internas: A, B, C*, D y E. El techo teórico (E) conoce de antemano el tiempo, los precios y el consumo de hoy y mañana: no es alcanzable.</figcaption>
      </figure>
      <Conclusion>
        Las placas bajan el coste de {eur(c.A)} a {eur(c.B)} al día. Con la batería y una regla simple baja a {eur(cs)}, y con Marea a {eur(c.D)}:
        Marea ahorra {eur(cs - c.D)} al día más que la regla, el {pct(p.fraccion_D_sobre_E, 0)} de lo que se ahorraría con una previsión perfecta.
      </Conclusion>

      <div className="tres">
        {pasos.slice(1).map((s) => (
          <div key={s.id} className={`paso${s.oraculo ? ' paso-or' : ''}`}>
            <h3>{s.que}</h3>
            <p className="paso-v">{eur(s.delta!)} <span>al día</span></p>
            <p>{s.oraculo
              ? `Distancia hasta el techo teórico. Marea consigue el ${pct(p.fraccion_D_sobre_E, 1)} del ahorro máximo posible frente a la regla.`
              : `${pct(s.delta! / total, 0)} de la bajada total, de «sin nada» a «con Marea» (${eur(total)} al día).`}</p>
          </div>
        ))}
      </div>

      <Aviso>
        <b>¿Qué es la «regla simple»?</b> Hay dos: la de un instalador por tramos horarios fijos (C) y otra que sí mira los precios de mañana ya publicados (C2). Se usa siempre la mejor de las dos, llamada C* (aquí, {p.comparador}: {eur(c.C2)} frente a {eur(c.C)} al día), para medir a Marea contra el rival más fuerte, no contra el más débil. Euros sin impuestos ni término de potencia.
      </Aviso>

      <section className="bloque" aria-labelledby="t-hist">
        <div className="bloque-cab">
          <h2 id="t-hist">Día a día, Marea no siempre gana</h2>
          <Lectura>
            Cada barra cuenta cuántos días ahorró Marea esa cantidad frente a la regla simple. Las barras verdes son días en que Marea gana; las coral, días en que sale más cara.
          </Lectura>
          <Conclusion>En {esc.dias_D_peor_que_Cstar} de {esc.periodos.total.dias} días Marea sale más cara que la regla, sobre todo cuando falla la previsión de producción solar o de consumo. En el {pct(h0a10 / h.n.reduce((a, b) => a + b, 0), 0)} de los días ahorra entre 0 y 10 €.</Conclusion>
        </div>
        <figure className="histo">
          <svg viewBox="0 0 640 190" role="img" aria-label={`Histograma del ahorro diario: ${esc.dias_D_peor_que_Cstar} días negativos de ${esc.periodos.total.dias}`}>
            {h.n.map((n, i) => {
              const w = 600 / h.n.length, x = 20 + i * w, alto = (n / hMax) * 140;
              const neg = h.bordes[i + 1] <= 0;
              return <rect key={i} x={x + 1} y={150 - alto} width={w - 2} height={alto} rx={2} className={neg ? 'h-neg' : 'h-pos'}><title>{`${num(h.bordes[i], 1)} a ${num(h.bordes[i + 1], 1)} €: ${n} días`}</title></rect>;
            })}
            {h.bordes.filter((_, i) => i % 2 === 0).map((b) => {
              const x = 20 + ((b - h.bordes[0]) / (h.bordes[h.bordes.length - 1] - h.bordes[0])) * 600;
              return <text key={b} x={x} y={170} textAnchor="middle" className="eje">{num(b, 0)}</text>;
            })}
            <text x={320} y={188} textAnchor="middle" className="eje">€ ahorrados ese día frente a la regla</text>
          </svg>
        </figure>
      </section>
      <p className="nota">{esc.aviso} Versión del modelo: {esc.campeon} ({esc.nombre}).</p>
    </article>
  );
}
