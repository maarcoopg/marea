import {useState} from 'react';
import {Enlace} from '../lib/ruta';

const CLAVE = 'marea-guia-cerrada';
const leida = () => { try { return localStorage.getItem(CLAVE) === '1'; } catch { return false; } };
export const useGuia = () => useState(() => !leida());

const PASOS = [
  {t: 'Pulsa ▶ o arrastra la hora', d: 'La nave reproduce un día entero; la línea de tiempo de debajo marca la hora.'},
  {t: 'Sigue los cables', d: 'Ámbar: energía de las placas. Verde azulado: de la batería. Coral: de la red. Los pulsos marcan el sentido.'},
  {t: 'Compara con la regla', d: 'Cambia entre «Con Marea» y «Regla simple» y mira el coste del día al final.'},
  {t: 'Pulsa «?» si dudas', d: 'Cada término técnico tiene su explicación en una frase.'},
];

/** «Cómo leer esta página»: cuatro pasos para quien llega sin contexto. Al cerrarla no vuelve a salir. */
export function Guia({onCierra}: {onCierra: () => void}) {
  const cierra = () => {
    try { localStorage.setItem(CLAVE, '1'); } catch { /* sin almacenamiento: se cierra solo en esta visita */ }
    onCierra();
  };
  return (
    <section className="guia" aria-labelledby="t-guia">
      <header>
        <h2 id="t-guia">Cómo leer la nave en 20 segundos</h2>
        <button type="button" className="guia-x" onClick={cierra} aria-label="Cerrar la guía">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3.5l9 9m0-9l-9 9" /></svg>
        </button>
      </header>
      <ol>
        {PASOS.map((p) => <li key={p.t}><b>{p.t}</b><span>{p.d}</span></li>)}
      </ol>
      <p className="guia-pie">
        <Enlace href="/como-se-evalua">Cómo se evita hacer trampa</Enlace>
        <button type="button" className="boton" onClick={cierra}>Entendido</button>
      </p>
    </section>
  );
}
