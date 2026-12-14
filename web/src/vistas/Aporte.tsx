import {useState} from 'react';
import {Aviso, Cabecera} from '../comp/ui';
import {useDatos, type Escalones} from '../lib/datos';
import {eur, num, pct} from '../lib/formato';

const PER = {total: 'Todo Desarrollo', dev_a: 'Dev-A (2024)', dev_b: 'Dev-B (2025)'} as const;

export function Aporte() {
  const {d: esc} = useDatos<Escalones>('/data/escalones.json');
  const [per, setPer] = useState<keyof typeof PER>('total');
  if (!esc) return <div className="cargando alto" aria-busy="true" />;
  const p = esc.periodos[per];
  const c = p.coste_eur_dia;
  const cs = Math.min(c.C, c.C2);
  const pasos = [
    {id: 'A', nombre: 'A · Sin placas ni batería', v: c.A},
    {id: 'B', nombre: 'B · Con placas, sin batería', v: c.B, delta: c.A - c.B, que: 'Mérito de las placas'},
    {id: 'C*', nombre: `C* · Batería con la mejor regla (${p.comparador})`, v: cs, delta: c.B - cs, que: 'Mérito de la batería con una regla simple'},
    {id: 'D', nombre: 'D · Batería con el optimizador', v: c.D, delta: cs - c.D, que: 'Mérito de la previsión y la optimización'},
    {id: 'E', nombre: 'E · Oráculo del horizonte', v: c.E, delta: c.D - c.E, que: 'Lo que faltaría con previsión perfecta', oraculo: true},
  ];
  const max = c.A * 1.04;
  const total = c.A - c.D;
  const H = 300, BW = 120, GAP = 44, X0 = 8;
  const y = (v: number) => H - (v / max) * H;
  const h = esc.histograma_ahorro_dia;
  const hMax = Math.max(...h.n);

  return (
    <article className="vista">
      <Cabecera titulo="¿Cuánto aporta cada pieza?" etiqueta="Escalones de coste · cliente hipotético y simulado">
        <p>El coste diario de la energía de la nave en cinco escenarios, del más simple al de referencia. Así se separa lo que ahorran las placas de lo que aporta decidir bien cuándo cargar la batería.</p>
      </Cabecera>

      <div className="segmentos" role="radiogroup" aria-label="Periodo">
        {(Object.keys(PER) as (keyof typeof PER)[]).map((k) => (
          <button key={k} role="radio" aria-checked={per === k} className={per === k ? 'activo' : ''} onClick={() => setPer(k)}>{PER[k]} <span className="seg-v">{esc.periodos[k].dias} días</span></button>
        ))}
      </div>

      <figure className="escalera">
        <svg viewBox={`0 0 ${X0 + 5 * BW + 4 * GAP + 8} ${H + 64}`} role="img" aria-label={`Coste medio por día: ${pasos.map((s) => `${s.id} ${num(s.v, 2)} euros`).join(', ')}`}>
          <defs>
            <pattern id="rayado" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="8" height="8" fill="var(--papel-2)" /><line x1="0" y1="0" x2="0" y2="8" stroke="var(--tinta-3)" strokeWidth="2" />
            </pattern>
          </defs>
          {[0, 10, 20, 30, 40, 50].filter((v) => v < max).map((v) => (
            <g key={v}><line x1={0} x2={X0 + 5 * BW + 4 * GAP} y1={y(v)} y2={y(v)} className="rej" /><text x={X0 + 5 * BW + 4 * GAP + 6} y={y(v) + 4} className="eje">{v}</text></g>
          ))}
          {pasos.map((s, i) => {
            const x = X0 + i * (BW + GAP);
            return (
              <g key={s.id} className={`esc esc-${s.id.replace('*', 's')}`}>
                <rect x={x} y={y(s.v)} width={BW} height={H - y(s.v)} rx={3} fill={s.oraculo ? 'url(#rayado)' : undefined} />
                <text x={x + BW / 2} y={y(s.v) - 10} textAnchor="middle" className="esc-v">{num(s.v, 2)} €</text>
                <text x={x + BW / 2} y={H + 22} textAnchor="middle" className="esc-id">{s.id}</text>
                {i < pasos.length - 1 && <line x1={x + BW} x2={x + BW + GAP} y1={y(pasos[i + 1].v)} y2={y(pasos[i + 1].v)} className="esc-con" />}
                {s.delta != null && (
                  <text x={x + BW / 2} y={H + 44} textAnchor="middle" className={`esc-d${s.oraculo ? ' or' : ''}`}>−{num(s.delta, 2)}</text>
                )}
              </g>
            );
          })}
        </svg>
        <figcaption>Coste medio por día en euros ({PER[per]}, {p.dias} días). Debajo de cada barra, lo que baja respecto a la anterior. E es una referencia: usa la previsión perfecta de D y D+1 y no es un resultado alcanzable.</figcaption>
      </figure>

      <div className="tres">
        {pasos.slice(1).map((s) => (
          <div key={s.id} className={`paso${s.oraculo ? ' paso-or' : ''}`}>
            <h3>{s.que}</h3>
            <p className="paso-v">{eur(s.delta!)} <span>al día</span></p>
            <p>{s.oraculo
              ? `Diferencia entre D y el oráculo. D captura el ${pct(p.fraccion_D_sobre_E, 1)} del ahorro de E frente a C*.`
              : `${pct(s.delta! / total, 0)} de la bajada total de A a D (${eur(total)} al día).`}</p>
          </div>
        ))}
      </div>

      <Aviso>
        C es la regla de instalador por tramos horarios (TOU) y C2 una regla que sí usa los precios del día siguiente ya publicados; C* es la mejor de las dos en cada periodo (aquí, {p.comparador}: {eur(c.C2)} frente a {eur(c.C)} al día). El optimizador se mide contra la más fuerte, no contra la más débil. EUR sin impuestos ni término de potencia.
      </Aviso>

      <section className="bloque" aria-labelledby="t-hist">
        <div className="bloque-cab">
          <h2 id="t-hist">Día a día, no siempre gana</h2>
          <p>Ahorro de D frente a C* en cada uno de los 665 días de Desarrollo. En {esc.dias_D_peor_que_Cstar} días el optimizador sale más caro que la regla, sobre todo cuando la previsión de FV o de consumo falla.</p>
        </div>
        <figure className="histo">
          <svg viewBox="0 0 640 190" role="img" aria-label={`Histograma del ahorro diario: ${esc.dias_D_peor_que_Cstar} días negativos de 665`}>
            {h.n.map((n, i) => {
              const w = 600 / h.n.length, x = 20 + i * w, alto = (n / hMax) * 140;
              const neg = h.bordes[i + 1] <= 0;
              return <rect key={i} x={x + 1} y={150 - alto} width={w - 2} height={alto} rx={2} className={neg ? 'h-neg' : 'h-pos'}><title>{`${num(h.bordes[i], 1)} a ${num(h.bordes[i + 1], 1)} €: ${n} días`}</title></rect>;
            })}
            {h.bordes.filter((_, i) => i % 2 === 0).map((b) => {
              const x = 20 + ((b - h.bordes[0]) / (h.bordes[h.bordes.length - 1] - h.bordes[0])) * 600;
              return <text key={b} x={x} y={170} textAnchor="middle" className="eje">{num(b, 0)}</text>;
            })}
            <text x={320} y={188} textAnchor="middle" className="eje">€ ahorrados ese día (D frente a C*)</text>
          </svg>
        </figure>
      </section>
      <p className="nota">{esc.aviso} Campeón {esc.campeon} ({esc.nombre}).</p>
    </article>
  );
}
