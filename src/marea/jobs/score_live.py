"""Puntuación del vivo: simulación continua con datos reales, por versión (PROTOCOLO §9).

- Cada versión (y las líneas C y C2) se simula día a día con el estado REAL arrastrado
  (batería, frío, flota) desde su fecha de congelación (``alta`` en la cadena; en modo vivo,
  nunca antes del inicio del vivo: el puente no se puntúa). No hereda días anteriores.
- Día con sello válido y puntual -> se ejecuta su plan; si no (fallo, tarde, sin ejecución,
  sello roto) -> regla C. Todos los días cuentan. En modo vivo la puntualidad la acredita
  SOLO un sello de tiempo RFC 3161 de una TSA externa (``marea.jobs.tiempo``) anterior al
  corte; la hora de git no cuenta (la fija quien hace el commit). Sin prueba válida -> C.
- Solo avanza mientras hay datos reales completos del día (ERA5 llega con ~6 días de
  retraso). Guarda el estado al final del último día puntuado (lo usa el plan diario).
- Resultados: ``resultados.jsonl`` (componentes del coste por día, versionado en la rama
  ``sellos``), SQLite derivado (``data/live.db``) y export estático ``web-data/``.

El tope mensual de excedentes se aplica al exportar, con el mes completo hasta la fecha.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from marea.banco import Banco, load_banco
from marea.config import DATA_ROOT
from marea.data.loader import DataLoader, almacen, exigir_sin_entrenamiento_vivo
from marea.jobs import horario, nucleo, tiempo
from marea.jobs.sellos import AlmacenVivo
from marea.lines.lineas import _entradas
from marea.lines.metricas import comparador
from marea.protocol.zones import load_zones
from marea.sim.fisica import Simulador, estado_inicial
from marea.sim.liquidacion import costes_diarios
from marea.timeutils import iso_utc, local_midnight_utc, now_utc

AVISO = (
    "Cliente HIPOTÉTICO y SIMULADO. Resultado en vivo: indicativo con pocas semanas; "
    "no se extrapola a un año. EUR sin impuestos ni término de potencia."
)
COMPONENTES = ("energia", "peajes", "exc_bruto", "desgaste", "imp_kwh", "exp_kwh")
DB_PATH = DATA_ROOT / "live.db"


def plan_aplicable(
    alm: AlmacenVivo, version: str, dia: date, *, exigir_prueba: bool = True
) -> tuple[dict | None, str, dict]:
    """(plan o None, motivo, detalles de puntualidad) del día para la versión.

    ``exigir_prueba``: el sello solo vale con un sello de tiempo externo válido y anterior al
    corte de sellado (modo vivo). Sin él, el día va a la regla C (nunca se excluye).
    """
    sello = alm.sello_valido(version, dia)
    if sello is None:
        entrada = alm.por_dia(version).get(dia)
        motivo = entrada["datos"].get("motivo", "sello_invalido") if entrada else "sin_ejecucion"
        return None, motivo, {}
    det: dict = {"sello_utc": sello["ts_utc"]}
    if exigir_prueba:
        prueba = tiempo.verificar(sello["hash"], alm.leer_prueba(dia, version))
        det["tsa_utc"] = iso_utc(prueba.hora_utc) if prueba.hora_utc is not None else None
        if not prueba.valida:
            return None, prueba.motivo, det
        if prueba.hora_utc > horario.corte_sellado(dia):
            return None, "prueba_tiempo_tardia", det
    return alm.leer_plan(dia, version), "plan", det


def inicio_puntuacion(modo: nucleo.Modo, primer: date) -> date:
    if modo.nombre == "vivo":
        return max(primer, modo.zones.zonas["vivo"].inicio)
    return primer


def puntuar(
    *,
    estado: Path,
    modo: str = "vivo",
    hasta: date | None = None,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
    db: Path | None = DB_PATH,
    exigir_prueba: bool | None = None,
) -> dict:
    """Avanza la puntuación de todas las versiones hasta el último día con datos reales."""
    exigir_sin_entrenamiento_vivo("score_live")
    zones = load_zones()
    m = nucleo.Modo(modo, zones)
    alm = AlmacenVivo(estado)
    problemas = alm.verificar()
    if problemas:
        raise nucleo.ProtocolError(f"Sellos inválidos: {problemas[:3]}")
    banco = banco or load_banco("mixto")
    hoy = horario.hoy_local(now_utc())
    hasta = min(hasta or hoy - timedelta(days=1), hoy - timedelta(days=1))
    if m.nombre == "vivo":
        from marea.jobs import secretos

        secretos.cargar_semilla()
    pendientes = {}
    for version, alta in alm.altas().items():
        ini = inicio_puntuacion(m, date.fromisoformat(alta["datos"]["primer_dia"]))
        real = _leer_estado(alm, version)
        desde = ini if real is None else date.fromisoformat(real["siguiente_dia"])
        if desde <= hasta:
            pendientes[version] = (desde, real)
    # Modo vivo: la puntualidad exige el sello de tiempo externo (simulado: no hay TSA).
    exigir = m.nombre == "vivo" if exigir_prueba is None else exigir_prueba
    nuevos = 0
    if pendientes:
        d0 = min(d for d, _ in pendientes.values())
        with m.permiso():
            ld = loader or almacen(zones=zones, cache=True)
            fd = nucleo.fuente(
                banco, ld, m, local_midnight_utc(d0), local_midnight_utc(hasta + timedelta(1))
            )
            ses = fd.sesiones_reales()
            for version, (desde, real) in pendientes.items():
                nuevos += _puntuar_version(
                    alm, banco, fd, ses, version, desde, hasta, real, exigir_prueba=exigir
                )
    exportar(alm, banco, modo=m, db=db)
    return {"dias_nuevos": nuevos, "versiones": sorted(alm.altas()), "hasta": str(hasta)}


def _leer_estado(alm: AlmacenVivo, version: str) -> dict | None:
    p = alm.ruta_estado(version)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def _puntuar_version(
    alm, banco, fd, ses, version, desde, hasta, real, *, exigir_prueba: bool = True
) -> int:
    sim = Simulador(banco)
    if real is None:
        r = local_midnight_utc(desde)
        est, saldos = estado_inicial(banco, ses, r), {}
    else:
        est = nucleo.estado_de_dict(real["estado"])
        saldos = {k: list(v) for k, v in real.get("saldos_mes", {}).items()}
    filas, d = [], desde
    while d <= hasta:
        m0, m1 = local_midnight_utc(d), local_midnight_utc(d + timedelta(days=1))
        try:
            reales = fd.reales(m0, m1)
        except ValueError:
            break  # aún sin datos reales completos (ERA5)
        plan, motivo, det = plan_aplicable(alm, version, d, exigir_prueba=exigir_prueba)
        ctrl = nucleo.controlador_de(banco, plan)  # sin plan: regla C (respaldo)
        r = sim.ejecutar(_entradas(banco, reales), ses, est, ctrl)
        est = r.estado
        c = costes_diarios(r.registros, banco).iloc[0]
        fila = {
            "version": version,
            "dia": d.isoformat(),
            "aplicado": "plan" if plan is not None else "respaldo",
            "motivo": motivo,
            **{k: round(float(c[k]), 6) for k in COMPONENTES},
            "mes": c["mes"],
            "ve_incumplida_kwh": round(float(r.ve_incumplida_kwh), 6),
            "exceso_kw_max": round(float(r.registros["exceso_kw"].max()), 6),
            **det,
        }
        filas.append(fila)
        s = saldos.setdefault(c["mes"], [0.0, 0.0])
        s[0] += float(c["energia"])
        s[1] += float(c["exc_bruto"])
        d += timedelta(days=1)
    if not filas:
        return 0
    with alm.resultados.open("a", encoding="utf-8", newline="\n") as fh:
        for f in filas:
            fh.write(json.dumps(f, ensure_ascii=False, sort_keys=True) + "\n")
    ultimo = date.fromisoformat(filas[-1]["dia"])
    estado_json = {
        "version": version,
        "instante_utc": iso_utc(local_midnight_utc(ultimo + timedelta(days=1))),
        "siguiente_dia": (ultimo + timedelta(days=1)).isoformat(),
        "estado": nucleo.estado_a_dict(est),
        "saldos_mes": saldos,
    }
    path = alm.ruta_estado(version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(estado_json, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return len(filas)


# --- export ----------------------------------------------------------------------------------


def leer_resultados(alm: AlmacenVivo) -> pd.DataFrame:
    if not alm.resultados.is_file():
        return pd.DataFrame(columns=["version", "dia", "aplicado", "motivo", *COMPONENTES, "mes"])
    filas = [json.loads(x) for x in alm.resultados.read_text(encoding="utf-8").splitlines() if x]
    df = pd.DataFrame(filas).drop_duplicates(["version", "dia"], keep="last")
    return df.sort_values(["version", "dia"]).reset_index(drop=True)


def con_tope(df: pd.DataFrame, banco: Banco) -> pd.DataFrame:
    """Coste diario con el tope mensual de excedentes (mes completo hasta la fecha)."""
    df = df.copy()
    if df.empty:
        df["excedentes"] = df["coste"] = []
        return df
    if banco.precios.tope_mensual:
        mes = df.groupby(["version", "mes"])[["energia", "exc_bruto"]].transform("sum")
        bruto = mes["exc_bruto"].to_numpy()
        tope = np.maximum(mes["energia"].to_numpy(), 0.0)
        factor = np.where(bruto > 0, np.minimum(1.0, tope / np.where(bruto > 0, bruto, 1.0)), 1.0)
    else:
        factor = np.ones(len(df))
    df["excedentes"] = df["exc_bruto"] * factor
    df["coste"] = df["energia"] + df["peajes"] - df["excedentes"] + df["desgaste"]
    return df


def tabla_clasificacion(df: pd.DataFrame) -> list[dict]:
    """Por versión: días, respaldos y ahorro frente a C* (mejor de C y C2 en SUS días)."""
    out = []
    piv = df.pivot(index="dia", columns="version", values="coste")
    for version, sub in df.groupby("version"):
        dias = sorted(sub["dia"])
        fila = {
            "version": version,
            "desde": dias[0],
            "hasta": dias[-1],
            "dias": len(dias),
            "dias_respaldo": int((sub["aplicado"] == "respaldo").sum()),
            "coste_eur": round(float(sub["coste"].sum()), 2),
        }
        lineas = [c for c in ("C", "C2") if c in piv.columns]
        if version not in ("C", "C2") and lineas:
            comunes = piv.loc[dias, [version, *lineas]].dropna()
            if len(comunes):
                costes = {k: float(comunes[k].sum()) for k in comunes.columns}
                ref = comparador({k: v for k, v in costes.items() if k in ("C", "C2")})
                ahorro = costes[ref] - costes[version]
                fila |= {
                    "comparador": ref,
                    "dias_comparados": len(comunes),
                    "ahorro_eur": round(ahorro, 2),
                    "ahorro_eur_dia": round(ahorro / len(comunes), 3),
                }
        out.append(fila)
    return out


_CAMPOS_SELLO = (
    "dia",
    "version",
    "plan_sha256",
    "entradas_sha256",
    "commit_version",
    "run_id",
    "a_tiempo",
    "motivo",
    "primer_dia",
    "etiqueta",
    "zona",
    "ensayo",
)


def exportar(alm: AlmacenVivo, banco: Banco, *, modo: nucleo.Modo, db: Path | None) -> dict:
    df = con_tope(leer_resultados(alm), banco)
    sellos = [
        {
            "n": e["n"],
            "tipo": e["tipo"],
            "ts_utc": e["ts_utc"],
            "hash": e["hash"],
            **{k: e["datos"].get(k) for k in _CAMPOS_SELLO if k in e["datos"]},
        }
        for e in alm.entradas()
    ]
    resumen = {
        "aviso": AVISO,
        "modo": modo.nombre,
        "generado_utc": iso_utc(now_utc()),
        "inicio_vivo": str(modo.zones.zonas["vivo"].inicio),
        "banco": {"version": banco.version, "sha256": banco.sha256},
        "clasificacion": tabla_clasificacion(df) if len(df) else [],
        "sellos_total": sum(s["tipo"] == "sello" for s in sellos),
        "respaldos_total": sum(s["tipo"] == "respaldo" for s in sellos),
    }
    dias = df[["version", "dia", "aplicado", "motivo", "coste", "imp_kwh", "exp_kwh"]].round(4)
    alm.web.mkdir(parents=True, exist_ok=True)
    for nombre, obj in (
        ("vivo.json", resumen),
        ("resultados.json", dias.to_dict(orient="records")),
        ("sellos.json", sellos),
    ):
        (alm.web / nombre).write_text(
            json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
    if db is not None:
        Path(db).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db) as con:
            df.to_sql("dias", con, if_exists="replace", index=False)
            # Con columnas fijas: sin sellos todavía, un DataFrame vacío sin columnas
            # generaría «CREATE TABLE sellos ()», que SQLite rechaza.
            columnas = ["n", "tipo", "ts_utc", "hash", *_CAMPOS_SELLO]
            filas = pd.DataFrame(
                sellos, columns=list(dict.fromkeys(columnas + [k for s in sellos for k in s]))
            )
            filas.to_sql("sellos", con, if_exists="replace", index=False)
    return resumen
