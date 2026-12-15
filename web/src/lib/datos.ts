import {useEffect, useState} from 'react';

export const REPO = 'https://github.com/maarcoopg/marea';
export const INICIO_VIVO = '2027-01-04';

export type Linea = {
  soc: number[]; carga_kw: number[]; descarga_kw: number[]; imp_kw: number[]; exp_kw: number[];
  fv_usada_kw: number[]; frio_kw: number[]; t_frio: number[]; ve_kw: number[]; consumo_kw: number[];
};
export type Dia = {
  aviso: string; dia: string; titulo: string; campeon: string; comparador_dia: string; cuartos: number;
  hora_local: string[]; omie_eur_mwh: number[]; precio_compra_eur_kwh: number[]; precio_venta_eur_kwh: number[];
  periodo: number[]; fv_kw: number[]; base_kw: number[]; D: Linea; Cstar: Linea;
  coste_registrado_eur: Record<'A' | 'B' | 'C' | 'C2' | 'D' | 'E', number>;
  coste_reproduccion_eur: Record<string, number>; nota: string;
};
export type IndiceDias = {aviso: string; dias: {dia: string; titulo: string; ahorro_D_eur: number; comparador: string}[]};
type Periodo = {
  dias: number; comparador: string; coste_eur: Record<string, number>; coste_eur_dia: Record<string, number>;
  ahorro_D_eur_dia: number; fraccion_D_sobre_E: number;
};
export type Escalones = {
  aviso: string; campeon: string; nombre: string; rango: [string, string];
  periodos: Record<'dev_a' | 'dev_b' | 'total', Periodo>;
  dias_D_peor_que_Cstar: number; histograma_ahorro_dia: {bordes: number[]; n: number[]}; notas: string[];
};
export type Experimento = {
  id: string; registrado_utc?: string; commit?: string; estado?: string; hipotesis?: string; n_global?: number;
  resultado?: {
    nombre: string; rango: [string, string]; ahorro_dev_a_eur_dia: number; ahorro_dev_b_eur_dia: number;
    ahorro_total_eur: number; ahorro_total_eur_dia: number; fraccion_vs_E: number; dias: number; comparador: string;
    nivel1: Record<string, number | null>;
  };
  promocion?: {
    aceptada: boolean; campeon_anterior: string | null; motivos: string[]; efecto_eur_dia: number | null;
    limite_inferior: Record<string, number | null>; umbral_eur_dia?: number; spa_p?: string; ts_utc: string;
  };
  verificaciones?: {ts_utc: string; coincide: boolean; commit: string}[];
};
type Costes = Record<'A' | 'B' | 'C' | 'C2' | 'D' | 'E' | 'C*', number>;
export type ExamenRes = {
  candidato: string; abierto_utc: string; registro_hash: string; aviso: string; declaraciones: string[];
  rango: [string, string]; dias_evaluados: number; comparador: string; coste_eur_dia: Costes;
  ahorro_D_vs_Cstar_eur_dia: number; ic95_ahorro_D_vs_Cstar_eur_dia: Record<'7' | '14', [number, number]>;
  ic_supera_cero_ambos_bloques: boolean; fraccion_D_sobre_E: number; dias_D_peor_que_Cstar: number;
  mensual: {mes: string; dias: number; coste_eur_dia: Costes; ahorro_D_vs_Cstar_eur_dia: number; dias_D_peor_que_Cstar: number}[];
  dias_sha256: string;
};
export type Laboratorio = {
  aviso: string; n_global: number; aperturas_caja: number; campeon: string | null;
  historial_campeon: {n: number; ts_utc: string; id: string}[]; experimentos: Experimento[];
  eventos: {n: number; ts_utc: string; hash: string; tipo: string; analisis?: string; variante?: string;
    fraccion_vs_E?: number; ahorro_total_eur_dia?: number; datos?: Record<string, unknown>}[];
  registro_entradas: number; registro_ultimo_hash: string | null;
};
export type ResultadoSens = {ahorro_D_eur_dia: number; fraccion_D_sobre_E: number; coste_eur_dia?: Record<string, number>; dias?: number} | null;
export type Sensibilidades = {
  aviso: string; estado: 'pendiente' | 'parcial' | 'completo'; version_banco: string; campeon: string;
  base: {ahorro_D_eur_dia: number; fraccion_D_sobre_E: number; coste_eur_dia: Record<string, number>; dias: number};
  una_a_una: {clave: string; valores: unknown[]; resultados: ResultadoSens[]}[];
  combinadas: Record<string, {parametros: Record<string, unknown>; resultado: ResultadoSens}>;
  contrato: string;
};
export type Clasif = {
  version: string; desde: string; hasta: string; dias: number; dias_respaldo: number; coste_eur: number;
  comparador?: string; dias_comparados?: number; ahorro_eur?: number; ahorro_eur_dia?: number;
};
export type Vivo = {
  aviso: string; ensayo?: boolean; modo: string; generado_utc: string; inicio_vivo: string;
  banco?: {version: string; sha256: string}; clasificacion: Clasif[]; sellos_total: number; respaldos_total: number;
};
export type Sello = {
  n: number; tipo: string; ts_utc: string; hash: string; dia?: string; version?: string; plan_sha256?: string;
  entradas_sha256?: string; commit_version?: string; run_id?: string | number; a_tiempo?: boolean; motivo?: string;
  ensayo?: boolean;
};
export type ResultadoVivo = {version: string; dia: string; aplicado: string; motivo: string | null; coste: number};

const memo = new Map<string, Promise<unknown>>();
export function carga<T>(url: string): Promise<T> {
  if (!memo.has(url)) {
    memo.set(url, fetch(url).then((r) => {
      if (!r.ok || !(r.headers.get('content-type') ?? '').includes('json')) throw new Error(`${url}: ${r.status}`);
      return r.json();
    }).catch((e) => { memo.delete(url); throw e; }));
  }
  return memo.get(url) as Promise<T>;
}

export function useDatos<T>(url: string | null) {
  const [s, set] = useState<{d?: T; error?: string}>({});
  useEffect(() => {
    if (!url) return;
    let vivo = true;
    set({});
    carga<T>(url).then((d) => vivo && set({d}), (e) => vivo && set({error: String(e)}));
    return () => { vivo = false; };
  }, [url]);
  return s;
}

/** Datos del vivo: /web-data/ (rama sellos) y, si aún no existe, el ensayo con días de Desarrollo. */
export type FuenteVivo = {vivo: Vivo; sellos: Sello[]; resultados: ResultadoVivo[]; ensayo: boolean};
export async function cargaVivo(): Promise<FuenteVivo> {
  const de = async (base: string) => {
    const [vivo, sellos, resultados] = await Promise.all([
      carga<Vivo>(`${base}/vivo.json`), carga<Sello[]>(`${base}/sellos.json`), carga<ResultadoVivo[]>(`${base}/resultados.json`),
    ]);
    return {vivo, sellos, resultados};
  };
  try {
    const r = await de('/web-data');
    const ensayo = !!r.vivo.ensayo || r.vivo.modo !== 'vivo' || new Date().toISOString().slice(0, 10) < INICIO_VIVO;
    return {...r, ensayo};
  } catch {
    return {...(await de('/data/vivo-ensayo')), ensayo: true};
  }
}
export function useVivo() {
  const [s, set] = useState<{d?: FuenteVivo; error?: string}>({});
  useEffect(() => { cargaVivo().then((d) => set({d}), (e) => set({error: String(e)})); }, []);
  return s;
}

export const reducido = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
