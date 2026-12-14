import {useEffect, useMemo, useRef, useState} from 'react';
import {Escenario, kw} from '../comp/Escenario';
import {Linea24} from '../comp/Linea24';
import {Aviso, Cifra, Etiqueta} from '../comp/ui';
import type {EstadoNave} from '../escena/Nave';
import {REPO, reducido, useDatos, useVivo, type Dia, type Escalones, type IndiceDias, type Laboratorio} from '../lib/datos';
import {diaSemana, eur, fecha, hashCorto, num, pct} from '../lib/formato';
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
    {id: 'fv', titulo: 'Placas 90 kWp', valor: kw(dia.fv_kw[i]), tono: 'fv' as const},
    {id: 'bateria', titulo: 'Batería 215 kWh', valor: `${Math.round(L.soc[i] * 100)} % · ${L.carga_kw[i] > 0.5 ? `carga ${kw(L.carga_kw[i])}` : L.descarga_kw[i] > 0.5 ? `entrega ${kw(L.descarga_kw[i])}` : 'en reposo'}`, tono: 'bat' as const},
    {id: 'frio', titulo: 'Cámara de frío', valor: `${kw(L.frio_kw[i])} · ${num(L.t_frio[i], 1)} °C`, tono: 'frio' as const},
    {id: 've', titulo: '3 furgonetas', valor: L.ve_kw[i] > 0.2 ? `cargan ${kw(L.ve_kw[i])}` : enCasa(dia.dia, i / 4) ? 'aparcadas' : 'en ruta', tono: 've' as const},
    {id: 'red', titulo: 'Red', valor: L.exp_kw[i] > L.imp_kw[i] ? `vierte ${kw(L.exp_kw[i])}` : `compra ${kw(L.imp_kw[i])}`, tono: 'red' as const},
  ] : [];

  const reg = dia?.coste_registrado_eur;
  const comp = dia?.comparador_dia as 'C' | 'C2' | undefined;

  return (
    <>
      <section className="heroe" aria-labelledby="t-heroe">
        <div className="heroe-texto">
          <Etiqueta>Cliente hipotético y simulado · Zaragoza</Etiqueta>
          <h1 id="t-heroe">Cuándo cargar y cuándo gastar la batería de una nave, decidido a las 14:00 del día anterior.</h1>
          <p className="entradilla">
            Una nave con placas, batería, cámara de frío y tres furgonetas eléctricas. Cada tarde, con los precios
            ya publicados y la meteo prevista, un optimizador fija el plan de cada cuarto de hora del día siguiente.
            Aquí se reproduce un día de la zona de Desarrollo; arrastra la línea de tiempo.
          </p>
        </div>

        <div className="reproductor">
          <div className="rep-barra">
            <div className="segmentos" role="radiogroup" aria-label="Día de ejemplo">
              {indice.d?.dias.map((d) => (
                <button key={d.dia} role="radio" aria-checked={d.dia === elegido} className={d.dia === elegido ? 'activo' : ''} onClick={() => setElegido(d.dia)}>
                  <span className="seg-f">{fechaCorta(d.dia)}</span>
                  <span className={`seg-v ${d.ahorro_D_eur < 0 ? 'neg' : ''}`}>{d.ahorro_D_eur >= 0 ? '+' : ''}{num(d.ahorro_D_eur, 2)} €</span>
                </button>
              ))}
            </div>
            <div className="segmentos seg-lin" role="radiogroup" aria-label="Qué gestiona la batería">
              <button role="radio" aria-checked={linea === 'D'} className={linea === 'D' ? 'activo' : ''} onClick={() => setLinea('D')}>Optimizador (D)</button>
              <button role="radio" aria-checked={linea === 'Cstar'} className={linea === 'Cstar' ? 'activo' : ''} onClick={() => setLinea('Cstar')}>Regla (C*)</button>
            </div>
          </div>

          <div className="rep-escena">
            <Escenario estado={estado} etiquetas={etiquetas} />
            {dia && L && (
              <div className="rep-hora" aria-live="off">
                <span className="rep-hh">{dia.hora_local[i]}</span>
                <span className="rep-fecha">{diaSemana(dia.dia)}, {fecha(dia.dia)}</span>
                <span className="rep-precio">{num(dia.precio_compra_eur_kwh[i], 3)} €/kWh compra</span>
              </div>
            )}
            <button className="rep-play" onClick={() => setPlay((p) => !p)} aria-pressed={play} aria-label={play ? 'Pausar la reproducción del día' : 'Reproducir el día'}>
              {play ? <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="2" width="3.5" height="12" rx="1" /><rect x="9.5" y="2" width="3.5" height="12" rx="1" /></svg>
                : <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l10-5.5z" /></svg>}
            </button>
          </div>

          {dia ? (
            <Linea24
              dia={dia} idx={idx} linea={linea}
              onIdx={(v) => { arrastra.current = true; setIdx(v); }}
              onSuelta={() => { arrastra.current = false; }}
            />
          ) : <div className="l24 cargando" aria-busy="true" />}

          {dia && reg && comp && (
            <div className="rep-pie">
              <p><strong>{dia.titulo}.</strong> Coste del día: optimizador (D) <b className="c-bat">{eur(reg.D)}</b>, regla C* ({comp}) <b>{eur(reg[comp])}</b>, sin batería (B) {eur(reg.B)}.
                {' '}{reg[comp] - reg.D >= 0 ? `El optimizador ahorra ${eur(reg[comp] - reg.D)} ese día.` : `Ese día el optimizador pierde ${eur(reg.D - reg[comp])} frente a la regla: también se muestran los días malos.`}</p>
              <p className="nota">{dia.nota} Sin impuestos ni término de potencia. Campeón vigente en Desarrollo: {dia.campeon}.</p>
            </div>
          )}
        </div>
      </section>

      <Resumen />
      <Hoy />
    </>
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
        <h2 id="t-res">En Desarrollo, el optimizador ahorra {num(t.ahorro_D_eur_dia, 2)} € al día frente a la mejor regla</h2>
        <p>Media de {t.dias} días (7/3/2024 a 31/12/2025) del cliente simulado. Resultado exploratorio: la evidencia confirmatoria saldrá de una única apertura de la caja y del periodo en vivo.</p>
      </div>
      <div className="cifras">
        <Cifra valor={eur(t.ahorro_D_eur_dia)} pie="ahorro medio por día frente a C* (regla C2)" tono="bat" />
        <Cifra valor={pct(t.fraccion_D_sobre_E, 0)} pie="del ahorro del oráculo del horizonte (E, referencia, no resultado)" />
        <Cifra valor={String(lab.n_global)} pie="candidatos evaluados en total (N no reiniciable)" />
        <Cifra valor={`${lab.aperturas_caja}/1`} pie="aperturas de la caja fuerte (2026)" />
      </div>
      <p className="mas"><Enlace href="/cuanto-aporta">Ver los escalones A → B → C* → D → E</Enlace><Enlace href="/laboratorio">Ver los {lab.n_global} experimentos</Enlace></p>
    </section>
  );
}

function Hoy() {
  const v = useVivo();
  if (v.error) return null;
  if (!v.d) return <section className="bloque cargando" aria-busy="true" />;
  const {vivo, sellos, resultados, ensayo} = v.d;
  const ult = [...sellos].reverse().find((s) => s.tipo === 'sello');
  const dia = ult?.dia;
  const delDia = resultados.filter((r) => r.dia === dia);
  return (
    <section className="bloque hoy" aria-labelledby="t-hoy">
      <div className="bloque-cab">
        <h2 id="t-hoy">Hoy: último plan sellado</h2>
        {ensayo && <Aviso tono="ensayo"><b>Ensayo.</b> El vivo empieza el 4 de enero de 2027. Hasta entonces este panel usa días de Desarrollo en el formato del vivo; no son resultados en vivo.</Aviso>}
      </div>
      {ult ? (
        <div className="hoy-rej">
          <dl className="ficha">
            <div><dt>Día planificado</dt><dd>{fecha(ult.dia!)}</dd></div>
            <div><dt>Versión</dt><dd>{ult.version}</dd></div>
            <div><dt>Sellado (UTC)</dt><dd className="mono">{ult.ts_utc.replace('T', ' ').replace('Z', '')}</dd></div>
            <div><dt>A tiempo</dt><dd>{ult.a_tiempo ? 'Sí, antes del corte' : 'No: se aplicó el respaldo (regla C)'}</dd></div>
            <div><dt>Hash del plan</dt><dd className="mono" title={ult.plan_sha256}>{hashCorto(ult.plan_sha256)}</dd></div>
            <div><dt>Commit</dt><dd className="mono">{ult.commit_version ? <a href={`${REPO}/commit/${ult.commit_version}`}>{ult.commit_version.slice(0, 10)}</a> : ensayo ? 'ensayo' : '—'}</dd></div>
          </dl>
          <div>
            <h3 className="mini">Qué hizo cada línea ese día</h3>
            <table className="tabla">
              <thead><tr><th scope="col">Línea</th><th scope="col">Aplicado</th><th scope="col" className="n">Coste</th></tr></thead>
              <tbody>
                {delDia.map((r) => (
                  <tr key={r.version}><td>{r.version === 'C' ? 'C (regla TOU)' : r.version === 'C2' ? 'C2 (regla con precios)' : `${r.version} (optimizador)`}</td><td>{r.aplicado}</td><td className="n">{eur(r.coste)}</td></tr>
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
