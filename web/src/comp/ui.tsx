import type {ReactNode} from 'react';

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
