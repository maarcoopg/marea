import {useCallback, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent} from 'react';
import type {Dia} from '../lib/datos';
import {num} from '../lib/formato';

/** Línea de tiempo de 24 h: precio, potencia y batería, con un cursor arrastrable. */
type P = {dia: Dia; idx: number; onIdx: (i: number) => void; onSuelta?: () => void; linea: 'D' | 'Cstar'};

const PADL = 44, PADR = 12;
const BANDAS = [
  {id: 'precio', y: 6, h: 62, t: 'Precio de la luz · €/kWh'},
  {id: 'potencia', y: 88, h: 74, t: 'Placas y consumo · kW'},
  {id: 'soc', y: 182, h: 56, t: 'Batería · % de carga'},
];
const H = 262;

function escalon(vals: number[], x: (i: number) => number, y: (v: number) => number) {
  let d = '';
  vals.forEach((v, i) => { d += `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}H${x(i + 1).toFixed(1)}`; });
  return d;
}
function area(vals: number[], x: (i: number) => number, y: (v: number) => number, y0: number) {
  let d = `M${x(0)},${y0}`;
  vals.forEach((v, i) => { d += `L${x(i).toFixed(1)},${y(v).toFixed(1)}L${x(i + 1).toFixed(1)},${y(v).toFixed(1)}`; });
  return d + `L${x(vals.length)},${y0}Z`;
}
function linea(vals: number[], x: (i: number) => number, y: (v: number) => number) {
  return vals.map((v, i) => `${i ? 'L' : 'M'}${x(i + 0.5).toFixed(1)},${y(v).toFixed(1)}`).join('');
}

export function Linea24({dia, idx, onIdx, onSuelta, linea: lin}: P) {
  const svg = useRef<SVGSVGElement>(null);
  const [W] = useState(() => (matchMedia('(max-width: 640px)').matches ? 460 : 960));
  const n = dia.cuartos;
  const x = useCallback((i: number) => PADL + (i / n) * (W - PADL - PADR), [n, W]);

  const g = useMemo(() => {
    const [bp, bw, bs] = BANDAS;
    const pc = dia.precio_compra_eur_kwh, pv = dia.precio_venta_eur_kwh;
    const pMax = Math.max(0.05, ...pc) * 1.08, pMin = Math.min(0, ...pv);
    const yP = (v: number) => bp.y + bp.h - ((v - pMin) / (pMax - pMin)) * bp.h;
    const L = dia[lin];
    const kMax = Math.max(20, ...dia.fv_kw, ...L.consumo_kw, ...L.imp_kw) * 1.05;
    const yW = (v: number) => bw.y + bw.h - (v / kMax) * bw.h;
    const yS = (v: number) => bs.y + bs.h - v * bs.h;
    const otra = lin === 'D' ? dia.Cstar : dia.D;
    return {
      pMax, pMin, kMax, yP, yW, yS,
      compra: escalon(pc, x, yP), venta: escalon(pv, x, yP),
      fv: area(dia.fv_kw, x, yW, bw.y + bw.h),
      imp: area(L.imp_kw, x, yW, bw.y + bw.h),
      consumo: escalon(L.consumo_kw, x, yW),
      soc: linea(L.soc, x, yS), socOtra: linea(otra.soc, x, yS),
    };
  }, [dia, lin, x]);

  const desdeEvento = (e: PointerEvent) => {
    const r = svg.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    onIdx(Math.max(0, Math.min(n - 0.001, ((px - PADL) / (W - PADL - PADR)) * n)));
  };
  const tecla = (e: KeyboardEvent) => {
    const paso = e.shiftKey || e.key === 'PageUp' || e.key === 'PageDown' ? 4 : 1;
    const m: Record<string, number> = {ArrowRight: paso, ArrowUp: paso, PageUp: 4, ArrowLeft: -paso, ArrowDown: -paso, PageDown: -4};
    if (e.key in m) { e.preventDefault(); onIdx(Math.max(0, Math.min(n - 0.001, Math.floor(idx) + m[e.key]))); }
    else if (e.key === 'Home') { e.preventDefault(); onIdx(0); }
    else if (e.key === 'End') { e.preventDefault(); onIdx(n - 1); }
  };
  const i = Math.floor(idx);
  const cx = x(idx);
  const horas = W < 600 ? [0, 6, 12, 18, 24] : [0, 3, 6, 9, 12, 15, 18, 21, 24];

  return (
    <div className="l24">
      <svg
        ref={svg} viewBox={`0 0 ${W} ${H}`} className="l24-svg" role="slider" tabIndex={0}
        aria-label="Hora del día reproducido" aria-valuemin={0} aria-valuemax={n - 1} aria-valuenow={i}
        aria-valuetext={`${dia.hora_local[i]}, precio de la luz ${num(dia.precio_compra_eur_kwh[i], 3)} euros por kWh, batería ${Math.round(dia[lin].soc[i] * 100)} %`}
        onPointerDown={(e) => { (e.target as Element).setPointerCapture?.(e.pointerId); desdeEvento(e); }}
        onPointerMove={(e) => { if (e.buttons) desdeEvento(e); }}
        onPointerUp={() => onSuelta?.()}
        onKeyDown={tecla}
      >
        {BANDAS.map((b) => <rect key={b.id} x={PADL} y={b.y} width={W - PADL - PADR} height={b.h} className="l24-fondo" />)}
        {horas.map((h) => (
          <g key={h}>
            <line x1={x((h / 24) * n)} x2={x((h / 24) * n)} y1={4} y2={H - 18} className="l24-rej" />
            <text x={x((h / 24) * n)} y={H - 4} className="l24-eje" textAnchor={h === 0 ? 'start' : h === 24 ? 'end' : 'middle'}>{String(h).padStart(2, '0')}h</text>
          </g>
        ))}
        <text x={PADL - 6} y={BANDAS[0].y + BANDAS[0].h} className="l24-eje" textAnchor="end">{num(g.pMin, 2)}</text>
        <text x={PADL - 6} y={BANDAS[0].y + 22} className="l24-eje" textAnchor="end">{num(g.pMax, 2)}</text>
        <path d={g.venta} className="l24-venta" />
        <path d={g.compra} className="l24-compra" />

        <text x={PADL - 6} y={BANDAS[1].y + BANDAS[1].h} className="l24-eje" textAnchor="end">0</text>
        <text x={PADL - 6} y={BANDAS[1].y + 22} className="l24-eje" textAnchor="end">{Math.round(g.kMax)}</text>
        <path d={g.fv} className="l24-fv" />
        <path d={g.imp} className="l24-imp" />
        <path d={g.consumo} className="l24-consumo" />

        <text x={PADL - 6} y={BANDAS[2].y + 10} className="l24-eje" textAnchor="end">100 %</text>
        <text x={PADL - 6} y={BANDAS[2].y + BANDAS[2].h} className="l24-eje" textAnchor="end">0 %</text>
        <path d={g.socOtra} className="l24-soc-otra" />
        <path d={g.soc} className="l24-soc" />

        {BANDAS.map((b) => <text key={b.id} x={PADL + 6} y={b.y + 13} className="l24-banda">{b.t}</text>)}
        <line x1={cx} x2={cx} y1={2} y2={H - 16} className="l24-cursor" />
        <circle cx={cx} cy={g.yS(dia[lin].soc[i])} r={5} className="l24-punto" />
        <circle cx={cx} cy={g.yP(dia.precio_compra_eur_kwh[i])} r={4} className="l24-punto l24-punto-p" />
        <rect x={cx - 24} y={H - 17} width={48} height={16} rx={8} className="l24-asa" />
        <text x={cx} y={H - 5} className="l24-asa-t" textAnchor="middle">{dia.hora_local[i]}</text>
      </svg>
      <ul className="l24-ley" aria-label="Leyenda">
        <li><i className="k-compra" />Precio al comprar (energía + peajes)</li>
        <li><i className="k-venta" />Precio al vender lo que sobra</li>
        <li><i className="k-fv" />Producción de las placas</li>
        <li><i className="k-consumo" />Consumo total</li>
        <li><i className="k-imp" />Comprado a la red</li>
        <li><i className="k-soc" />Batería, {lin === 'D' ? 'con Marea' : 'con la regla simple'}</li>
        <li><i className="k-soc-otra" />Batería, {lin === 'D' ? 'con la regla simple' : 'con Marea'} (para comparar)</li>
      </ul>
    </div>
  );
}
