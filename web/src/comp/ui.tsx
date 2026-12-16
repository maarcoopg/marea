import type {ReactNode} from 'react';
import {useT} from '../i18n';

export const Etiqueta = ({children}: {children: ReactNode}) => <p className="etiqueta">{children}</p>;

export function Cifra({valor, pie, tono}: {valor: string; pie: ReactNode; tono?: 'bat' | 'fv' | 'red'}) {
  return (
    <div className={`cifra${tono ? ` t-${tono}` : ''}`}>
      <span className="cifra-v">{valor}</span>
      <span className="cifra-p">{pie}</span>
    </div>
  );
}

export function Aviso({children, tono = 'info'}: {children: ReactNode; tono?: 'info' | 'ensayo' | 'pendiente'}) {
  return <div className={`aviso aviso-${tono}`} role="note">{children}</div>;
}

export function Cabecera({titulo, children, etiqueta}: {titulo: string; children?: ReactNode; etiqueta?: string}) {
  return (
    <header className="vista-cab">
      {etiqueta && <Etiqueta>{etiqueta}</Etiqueta>}
      <h1>{titulo}</h1>
      {children && <div className="entradilla">{children}</div>}
    </header>
  );
}

/** Caja «Qué ves aquí / cómo leerlo» al principio de cada sección. */
export function Lectura({children, titulo}: {children: ReactNode; titulo?: string}) {
  const {comun} = useT();
  return (
    <div className="lectura">
      <span className="lectura-t">{titulo ?? comun.comoLeerlo}</span>
      <p>{children}</p>
    </div>
  );
}

/** Frase de conclusión de una gráfica. */
export const Conclusion = ({children}: {children: ReactNode}) => <p className="conclusion"><span aria-hidden="true">→ </span>{children}</p>;

/** Cartel para una sección que aún no tiene datos. */
export function EnObras({children, cuando}: {children: ReactNode; cuando: string}) {
  const {comun} = useT();
  return (
    <section className="obras" aria-labelledby="t-obras">
      <span className="obras-franja" aria-hidden="true" />
      <h2 id="t-obras">{comun.estamosTrabajando}</h2>
      <p>{children}</p>
      <p className="obras-cuando">{cuando}</p>
    </section>
  );
}
