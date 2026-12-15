import {Cabecera, Cifra, EnObras} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {Enlace} from '../lib/ruta';

/** Examen de 2026 (la «caja fuerte»): reglas fijadas antes de abrir. Aún sin resultado. */
export function Examen() {
  return (
    <article className="vista">
      <Cabecera titulo="Examen final" etiqueta="Año 2026 · una sola oportunidad">
        <p>Marea se ha diseñado con datos de 2024 y 2025. Para saber si funciona con días que no se usaron para ajustarla, los de 2026 se guardaron aparte <Ayuda t="caja" />. Se examina una sola vez y la nota se publica aquí, sea buena o mala.</p>
      </Cabecera>

      <EnObras cuando="Datos completos. Falta abrir el examen.">
        El examen todavía no se ha hecho, así que no hay nota que enseñar. En cuanto se abra, aquí aparecerá cuánto ahorró o perdió Marea en 2026.
      </EnObras>

      <div className="cifras">
        <Cifra valor="343" pie="días de examen, del 1 de enero al 9 de diciembre de 2026" />
        <Cifra valor="0 de 1" pie="veces abierto: solo hay un intento" />
        <Cifra valor="1" pie="modelo examinado, congelado antes de empezar" />
        <Cifra valor="2" pie={<>reglas simples a batir; cuenta la mejor de las dos <Ayuda t="regla" /></>} />
      </div>

      <section className="bloque" aria-labelledby="t-nota">
        <h2 id="t-nota">Cómo se pondrá la nota</h2>
        <ol className="reglas">
          <li><h3>La cifra que cuenta</h3><p>Los euros por día que Marea ahorra, de media, frente a la mejor regla simple en todo el periodo.</p></li>
          <li><h3>Aprueba</h3><p>Solo si el ahorro sigue siendo mayor que cero al descontar el efecto de la suerte, con bloques de 7 y de 14 días <Ayuda t="bootstrap" />.</p></li>
          <li><h3>No aprueba</h3><p>Si no supera esa prueba, se publica igual, como resultado no concluyente o negativo.</p></li>
        </ol>
        <p className="nota">Cambio declarado el 15 de diciembre de 2026, antes de abrir y sin haber visto ningún resultado: el examen termina el 9 de diciembre y no el 13, porque la meteorología observada de los últimos días aún no estaba publicada.</p>
        <p className="mas"><Enlace href="/como-se-evalua">Ver el método completo</Enlace><Enlace href="/cuanto-aporta">Ver los resultados de 2024 y 2025</Enlace></p>
      </section>
    </article>
  );
}
