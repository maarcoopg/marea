import {useEffect, useMemo, useRef, useState} from 'react';
import {Escenario, kw} from '../comp/Escenario';
import {Linea24} from '../comp/Linea24';
import {Cifra, Conclusion, Etiqueta, Lectura} from '../comp/ui';
import {Guia, useGuia} from '../comp/Guia';
import {Leyenda} from '../comp/Leyenda';
import type {EstadoNave} from '../escena/Nave';
import {REPO, reducido, useDatos, useVivo, type Dia, type Escalones, type ExamenRes, type IndiceDias, type Laboratorio} from '../lib/datos';
import {useT} from '../i18n';
import {dato, tituloDia} from '../i18n/datos';
import {diaSemana, eur, eurPor, eurSigno, fecha, fechaCortaAnio, hashCorto, num, pct, porciento} from '../lib/formato';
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
  const {portada: t, escena: e, comun} = useT();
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
    {id: 'fv', titulo: e.placas, valor: kw(dia.fv_kw[i]), tono: 'fv' as const},
    {id: 'bateria', titulo: e.bateria, valor: `${porciento(Math.round(L.soc[i] * 100))} · ${L.carga_kw[i] > 0.5 ? e.carga(kw(L.carga_kw[i])) : L.descarga_kw[i] > 0.5 ? e.entrega(kw(L.descarga_kw[i])) : e.reposo}`, tono: 'bat' as const},
    {id: 'frio', titulo: e.frio, valor: `${kw(L.frio_kw[i])} · ${num(L.t_frio[i], 1)} °C`, tono: 'frio' as const},
    {id: 've', titulo: e.furgonetas, valor: L.ve_kw[i] > 0.2 ? e.cargan(kw(L.ve_kw[i])) : enCasa(dia.dia, i / 4) ? e.aparcadas : e.enRuta, tono: 've' as const},
    {id: 'red', titulo: e.red, valor: L.exp_kw[i] > L.imp_kw[i] ? e.vende(kw(L.exp_kw[i])) : e.compra(kw(L.imp_kw[i])), tono: 'red' as const},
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
        <Etiqueta>{t.etiqueta}</Etiqueta>
        <h1 id="t-heroe">{t.titulo}</h1>
        <p className="entradilla">{t.entradilla}</p>
        <Claves />
      </section>

      <section className="reproductor" aria-labelledby="t-rep">
        <div className="rep-cab">
          <div>
            <h2 id="t-rep">{t.unDia}</h2>
            <Lectura titulo={t.queVes}>{t.queVesTexto}</Lectura>
          </div>
          {!guia && <button type="button" className="boton boton-sec" onClick={() => setGuia(true)}>{t.comoLeer}</button>}
        </div>
        {guia && <Guia onCierra={() => setGuia(false)} />}

        <div className="rep-barra">
          <div className="control">
            <span className="control-t" id="t-dia">{t.diaEjemplo()}</span>
            <div className="segmentos" role="radiogroup" aria-labelledby="t-dia">
              {indice.d?.dias.map((d) => (
                <button key={d.dia} role="radio" aria-checked={d.dia === elegido} className={d.dia === elegido ? 'activo' : ''} onClick={() => setElegido(d.dia)} title={tituloDia(d.titulo)}>
                  <span className="seg-f">{fechaCortaAnio(d.dia)}</span>
                  <span className={`seg-v ${d.ahorro_D_eur < 0 ? 'neg' : ''}`}>{eurSigno(d.ahorro_D_eur)}</span>
                </button>
              ))}
            </div>
          </div>
          <div className="control">
            <span className="control-t" id="t-lin">{t.quien}</span>
            <div className="segmentos seg-lin" role="radiogroup" aria-labelledby="t-lin">
              <button role="radio" aria-checked={linea === 'D'} className={linea === 'D' ? 'activo' : ''} onClick={() => setLinea('D')}>{comun.conMarea}</button>
              <button role="radio" aria-checked={linea === 'Cstar'} className={linea === 'Cstar' ? 'activo' : ''} onClick={() => setLinea('Cstar')}>{comun.regla}</button>
            </div>
            <span className="control-n">{t.quienNota()}</span>
          </div>
        </div>

        <div className="rep-escena">
          <Escenario estado={estado} etiquetas={etiquetas} />
          {dia && L && (
            <div className="rep-hora" aria-live="off">
              <span className="rep-hh">{dia.hora_local[i]}</span>
              <span className="rep-fecha">{diaSemana(dia.dia)}, {fecha(dia.dia)}</span>
              <span className="rep-precio">{t.luzA(eurPor(dia.precio_compra_eur_kwh[i], 'kWh', 3))}</span>
              <span className={`rep-quien ${linea === 'D' ? 'q-d' : 'q-c'}`}>{linea === 'D' ? comun.conMarea : comun.regla}</span>
            </div>
          )}
          <button className="rep-play" onClick={() => setPlay((p) => !p)} aria-pressed={play} aria-label={play ? t.pausar : t.reproducir}>
            {play ? <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="2" width="3.5" height="12" rx="1" /><rect x="9.5" y="2" width="3.5" height="12" rx="1" /></svg>
              : <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l10-5.5z" /></svg>}
          </button>
        </div>
        <Leyenda />

        <div className="l24-cab">
          <h3>{t.franjas}</h3>
          <p>{t.franjasTexto()}</p>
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
              {t.lectura({
                titulo: tituloDia(dia.titulo), hMin: lectura.hMin, pMin: eurPor(lectura.pMin, 'kWh', 3), hMax: lectura.hMax, pMax: eurPor(lectura.pMax, 'kWh', 3),
                soc: Math.round(lectura.soc * 100), hSoc: lectura.hSoc,
              })}
            </Conclusion>
            <dl className="costes">
              <div className="c-d"><dt>{comun.conMarea}</dt><dd>{eur(reg.D)}</dd></div>
              <div><dt>{comun.regla}</dt><dd>{eur(reg[comp])}</dd></div>
              <div><dt>{t.sinBateria}</dt><dd>{eur(reg.B)}</dd></div>
              <div className={reg[comp] - reg.D >= 0 ? 'c-ok' : 'c-mal'}>
                <dt>{reg[comp] - reg.D >= 0 ? t.ahorroMarea : t.mareaPierde}</dt>
                <dd>{eur(Math.abs(reg[comp] - reg.D))}</dd>
              </div>
            </dl>
            <p className="nota">{t.notaCoste} {reg[comp] - reg.D < 0 ? `${t.tambienPierde} ` : ''}{dato(dia.nota)} {t.version(dia.campeon)}</p>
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
  const {claves: c, comun} = useT();
  const esc = useDatos<Escalones>('/data/escalones.json').d;
  const t = esc?.periodos.total;
  const x = useDatos<ExamenRes>('/data/examen.json').d;
  return (
    <ol className="claves">
      <li>
        <span className="clave-n">{c.n1}</span>
        <p className="clave-t">{c.t1}</p>
        <p className="clave-d">{c.d1()}</p>
      </li>
      <li>
        <span className="clave-n">{c.n2}</span>
        <p className="clave-t">{c.t2}</p>
        <p className="clave-d">{c.d2}</p>
      </li>
      <li className="clave-cifra">
        <span className="clave-n">{c.n3}</span>
        {t && x ? (
          <>
            <p className="clave-v">{eur(x.ahorro_D_vs_Cstar_eur_dia)} <span>{comun.alDia}</span></p>
            <p className="clave-d">{c.d3(pct(x.ahorro_D_vs_Cstar_eur_dia / x.coste_eur_dia['C*'], 0), eur(t.ahorro_D_eur_dia))}</p>
          </>
        ) : <p className="clave-v cargando-txt">…</p>}
      </li>
    </ol>
  );
}

function Resumen() {
  const {resumen: r} = useT();
  const esc = useDatos<Escalones>('/data/escalones.json').d;
  const lab = useDatos<Laboratorio>('/data/laboratorio.json').d;
  if (!esc || !lab) return <section className="bloque cargando" aria-busy="true" />;
  const t = esc.periodos.total;
  return (
    <section className="bloque" aria-labelledby="t-res">
      <div className="bloque-cab">
        <h2 id="t-res">{r.titulo(t.dias, eur(t.ahorro_D_eur_dia))}</h2>
        <Lectura>{r.lectura()}</Lectura>
      </div>
      <div className="cifras">
        <Cifra valor={eur(t.ahorro_D_eur_dia)} pie={r.ahorroMedio} tono="bat" />
        <Cifra valor={pct(t.fraccion_D_sobre_E, 0)} pie={r.delMaximo()} />
        <Cifra valor={String(lab.n_global)} pie={r.ideas()} />
        <Cifra valor={r.aperturas(lab.aperturas_caja)} pie={r.caja()} />
      </div>
      <p className="mas"><Enlace href="/cuanto-aporta">{r.mas1}</Enlace><Enlace href="/laboratorio">{r.mas2(lab.n_global)}</Enlace><Enlace href="/como-se-evalua">{r.mas3}</Enlace></p>
    </section>
  );
}

function Hoy() {
  const {hoy: t, vivo: tv} = useT();
  const v = useVivo();
  if (v.error) return null;
  if (!v.d) return <section className="bloque cargando" aria-busy="true" />;
  const {vivo, sellos, resultados, ensayo} = v.d;
  if (ensayo) return null; // hasta que empiece el vivo no hay nada que enseñar
  const ult = [...sellos].reverse().find((s) => s.tipo === 'sello');
  const dia = ult?.dia;
  const delDia = resultados.filter((r) => r.dia === dia);
  const nombre = (ver: string) => ver === 'C' ? t.nombreC : ver === 'C2' ? t.nombreC2 : t.nombreMarea(ver);
  return (
    <section className="bloque hoy" aria-labelledby="t-hoy">
      <div className="bloque-cab">
        <h2 id="t-hoy">{t.titulo}</h2>
        <Lectura>{t.lectura()}</Lectura>
      </div>
      {ult ? (
        <div className="hoy-rej">
          <dl className="ficha">
            <div><dt>{t.diaPlanificado}</dt><dd>{fecha(ult.dia!)}</dd></div>
            <div><dt>{tv.version}</dt><dd>{ult.version}</dd></div>
            <div><dt>{tv.sellado}</dt><dd className="mono">{ult.ts_utc.replace('T', ' ').replace('Z', '')}</dd></div>
            <div><dt>{tv.aTiempo}</dt><dd>{ult.a_tiempo ? t.siATiempo : t.noATiempo}</dd></div>
            <div><dt>{tv.huella}</dt><dd className="mono" title={ult.plan_sha256}>{hashCorto(ult.plan_sha256)}</dd></div>
            <div><dt>{t.commit}</dt><dd className="mono">{ult.commit_version ? <a href={`${REPO}/commit/${ult.commit_version}`}>{ult.commit_version.slice(0, 10)}</a> : '—'}</dd></div>
          </dl>
          <div>
            <h3 className="mini">{t.costeDia}</h3>
            <table className="tabla">
              <thead><tr><th scope="col">{t.estrategia}</th><th scope="col">{t.aplicado}</th><th scope="col" className="n">{tv.coste}</th></tr></thead>
              <tbody>
                {delDia.map((r) => (
                  <tr key={r.version}><td>{nombre(r.version)}</td><td>{dato(r.aplicado)}</td><td className="n">{eur(r.coste)}</td></tr>
                ))}
              </tbody>
            </table>
            <p className="nota">{dato(vivo.aviso)} <Enlace href="/en-vivo">{t.historial}</Enlace></p>
          </div>
        </div>
      ) : <p>{t.ninguno}</p>}
    </section>
  );
}
