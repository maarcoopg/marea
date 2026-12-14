import {useEffect, useRef, useState} from 'react';
import type {Ancla, EstadoNave, Nave} from '../escena/Nave';
import {reducido} from '../lib/datos';
import {num} from '../lib/formato';

type Etiq = {id: string; titulo: string; valor: string; tono?: 'fv' | 'red' | 'bat' | 'frio' | 've' | 'nave'};

/** Lienzo WebGL (carga perezosa de three) con etiquetas HTML ancladas a la escena. */
export function Escenario({estado, etiquetas}: {estado: EstadoNave | null; etiquetas: Etiq[]}) {
  const caja = useRef<HTMLDivElement>(null);
  const nave = useRef<Nave | null>(null);
  const ultimo = useRef(estado);
  ultimo.current = estado;
  const [anclas, setAnclas] = useState<Ancla[]>([]);
  const [falla, setFalla] = useState(false);
  const [lista, setLista] = useState(false);

  useEffect(() => {
    let vivo = true;
    import('../escena/Nave').then(({Nave}) => {
      if (!vivo || !caja.current) return;
      try {
        nave.current = new Nave(caja.current, {movil: matchMedia('(max-width: 760px)').matches, reducido: reducido(), onAnclas: setAnclas});
        if (ultimo.current) nave.current.set(ultimo.current);
        setLista(true);
      } catch { setFalla(true); }
    }, () => setFalla(true));
    return () => { vivo = false; nave.current?.destruir(); nave.current = null; };
  }, []);

  useEffect(() => { if (estado) nave.current?.set(estado); }, [estado]);

  const pos = new Map(anclas.map((a) => [a.id, a]));
  return (
    <div className={`escena${lista ? ' lista' : ''}`}>
      <div ref={caja} className="escena-lienzo" />
      {falla && <p className="escena-falla">Este navegador no puede dibujar la escena 3D (WebGL). Las cifras y la línea de tiempo siguen disponibles.</p>}
      <div className="escena-etiquetas" aria-hidden="true">
        {etiquetas.map((e) => {
          const a = pos.get(e.id);
          if (!a) return null;
          const ancho = caja.current?.clientWidth ?? 1000;
          const x = Math.max(8, Math.min(a.x, ancho - (ancho < 500 ? 118 : 150)));
          return (
            <div key={e.id} className={`etq etq-${e.tono ?? 'nave'}`} style={{transform: `translate3d(${x}px, ${a.y}px, 0)`}}>
              <span className="etq-t">{e.titulo}</span>
              <span className="etq-v">{e.valor}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export const kw = (x: number) => `${num(x, x >= 10 ? 0 : 1)} kW`;
