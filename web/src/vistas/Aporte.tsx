import {useState} from 'react';
import {Aviso, Cabecera, Conclusion, Lectura} from '../comp/ui';
import {useT} from '../i18n';
import {dato} from '../i18n/datos';
import {useDatos, type Escalones} from '../lib/datos';
import {eur, num, pct} from '../lib/formato';

const PER = ['total', 'dev_a', 'dev_b'] as const;

export function Aporte() {
  const {aporte: t, comun} = useT();
  const {d: esc} = useDatos<Escalones>('/data/escalones.json');
  const [per, setPer] = useState<(typeof PER)[number]>('total');
  const [estrecho] = useState(() => matchMedia('(max-width: 640px)').matches);
  if (!esc) return <div className="cargando alto" aria-busy="true" />;
  const p = esc.periodos[per];
  const c = p.coste_eur_dia;
  const cs = Math.min(c.C, c.C2);
  const pasos: {id: string; corto: string; que: string; v: number; delta?: number; oraculo?: boolean}[] = [
    {id: 'A', ...t.pasos.A, v: c.A},
    {id: 'B', ...t.pasos.B, v: c.B, delta: c.A - c.B},
    {id: 'C*', ...t.pasos.C, v: cs, delta: c.B - cs},
    {id: 'D', ...t.pasos.D, v: c.D, delta: cs - c.D},
    {id: 'E', ...t.pasos.E, v: c.E, delta: c.D - c.E, oraculo: true},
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
      <Cabecera titulo={t.titulo} etiqueta={t.etiqueta}>
        <p>{t.entradilla}</p>
      </Cabecera>
      <Lectura>{t.lectura()}</Lectura>

      <div className="segmentos" role="radiogroup" aria-label={t.periodo}>
        {PER.map((k) => (
          <button key={k} role="radio" aria-checked={per === k} className={per === k ? 'activo' : ''} onClick={() => setPer(k)}>{t.periodos[k]} <span className="seg-v">{comun.dias(esc.periodos[k].dias)}</span></button>
        ))}
      </div>

      <figure className="escalera">
        <svg viewBox={`0 0 ${X0 + 5 * BW + 4 * GAP + 52} ${H + 64}`} role="img" aria-label={t.svg(pasos.map((s) => ({id: s.id, n: num(s.v, 2)})))}>
          <defs>
            <pattern id="rayado" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="8" height="8" fill="var(--papel-2)" /><line x1="0" y1="0" x2="0" y2="8" stroke="var(--tinta-3)" strokeWidth="2" />
            </pattern>
          </defs>
          {[0, 10, 20, 30, 40, 50].filter((v) => v < max).map((v) => (
            <g key={v}><line x1={0} x2={X0 + 5 * BW + 4 * GAP} y1={y(v)} y2={y(v)} className="rej" /><text x={X0 + 5 * BW + 4 * GAP + 6} y={y(v) + 4} className="eje">{eur(v, 0)}</text></g>
          ))}
          {pasos.map((s, i) => {
            const x = X0 + i * (BW + GAP);
            return (
              <g key={s.id} className={`esc esc-${s.id.replace('*', 's')}`}>
                <rect x={x} y={y(s.v)} width={BW} height={H - y(s.v)} rx={3} fill={s.oraculo ? 'url(#rayado)' : undefined} />
                <text x={x + BW / 2} y={y(s.v) - 10} textAnchor="middle" className="esc-v">{eur(s.v)}</text>
                <text x={x + BW / 2} y={H + 22} textAnchor="middle" className="esc-id">{s.corto}</text>
                {i < pasos.length - 1 && <line x1={x + BW} x2={x + BW + GAP} y1={y(pasos[i + 1].v)} y2={y(pasos[i + 1].v)} className="esc-con" />}
                {s.delta != null && (
                  <text x={x + BW / 2} y={H + 44} textAnchor="middle" className={`esc-d${s.oraculo ? ' or' : ''}`}>−{num(s.delta, 2)}</text>
                )}
              </g>
            );
          })}
        </svg>
        <figcaption>{t.pie(t.periodos[per], p.dias)}</figcaption>
      </figure>
      <Conclusion>
        {t.conclusion({a: eur(c.A), b: eur(c.B), regla: eur(cs), marea: eur(c.D), ahorro: eur(cs - c.D), frac: pct(p.fraccion_D_sobre_E, 0)})}
      </Conclusion>

      <div className="tres">
        {pasos.slice(1).map((s) => (
          <div key={s.id} className={`paso${s.oraculo ? ' paso-or' : ''}`}>
            <h3>{s.que}</h3>
            <p className="paso-v">{eur(s.delta!)} <span>{comun.alDia}</span></p>
            <p>{s.oraculo
              ? t.distancia(pct(p.fraccion_D_sobre_E, 1))
              : t.parte(pct(s.delta! / total, 0), eur(total))}</p>
          </div>
        ))}
      </div>

      <Aviso>{t.aviso(p.comparador, eur(c.C2), eur(c.C))}</Aviso>

      <section className="bloque" aria-labelledby="t-hist">
        <div className="bloque-cab">
          <h2 id="t-hist">{t.histTitulo}</h2>
          <Lectura>{t.histLectura}</Lectura>
          <Conclusion>{t.histConclusion(esc.dias_D_peor_que_Cstar, esc.periodos.total.dias, pct(h0a10 / h.n.reduce((a, b) => a + b, 0), 0))}</Conclusion>
        </div>
        <figure className="histo">
          <svg viewBox="0 0 640 190" role="img" aria-label={t.histSvg(esc.dias_D_peor_que_Cstar, esc.periodos.total.dias)}>
            {h.n.map((n, i) => {
              const w = 600 / h.n.length, x = 20 + i * w, alto = (n / hMax) * 140;
              const neg = h.bordes[i + 1] <= 0;
              return <rect key={i} x={x + 1} y={150 - alto} width={w - 2} height={alto} rx={2} className={neg ? 'h-neg' : 'h-pos'}><title>{t.histBarra(num(h.bordes[i], 1), num(h.bordes[i + 1], 1), n)}</title></rect>;
            })}
            {h.bordes.filter((_, i) => i % 2 === 0).map((b) => {
              const x = 20 + ((b - h.bordes[0]) / (h.bordes[h.bordes.length - 1] - h.bordes[0])) * 600;
              return <text key={b} x={x} y={170} textAnchor="middle" className="eje">{num(b, 0)}</text>;
            })}
            <text x={320} y={188} textAnchor="middle" className="eje">{t.histEje}</text>
          </svg>
        </figure>
      </section>
      <p className="nota">{dato(esc.aviso)} {t.version(esc.campeon, dato(esc.nombre))}</p>
    </article>
  );
}
