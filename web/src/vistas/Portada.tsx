import {useEffect, useMemo, useRef, useState} from 'react';
import {Escenario, kw} from '../comp/Escenario';
import {Linea24} from '../comp/Linea24';
import {Cifra, Conclusion, Etiqueta, Lectura} from '../comp/ui';
import {Ayuda} from '../comp/Ayuda';
import {Guia, useGuia} from '../comp/Guia';
import {Leyenda} from '../comp/Leyenda';
import type {EstadoNave} from '../escena/Nave';
import {REPO, reducido, useDatos, useVivo, type Dia, type Escalones, type ExamenRes, type IndiceDias, type Laboratorio} from '../lib/datos';
import {diaSemana, eur, fecha, hashCorto, llano, num, pct} from '../lib/formato';
import {Enlace} from '../lib/ruta';

const it = (a: number[], x: number) => {
  const i = Math.floor(x), r = x - i;
  return i + 1 < a.length ? a[i] + (a[i + 1] - a[i]) * r : a[a.length - 1];
};
const diaAnio = (iso: string) => {
  const d = new Date(iso + 'T12:00:00');
  return Math.round((d.getTime() - new Date(d.getFullYear(), 0, 0).getTime()) / 864e5);
};
/** Furgonetas fuera de 07:00 a 17:45 en laborables (lunes a viernes); en casa el resto. */
const enCasa = (iso: string, hora: number) => {
  const sd = new Date(iso + 'T12:00:00').getDay();
  if (sd === 0 || sd === 6) return true;
  return hora < 6.9 || hora >= 17.75;
};

const laborable = (iso: string) => { const d = new Date(iso + 'T12:00:00').getDay(); return d > 0 && d < 6; };
/**
 * Progreso de la carga de una furgoneta en su sesión nocturna (0 a 1). La sesión va de la
 * llegada (17:45) a la salida (07:00); para la madrugada se usa la tarde del mismo día como
 * aproximación de la anterior. Fines de semana: progreso acumulado del día. Ilustrativo.
 */
function progresoSesion(e: number[], x: number, lab: boolean) {
  const i = Math.floor(x), corte = 71; // 17:45
  const suma = (a: number, b: number) => e.slice(a, b).reduce((s, v) => s + v, 0);
  if (!lab) { const tot = suma(0, e.length); return tot < 0.05 ? 1 : suma(0, i + 1) / tot; }
  const tarde = suma(corte, e.length), manana = suma(0, 28), tot = tarde + manana;
  if (tot < 0.05) return 1;
  if (i < 28) return (tarde + suma(0, i + 1)) / tot;
  if (i >= corte) return suma(corte, i + 1) / tot;
  return 1;
}

export function Portada() {
  const indice = useDatos<IndiceDias>('/data/dias.json');
  const [elegido, setElegido] = useState('2025-04-15');
  const dia = useDatos<Dia>(`/data/dias/${elegido}.json`).d;
  const [idx, setIdx] = useState(52);
  const [linea, setLinea] = useState<'D' | 'Cstar'>('D');
  const [play, setPlay] = useState(() => !reducido());
  const arrastra = useRef(false);

  useEffect(() => {
    if (!play || !dia) return;
    let raf = 0, t0 = performance.now();
    const paso = (t: number) => {
      const dt = Math.min(0.1, (t - t0) / 1000); t0 = t;
      if (!arrastra.current) setIdx((v) => (v + dt * 3.2) % dia.cuartos);
      raf = requestAnimationFrame(paso);
    };
    raf = requestAnimationFrame(paso);
    return () => cancelAnimationFrame(raf);
  }, [play, dia]);

  // Energía por furgoneta y cuarto (la k-ésima recibe lo que pasa de 11 kW x k)
  const veK = useMemo(() => {
    if (!dia) return null;
    const L = dia[linea];
    return [0, 1, 2].map((k) => L.ve_kw.map((v) => Math.max(0, Math.min(11, v - 11 * k)) * 0.25));
  }, [dia, linea]);

  const estado = useMemo<EstadoNave | null>(() => {
    if (!dia || !veK) return null;
    const L = dia[linea], x = Math.min(idx, dia.cuartos - 1.001);
    const ve = it(L.ve_kw, x);
    const hora = x / 4;
    const casa = enCasa(dia.dia, hora);
    return {
      hora, soc: it(L.soc, x), diaAnio: diaAnio(dia.dia),
      furgonetas: [casa, casa, casa],
      cargaVe: veK.map((e) => progresoSesion(e, x, laborable(dia.dia))) as [number, number, number],
      tFrio: it(L.t_frio, x),
      fvRel: it(dia.fv_kw, x) / 80,
      flujos: {
        fv: it(L.fv_usada_kw, x), imp: it(L.imp_kw, x), exp: it(L.exp_kw, x),
        carga: it(L.carga_kw, x), descarga: it(L.descarga_kw, x),
        nave: it(dia.base_kw, x), frio: it(L.frio_kw, x),
        ve: [0, 1, 2].map((k) => Math.max(0, Math.min(11, ve - 11 * k))) as [number, number, number],
      },
    };
  }, [dia, linea, idx, veK]);

  const i = dia ? Math.min(Math.floor(idx), dia.cuartos - 1) : 0;
  const L = dia?.[linea];
  const etiquetas = dia && L ? [
    {id: 'fv', titulo: 'Placas solares', valor: kw(dia.fv_kw[i]), tono: 'fv' as const},
    {id: 'bateria', titulo: 'Batería', valor: `${Math.round(L.soc[i] * 100)} % · ${L.carga_kw[i] > 0.5 ? `carga ${kw(L.carga_kw[i])}` : L.descarga_kw[i] > 0.5 ? `entrega ${kw(L.descarga_kw[i])}` : 'en reposo'}`, tono: 'bat' as const},
    {id: 'frio', titulo: 'Cámara de frío', valor: `${kw(L.frio_kw[i])} · ${num(L.t_frio[i], 1)} °C`, tono: 'frio' as const},
    {id: 've', titulo: '3 furgonetas', valor: L.ve_kw[i] > 0.2 ? `cargan ${kw(L.ve_kw[i])}` : enCasa(dia.dia, i / 4) ? 'aparcadas' : 'en ruta', tono: 've' as const},
    {id: 'red', titulo: 'Red eléctrica', valor: L.exp_kw[i] > L.imp_kw[i] ? `vende ${kw(L.exp_kw[i])}` : `compra ${kw(L.imp_kw[i])}`, tono: 'red' as const},
  ] : [];

  const reg = dia?.coste_registrado_eur;
  const comp = dia?.comparador_dia as 'C' | 'C2' | undefined;
  const lectura = useMemo(() => {
    if (!dia) return null;
    const pc = dia.precio_compra_eur_kwh, s = dia.D.soc;
    const am = (a: number[], f: (x: number, y: number) => boolean) => a.reduce((b, v, k) => (f(v, a[b]) ? k : b), 0);
    const iMin = am(pc, (x, y) => x < y), iMax = am(pc, (x, y) => x > y), iSoc = am(s, (x, y) => x > y);
    return {hMin: dia.hora_local[iMin], hMax: dia.hora_local[iMax], pMin: pc[iMin], pMax: pc[iMax], hSoc: dia.hora_local[iSoc], soc: s[iSoc]};
  }, [dia]);
  const [guia, setGuia] = useGuia();

  return (
    <>
      <section className="heroe" aria-labelledby="t-heroe">
        <Etiqueta>Proyecto de portfolio · cliente hipotético y simulado</Etiqueta>
        <h1 id="t-heroe">Una batería que decide sola, con un día de antelación, cuándo cargar y cuándo gastar.</h1>
        <p className="entradilla">
          Marea planifica la energía de una nave industrial inventada en Zaragoza. Funciona con precios de la luz
          y tiempo reales; el consumo, la nave y sus equipos son simulados.
        </p>
        <Claves />
      </section>

      <section className="reproductor" aria-labelledby="t-rep">
        <div className="rep-cab">
          <div>
            <h2 id="t-rep">Un día en la nave, cuarto de hora a cuarto de hora</h2>
            <Lectura titulo="Qué ves aquí">
              La nave reproduce un día real de precios y tiempo. Elige el día y quién gobierna la batería; pulsa ▶ o
              arrastra la línea de tiempo de abajo. Los cables muestran por dónde pasa la energía en cada momento.
            </Lectura>
          </div>
          {!guia && <button type="button" className="boton boton-sec" onClick={() => setGuia(true)}>Cómo leer la nave</button>}
        </div>
        {guia && <Guia onCierra={() => setGuia(false)} />}

        <div className="rep-barra">
          <div className="control">
            <span className="control-t" id="t-dia">Día de ejemplo <small>(y lo que ahorra Marea ese día)</small></span>
            <div className="segmentos" role="radiogroup" aria-labelledby="t-dia">
              {indice.d?.dias.map((d) => (
                <button key={d.dia} role="radio" aria-checked={d.dia === elegido} className={d.dia === elegido ? 'activo' : ''} onClick={() => setElegido(d.dia)} title={llano(d.titulo)}>
                  <span className="seg-f">{fechaCorta(d.dia)}</span>
                  <span className={`seg-v ${d.ahorro_D_eur < 0 ? 'neg' : ''}`}>{d.ahorro_D_eur >= 0 ? '+' : ''}{num(d.ahorro_D_eur, 2)} €</span>
                </button>
              ))}
            </div>
          </div>
          <div className="control">
            <span className="control-t" id="t-lin">Quién gobierna la batería</span>
            <div className="segmentos seg-lin" role="radiogroup" aria-labelledby="t-lin">
              <button role="radio" aria-checked={linea === 'D'} className={linea === 'D' ? 'activo' : ''} onClick={() => setLinea('D')}>Con Marea</button>
              <button role="radio" aria-checked={linea === 'Cstar'} className={linea === 'Cstar' ? 'activo' : ''} onClick={() => setLinea('Cstar')}>Regla simple</button>
            </div>
            <span className="control-n">Con Marea = optimizador «D» <Ayuda t="marea" /> · Regla simple = «C*» <Ayuda t="regla" /></span>
          </div>
        </div>

        <div className="rep-escena">
          <Escenario estado={estado} etiquetas={etiquetas} />
          {dia && L && (
            <div className="rep-hora" aria-live="off">
              <span className="rep-hh">{dia.hora_local[i]}</span>
              <span className="rep-fecha">{diaSemana(dia.dia)}, {fecha(dia.dia)}</span>
              <span className="rep-precio">Luz a {num(dia.precio_compra_eur_kwh[i], 3)} €/kWh</span>
              <span className={`rep-quien ${linea === 'D' ? 'q-d' : 'q-c'}`}>{linea === 'D' ? 'Con Marea' : 'Regla simple'}</span>
            </div>
          )}
          <button className="rep-play" onClick={() => setPlay((p) => !p)} aria-pressed={play} aria-label={play ? 'Pausar la reproducción del día' : 'Reproducir el día'}>
            {play ? <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="2" width="3.5" height="12" rx="1" /><rect x="9.5" y="2" width="3.5" height="12" rx="1" /></svg>
              : <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l10-5.5z" /></svg>}
          </button>
        </div>
        <Leyenda />

        <div className="l24-cab">
          <h3>Las 24 horas del día en tres franjas</h3>
          <p>Arriba, el precio de la luz; en medio, lo que producen las placas y lo que consume la nave; abajo, cuánto
            está llena la batería <Ayuda t="soc" />. La línea vertical es la hora que ves en la nave: arrástrala o usa las flechas del teclado.</p>
        </div>
        {dia ? (
          <Linea24
            dia={dia} idx={idx} linea={linea}
            onIdx={(v) => { arrastra.current = true; setIdx(v); }}
            onSuelta={() => { arrastra.current = false; }}
          />
        ) : <div className="l24 cargando" aria-busy="true" />}

        {dia && reg && comp && lectura && (
          <div className="rep-pie">
            <Conclusion>
              <b>{llano(dia.titulo)}.</b> La luz es más barata a las {lectura.hMin} ({num(lectura.pMin, 3)} €/kWh) y más cara a las {lectura.hMax} ({num(lectura.pMax, 3)} €/kWh).
              Con Marea, la batería llega a su máximo ({Math.round(lectura.soc * 100)} %) a las {lectura.hSoc}.
            </Conclusion>
            <dl className="costes">
              <div className="c-d"><dt>Con Marea</dt><dd>{eur(reg.D)}</dd></div>
              <div><dt>Regla simple</dt><dd>{eur(reg[comp])}</dd></div>
              <div><dt>Sin batería</dt><dd>{eur(reg.B)}</dd></div>
              <div className={reg[comp] - reg.D >= 0 ? 'c-ok' : 'c-mal'}>
                <dt>{reg[comp] - reg.D >= 0 ? 'Ahorro con Marea' : 'Marea pierde'}</dt>
                <dd>{eur(Math.abs(reg[comp] - reg.D))}</dd>
              </div>
            </dl>
            <p className="nota">Coste de la energía de ese día, sin impuestos ni término de potencia. {reg[comp] - reg.D < 0 ? 'También se muestran los días en que Marea pierde. ' : ''}{dia.nota} Versión del modelo: {dia.campeon}.</p>
          </div>
        )}
      </section>

      <Resumen />
      <Hoy />
    </>
  );
}

/** Las tres ideas que hay que entender en diez segundos. */
function Claves() {
  const esc = useDatos<Escalones>('/data/escalones.json').d;
  const t = esc?.periodos.total;
  const x = useDatos<ExamenRes>('/data/examen.json').d;
  return (
    <ol className="claves">
      <li>
        <span className="clave-n">1 · Qué es</span>
        <p className="clave-t">Una nave con placas solares, batería, cámara de frío y 3 furgonetas eléctricas</p>
        <p className="clave-d">90 kWp <Ayuda t="kwp" /> de placas y 215 kWh de batería <Ayuda t="kw" />. La nave es hipotética; los precios y el tiempo, reales.</p>
      </li>
      <li>
        <span className="clave-n">2 · Qué decide Marea</span>
        <p className="clave-t">Cuándo cargar y gastar la batería y cuándo mover el frío y la carga de las furgonetas</p>
        <p className="clave-d">Lo decide a las 14:00 del día anterior, con los precios de mañana ya publicados y la previsión del tiempo.</p>
      </li>
      <li className="clave-cifra">
        <span className="clave-n">3 · Cuánto ahorra</span>
        {t && x ? (
          <>
            <p className="clave-v">{eur(x.ahorro_D_vs_Cstar_eur_dia)} <span>al día</span></p>
            <p className="clave-d">
              frente a la mejor regla simple de instalador <Ayuda t="regla" />: un {pct(x.ahorro_D_vs_Cstar_eur_dia / x.coste_eur_dia['C*'], 0)} menos
              en el coste de la energía. Es el resultado del <Enlace href="/examen-final">examen final de 2026</Enlace>, con cliente simulado. En las pruebas de 2024 y 2025 eran {eur(t.ahorro_D_eur_dia)}.
            </p>
          </>
        ) : <p className="clave-v cargando-txt">…</p>}
      </li>
    </ol>
  );
}

const fechaCorta = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('es-ES', {day: 'numeric', month: 'short', year: '2-digit'});

function Resumen() {
  const esc = useDatos<Escalones>('/data/escalones.json').d;
  const lab = useDatos<Laboratorio>('/data/laboratorio.json').d;
  if (!esc || !lab) return <section className="bloque cargando" aria-busy="true" />;
  const t = esc.periodos.total;
  return (
    <section className="bloque" aria-labelledby="t-res">
      <div className="bloque-cab">
        <h2 id="t-res">En las pruebas de 2024 y 2025, {t.dias} días simulados, Marea ahorra {eur(t.ahorro_D_eur_dia)} al día frente a la mejor regla simple</h2>
        <Lectura>
          Media del 7/3/2024 al 31/12/2025, el periodo en el que se ha desarrollado el modelo <Ayuda t="desarrollo" />.
          Es un resultado exploratorio. Después vino el <Enlace href="/examen-final">examen final con datos de 2026</Enlace>, que aprobó, y falta el periodo <Enlace href="/en-vivo">en vivo</Enlace>, desde enero de 2027.
        </Lectura>
      </div>
      <div className="cifras">
        <Cifra valor={eur(t.ahorro_D_eur_dia)} pie="ahorro medio por día frente a la regla simple" tono="bat" />
        <Cifra valor={pct(t.fraccion_D_sobre_E, 0)} pie={<>del ahorro máximo teórico <Ayuda t="oraculo" />, solo como techo de referencia</>} />
        <Cifra valor={String(lab.n_global)} pie={<>ideas probadas en total, también las que fallaron <Ayuda t="n" /></>} />
        <Cifra valor={`${lab.aperturas_caja} de 1`} pie={<>veces abierta la «caja fuerte» de 2026 <Ayuda t="caja" /></>} />
      </div>
      <p className="mas"><Enlace href="/cuanto-aporta">De dónde sale el ahorro, pieza a pieza</Enlace><Enlace href="/laboratorio">Las {lab.n_global} ideas probadas</Enlace><Enlace href="/como-se-evalua">Cómo se evita hacer trampa</Enlace></p>
    </section>
  );
}

function Hoy() {
  const v = useVivo();
  if (v.error) return null;
  if (!v.d) return <section className="bloque cargando" aria-busy="true" />;
  const {vivo, sellos, resultados, ensayo} = v.d;
  if (ensayo) return null; // hasta que empiece el vivo no hay nada que enseñar
  const ult = [...sellos].reverse().find((s) => s.tipo === 'sello');
  const dia = ult?.dia;
  const delDia = resultados.filter((r) => r.dia === dia);
  const nombre = (ver: string) => ver === 'C' ? 'Regla por tramos horarios (C)' : ver === 'C2' ? 'Regla con los precios de mañana (C2)' : `Marea, versión ${ver}`;
  return (
    <section className="bloque hoy" aria-labelledby="t-hoy">
      <div className="bloque-cab">
        <h2 id="t-hoy">El último plan sellado</h2>
        <Lectura>
          Cada día, el plan de Marea se «sella» <Ayuda t="sello" /> antes de que empiece el día: así no se puede retocar
          después de ver el resultado. A la izquierda, la ficha del sello; a la derecha, lo que costó el día con cada estrategia.
        </Lectura>
      </div>
      {ult ? (
        <div className="hoy-rej">
          <dl className="ficha">
            <div><dt>Día planificado</dt><dd>{fecha(ult.dia!)}</dd></div>
            <div><dt>Versión</dt><dd>{ult.version}</dd></div>
            <div><dt>Sellado (UTC)</dt><dd className="mono">{ult.ts_utc.replace('T', ' ').replace('Z', '')}</dd></div>
            <div><dt>A tiempo</dt><dd>{ult.a_tiempo ? 'Sí, antes del corte' : 'No: se aplicó la regla de respaldo (C)'}</dd></div>
            <div><dt>Huella del plan</dt><dd className="mono" title={ult.plan_sha256}>{hashCorto(ult.plan_sha256)}</dd></div>
            <div><dt>Commit</dt><dd className="mono">{ult.commit_version ? <a href={`${REPO}/commit/${ult.commit_version}`}>{ult.commit_version.slice(0, 10)}</a> : '—'}</dd></div>
          </dl>
          <div>
            <h3 className="mini">Coste de ese día con cada estrategia</h3>
            <table className="tabla">
              <thead><tr><th scope="col">Estrategia</th><th scope="col">Aplicado</th><th scope="col" className="n">Coste</th></tr></thead>
              <tbody>
                {delDia.map((r) => (
                  <tr key={r.version}><td>{nombre(r.version)}</td><td>{r.aplicado}</td><td className="n">{eur(r.coste)}</td></tr>
                ))}
              </tbody>
            </table>
            <p className="nota">{vivo.aviso} <Enlace href="/en-vivo">Historial completo</Enlace></p>
          </div>
        </div>
      ) : <p>Aún no hay planes sellados.</p>}
    </section>
  );
}
