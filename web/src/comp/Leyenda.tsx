/** Leyenda de la escena: qué significan los cables y qué muestra cada equipo. */
export function Leyenda() {
  return (
    <div className="leyenda">
      <div>
        <h3 className="leyenda-t">Cables: de dónde viene la energía</h3>
        <ul className="leyenda-l">
          <li><i className="cab cab-fv" />Ámbar: de las placas</li>
          <li><i className="cab cab-bat" />Verde azulado: de la batería</li>
          <li><i className="cab cab-red" />Coral: comprada a la red</li>
          <li><i className="cab cab-off" />Gris: sin corriente</li>
          <li><i className="cab cab-pulso" />Pulsos: sentido del flujo · más grueso = más kW</li>
        </ul>
        <p className="leyenda-n">Los cables hacia la nave, el frío y las furgonetas mezclan los colores según la procedencia de ese instante.</p>
      </div>
      <div>
        <h3 className="leyenda-t">Equipos: su estado, a la vista</h3>
        <ul className="leyenda-l leyenda-eq">
          <li><b>Batería</b> el nivel verde sube y baja con la carga</li>
          <li><b>Placas</b> brillan más cuanto más producen</li>
          <li><b>Cámara de frío</b> ventiladores según potencia; se tiñe si se templa</li>
          <li><b>Furgonetas</b> barra de carga sobre cada una; se van de 7:00 a 17:45 los laborables</li>
        </ul>
      </div>
    </div>
  );
}
