/**
 * Textos que vienen de los JSON (en español). No se tocan los datos: aquí se traducen al mostrarlos en inglés.
 * Si llega un texto sin traducción se enseña el original; tests/i18n.test.ts avisa de los que falten.
 */
import {idiomaActual} from './idioma';
import {llano} from '../lib/formato';

/** Avisos, títulos y valores sueltos: se buscan por su texto exacto. */
export const TEXTOS_EN: Record<string, string> = {
  'Cliente HIPOTÉTICO y SIMULADO. Resultado exploratorio de Desarrollo (no confirmatorio). EUR sin impuestos ni término de potencia.':
    'HYPOTHETICAL, SIMULATED customer. Exploratory Development result (not confirmatory). EUR excluding taxes and the capacity charge.',
  'Cliente HIPOTÉTICO y SIMULADO. Evidencia confirmatoria de la caja fuerte (2026-01-01 a 2026-12-09), una sola apertura.':
    'HYPOTHETICAL, SIMULATED customer. Confirmatory evidence from the vault (2026-01-01 to 2026-12-09), a single opening.',
  'Cliente HIPOTÉTICO y SIMULADO. Resultado en vivo: indicativo con pocas semanas; no se extrapola a un año. EUR sin impuestos ni término de potencia.':
    'HYPOTHETICAL, SIMULATED customer. Live result: indicative with only a few weeks; not extrapolated to a year. EUR excluding taxes and the capacity charge.',
  'ENSAYO con días de Desarrollo (diciembre de 2025) en el formato del vivo. No son resultados en vivo. Cliente HIPOTÉTICO y SIMULADO.':
    'REHEARSAL with Development days (December 2025) in the live format. These are not live results. HYPOTHETICAL, SIMULATED customer.',
  'Trayectoria re-simulada con 7 días de arranque; el coste registrado (serie completa de Desarrollo) es la cifra oficial.':
    'Trajectory re-simulated with a 7-day warm-up; the logged cost (full Development series) is the official figure.',
  'Verano, sábado de mucho sol': 'Summer, a very sunny Saturday',
  'Primavera, laborable': 'Spring, working day',
  'Invierno, laborable': 'Winter, working day',
  'Invierno, domingo festivo: D pierde frente a C*': 'Winter, Sunday (non-working day): Marea loses to the simple rule',
  plan: 'plan',
  respaldo: 'fallback',
  'cambio protocolo': 'protocol change',
  'E0-trivial': 'trivial forecasters',
  'E1-fv-meteo': 'PV from weather forecast',
  'E2-consumo-tipo-dia': 'consumption by day type',
  'E3-precio-lgbm': 'price, LightGBM',
  'E4-fv-lgbm': 'PV, LightGBM',
  'E5-consumo-lgbm': 'consumption, LightGBM',
  'E6-terminal-cuantil': 'terminal value by quantile',
  'E7-precio-consumo-lgbm': 'price and consumption, LightGBM',
  'E8-precio-viento': 'price with wind sites',
};

/** Hipótesis del registro, por experimento (el registro no se reescribe, así que el identificador basta). */
export const HIPOTESIS_EN: Record<string, string> = {
  'EXP-0001': 'E0: D with trivial persistence forecasters (published price or last published day; PV and temperature from the last observed day, ERA5 ~6 days behind; consumption from 7 days earlier). Config experimentos/E0.yaml. Initial champion. I expect a positive saving over C* because the price for D is known, and a low fraction of E because of the delayed PV.',
  'EXP-0002': 'E1: PV and outdoor temperature from the FORECAST weather (ECMWF IFS 0.25 Zaragoza, ICON-EU as fallback; latest run available at tau) with the test bench pvlib chain; the rest as in E0. Config experimentos/E1.yaml. I expect a much lower PV nMAE and a better saving than E0 in Dev-A and Dev-B.',
  'EXP-0003': 'E2: E1 + base consumption using the profile of the most recent day of the same Spanish day type (working day, Saturday, Sunday/public holiday; public holidays of Spain and Aragon). Config experimentos/E2.yaml. I expect a lower consumption error than weekly persistence (public holidays) and a small improvement in EUR, perhaps below the minimum effect.',
  'EXP-0004': 'E3: E2 + D+1 price with a direct hourly LightGBM (lags published at tau, calendar, forecast weather for Zaragoza, Madrid, Seville and Badajoz), retrained every month with a 365-day window and hyperparameters frozen from Pulso. Config experimentos/E3.yaml. I expect a lower D+1 price MAE than persistence and some improvement in EUR from better planning of the battery between D and D+1.',
  'EXP-0005': 'E4: E3 + LightGBM correction of PV (pvlib residual against PV observed from ERA5; frozen Pulso settings, 365 days, monthly). Config experimentos/E4.yaml. Reason: oraculos-E1 diagnosis (perfect PV +0.41 EUR/day, perfect price +0.68). I expect a lower PV nMAE that adds to the E3 price improvement until it exceeds the minimum effect over E1; PV bias within the guard.',
  'EXP-0006': 'E5: E4 + base consumption with LightGBM (seasonal profile, calendar, forecast weather; frozen Pulso settings, 365 days). Config experimentos/E5.yaml. Reason: perfect consumption +0.23 EUR/day over E1. I expect a lower consumption nMAE than the seasonal one and slightly more saving than E4.',
  'EXP-0007': 'E6: E4 + terminal value of the battery = 75% quantile of the forecast purchase price on the last day of the window (instead of the mean), set a priori. Config experimentos/E6.yaml. I expect the battery not to empty at the end of D+1 from undervaluing the stored energy, and a small improvement over E4; it may be zero.',
  'EXP-0008': 'E7: E3 + base consumption with LightGBM, without the LightGBM correction of PV (decided before running: E4 made PV and EUR worse; the LGBM consumption in E5 improved). Config experimentos/E7.yaml. Rule v2. I expect ~+0.3 EUR/day over E1 (E3 +0.27 plus consumption) with a 95% CI > 0 in 7- and 14-day blocks and an improvement in Dev-A and Dev-B: promotion under rule v2.',
  'EXP-0009': 'E8: E7 + D+1 price with forecast weather for four more wind sites (Lugo, Burgos, Albacete, Tarifa). Config experimentos/E8.yaml. Rule v2. I expect a lower D+1 price MAE than E3/E7 (17.6 EUR/MWh) and more saving than E7; if the MAE does not fall, I expect no improvement in EUR.',
};

type Cambio = {motivo: string; aprobado_por?: string; aplica_a?: string};
/** Cambios de regla del registro, por número de entrada. */
export const CAMBIOS_EN: Record<number, Cambio> = {
  34: {motivo: 'The live forecasters need recent history (D-7 consumption, prices and 365-day windows) that falls inside the vault; without it, the live period would start with degraded forecasters for weeks.'},
  35: {
    motivo: 'The partial oracle diagnosis (oraculos-E1) showed that a single forecast improvement unlocks at most ~0.7 EUR/day (perfect D+1 price +0.68; PV +0.41; consumption +0.23), so the floor of 0.5 EUR/day was almost unreachable. Minimum effect = 1% of the champion’s saving over C*, with no floor; the rest of the rule (7/14 bootstrap, Dev-A and Dev-B, PV guard) does not change.',
    aprobado_por: 'Marco (option “Lower it to 1%, logged”, 15/12/2026, via P.A.D.Y.)',
    aplica_a: 'experiments logged after this entry; earlier ones keep their verdict',
  },
  65: {motivo: 'The observed weather (ERA5) is complete up to 2026-12-09; the four missing days are not waited for. Decided before opening, with 0 openings, 0 requests and without seeing any result.'},
};

const enIngles = () => idiomaActual() === 'en';

/** Texto suelto de los datos en el idioma de la página. */
export const dato = (t: string) => (enIngles() ? TEXTOS_EN[t] ?? t : t);
/** Títulos de los días: en español se pasan a lenguaje llano. */
export const tituloDia = (t: string) => (enIngles() ? TEXTOS_EN[t] ?? t : llano(t));
export const hipotesis = (id: string, t: string) => (enIngles() ? HIPOTESIS_EN[id] ?? t : t);
export const cambio = (n: number, campo: keyof Cambio, t: string) => (enIngles() ? CAMBIOS_EN[n]?.[campo] ?? t : t);
