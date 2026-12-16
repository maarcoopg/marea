import {useState} from 'react';
import {useT} from '../i18n';
import {Enlace} from '../lib/ruta';

const CLAVE = 'marea-guia-cerrada';
const leida = () => { try { return localStorage.getItem(CLAVE) === '1'; } catch { return false; } };
export const useGuia = () => useState(() => !leida());

/** «Cómo leer esta página»: cuatro pasos para quien llega sin contexto. Al cerrarla no vuelve a salir. */
export function Guia({onCierra}: {onCierra: () => void}) {
  const {guia: t} = useT();
  const cierra = () => {
    try { localStorage.setItem(CLAVE, '1'); } catch { /* sin almacenamiento: se cierra solo en esta visita */ }
    onCierra();
  };
  return (
    <section className="guia" aria-labelledby="t-guia">
      <header>
        <h2 id="t-guia">{t.titulo}</h2>
        <button type="button" className="guia-x" onClick={cierra} aria-label={t.cerrar}>
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3.5l9 9m0-9l-9 9" /></svg>
        </button>
      </header>
      <ol>
        {t.pasos.map((p) => <li key={p.t}><b>{p.t}</b><span>{p.d}</span></li>)}
      </ol>
      <p className="guia-pie">
        <Enlace href="/como-se-evalua">{t.trampa}</Enlace>
        <button type="button" className="boton" onClick={cierra}>{t.entendido}</button>
      </p>
    </section>
  );
}
