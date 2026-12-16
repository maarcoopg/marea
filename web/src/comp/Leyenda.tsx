import {useT} from '../i18n';

/** Leyenda de la escena: qué significan los cables y qué muestra cada equipo. */
export function Leyenda() {
  const {leyenda: t} = useT();
  return (
    <div className="leyenda">
      <div>
        <h3 className="leyenda-t">{t.cables}</h3>
        <ul className="leyenda-l">
          <li><i className="cab cab-fv" />{t.fv}</li>
          <li><i className="cab cab-bat" />{t.bat}</li>
          <li><i className="cab cab-red" />{t.red}</li>
          <li><i className="cab cab-off" />{t.off}</li>
          <li><i className="cab cab-pulso" />{t.pulso}</li>
        </ul>
        <p className="leyenda-n">{t.mezcla}</p>
      </div>
      <div>
        <h3 className="leyenda-t">{t.equipos}</h3>
        <ul className="leyenda-l leyenda-eq">
          <li>{t.eqBat()}</li>
          <li>{t.eqFv()}</li>
          <li>{t.eqFrio()}</li>
          <li>{t.eqVe()}</li>
        </ul>
      </div>
    </div>
  );
}
