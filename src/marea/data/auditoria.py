"""Auditoría de datos (``marea data audit``) → ``reports/auditoria_datos.md``.

Reglas (PROTOCOLO §0.4): el análisis de VALORES se limita a Desarrollo (y pre-entrenamiento
cuando procede). De la caja y del puente solo se informan metadatos de cobertura, que se
obtienen con ``loader.cobertura`` (lee únicamente la columna ``ts_utc``). Cualquier otra
lectura pasa por ``loader.almacen()``, que bloquea esas zonas.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from marea.config import DATA_ROOT, REPORTS_DIR, TZ_LOCAL
from marea.data import loader as L
from marea.data.ingest import omie
from marea.data.ingest import openmeteo as om
from marea.data.loader import exigir_sin_entrenamiento_vivo
from marea.fv import PlantaFV, potencia_fv, rendimiento_especifico
from marea.protocol.zones import Zones, load_zones
from marea.timeutils import iso_utc, now_utc

log = logging.getLogger(__name__)

HORA_DECISION = 14  # 14:00 Europe/Madrid de D-1
ZONAS_INFORME = ("pre_entrenamiento", "desarrollo", "caja", "puente")
# Ventanas de Desarrollo para contrastar la regla de emisión con corridas sueltas
# (Single Runs API de ECMWF IFS HRES, disponible desde 2024-03-14).
VENTANAS_CONTRASTE = (
    (date(2024, 11, 4), date(2024, 11, 14)),
    (date(2025, 3, 10), date(2025, 3, 20)),
)
HIPOTESIS_EMISION: dict[str, Callable[[pd.Series, int], pd.Series]] = {
    "floor6(t) - N d (regla)": lambda t, n: t.dt.floor("6h") - pd.Timedelta(days=n),
    "regla - 6 h": lambda t, n: t.dt.floor("6h") - pd.Timedelta(days=n, hours=6),
    "regla - 12 h": lambda t, n: t.dt.floor("6h") - pd.Timedelta(days=n, hours=12),
    "regla + 6 h": lambda t, n: t.dt.floor("6h") - pd.Timedelta(days=n) + pd.Timedelta(hours=6),
    "regla + 12 h": lambda t, n: t.dt.floor("6h") - pd.Timedelta(days=n) + pd.Timedelta(hours=12),
    "floor12(t) - N d": lambda t, n: t.dt.floor("12h") - pd.Timedelta(days=n),
}
PLANTA_REFERENCIA = PlantaFV(
    lat=41.65,
    lon=-0.88,
    kwp=90,
    inclinacion=15,
    azimut=180,
    perdidas=0.14,
    inversor_kw=80,
    altitud=200,
)


def _md_table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_(sin filas)_\n"
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.itertuples(index=False):
        lines.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |")
    return "\n".join(lines) + "\n"


def _rangos(dias: list[date]) -> str:
    """[d1, d2, d3, d7] → '2024-01-01..2024-01-03, 2024-01-07'."""
    if not dias:
        return "-"
    out, ini, prev = [], dias[0], dias[0]
    for d in dias[1:]:
        if d == prev + timedelta(days=1):
            prev = d
            continue
        out.append(str(ini) if ini == prev else f"{ini}..{prev}")
        ini = prev = d
    out.append(str(ini) if ini == prev else f"{ini}..{prev}")
    return ", ".join(out[:12]) + (f" (+{len(out) - 12} tramos)" if len(out) > 12 else "")


def _limites(zones: Zones, nombre: str, hoy: date) -> tuple[date, date]:
    z = zones.zonas[nombre]
    fin = z.fin if z.fin is not None else hoy
    return z.inicio, min(fin, hoy + timedelta(days=1))


# --- 1. cobertura (metadatos, todas las zonas) -----------------------------------


def cobertura_series(root: Path, zones: Zones, hoy: date) -> pd.DataFrame:
    filas = []
    for serie in L.series_disponibles(root):
        for zona in ZONAS_INFORME:
            ini, fin = _limites(zones, zona, hoy)
            if fin < ini:
                continue
            cob = L.cobertura(serie, ini, fin + timedelta(days=1), root=root, zones=zones)
            con = cob[cob["instantes"] > 0]
            vacios = cob.loc[cob["instantes"] == 0, "dia"].tolist()
            filas.append(
                {
                    "serie": serie,
                    "zona": zona,
                    "dias": len(cob),
                    "dias_con_datos": len(con),
                    "primero": con["dia"].min() if len(con) else "-",
                    "ultimo": con["dia"].max() if len(con) else "-",
                    "filas": int(cob["filas"].sum()),
                    "dias_sin_datos": _rangos(vacios),
                }
            )
    return pd.DataFrame(filas)


def omie_horario(root: Path, zones: Zones, hoy: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Días de cambio de hora y transición a 15 min (solo conteos)."""
    cob = L.cobertura(omie.SERIE, "2021-01-01", hoy + timedelta(days=2), root=root, zones=zones)
    cob["esperados"] = np.where(
        pd.to_datetime(cob["dia"]) < pd.Timestamp(omie.QUARTER_HOUR_START),
        cob["esperados_15min"] // 4,
        cob["esperados_15min"],
    )
    raros = cob[cob["esperados_15min"] != 96][
        ["dia", "zona", "instantes", "esperados", "resolucion_min"]
    ]
    t0 = omie.QUARTER_HOUR_START
    trans = cob[
        (pd.to_datetime(cob["dia"]) >= pd.Timestamp(t0 - timedelta(days=2)))
        & (pd.to_datetime(cob["dia"]) <= pd.Timestamp(t0 + timedelta(days=1)))
    ][["dia", "zona", "instantes", "esperados", "resolucion_min"]]
    incompletos = cob[(cob["instantes"] > 0) & (cob["instantes"] != cob["esperados"])]
    raros = pd.concat([raros, incompletos[raros.columns]]).drop_duplicates("dia")
    return raros.sort_values("dia"), trans


# --- 2. disponibilidad de la meteo a las 14:00 de D-1 (solo Desarrollo) -----------


def corte_decision(dia: date) -> pd.Timestamp:
    """14:00 Europe/Madrid del día anterior a ``dia``, en UTC."""
    d = dia - timedelta(days=1)
    return pd.Timestamp(d.year, d.month, d.day, HORA_DECISION, tz=TZ_LOCAL).tz_convert("UTC")


def disponibilidad_meteo(df: pd.DataFrame) -> pd.DataFrame:
    """Para cada día objetivo D: horas con previsión visible en el corte y plazo elegido.

    Equivale a ``almacen().as_of(corte(D)).get(..., latest=True)`` restringido a D.
    """
    if df.empty:
        return pd.DataFrame()
    df = df.dropna(subset=["shortwave_radiation"]).copy()
    df["dia"] = df["ts_utc"].dt.tz_convert(TZ_LOCAL).dt.date
    cortes = {d: corte_decision(d) for d in df["dia"].unique()}
    df = df[df["available_at"] <= df["dia"].map(cortes)]
    df = df.sort_values(["ts_utc", "available_at"]).drop_duplicates("ts_utc", keep="last")
    return df


def tabla_disponibilidad(root: Path, zones: Zones) -> tuple[pd.DataFrame, pd.DataFrame]:
    dev = zones.zonas["desarrollo"]
    loader = L.almacen(root, zones)
    filas, ejemplos = [], []
    for serie in [s for s in L.series_disponibles(root) if s.startswith("meteo_prev__")]:
        try:
            df = loader.get(serie, dev.inicio, dev.fin + timedelta(days=1))
        except KeyError:
            continue
        sel = disponibilidad_meteo(df)
        if sel.empty:
            continue
        dias = pd.Series(sel["dia"].unique())
        horas = sel.groupby("dia").size()
        primero = sel["dia"].min()
        completos = int((horas >= 23).sum())
        reparto = sel["plazo_dias"].value_counts(normalize=True).sort_index()
        filas.append(
            {
                "serie": serie,
                "primer_dia_con_previsión": primero,
                "dias_dev_con_previsión": len(dias),
                "dias_completos(>=23 h)": completos,
                "plazo_1_%": round(100 * reparto.get(1, 0.0), 1),
                "plazo_2_%": round(100 * reparto.get(2, 0.0), 1),
                "plazo_3_%": round(100 * reparto.get(3, 0.0), 1),
                "antelación_mínima_h": round(
                    float((sel["ts_utc"] - sel["emision_utc"]).min().total_seconds() / 3600), 1
                ),
            }
        )
        # Contraste con el cargador real en tres días (misma respuesta que lo vectorizado).
        for d in (date(2024, 6, 15), date(2025, 1, 15), date(2025, 10, 26)):
            if d < primero:
                continue
            ini = pd.Timestamp(d, tz=TZ_LOCAL).tz_convert("UTC")
            fin = (pd.Timestamp(d, tz=TZ_LOCAL) + pd.DateOffset(days=1)).tz_convert("UTC")
            via_loader = loader.as_of(corte_decision(d)).get(serie, ini, fin, latest=True)
            via_loader = via_loader.dropna(subset=["shortwave_radiation"])
            vect = sel[sel["dia"] == d]
            ejemplos.append(
                {
                    "serie": serie,
                    "dia": d,
                    "corte_utc": iso_utc(corte_decision(d)),
                    "horas": len(via_loader),
                    "plazos": "/".join(map(str, sorted(via_loader["plazo_dias"].unique()))),
                    "coincide_con_vectorizado": bool(
                        np.array_equal(
                            via_loader["plazo_dias"].to_numpy(), vect["plazo_dias"].to_numpy()
                        )
                    ),
                }
            )
    return pd.DataFrame(filas), pd.DataFrame(ejemplos)


# --- 3. contraste de la regla de emisión con corridas sueltas (Desarrollo) ---------


def contraste_emision(ventanas=VENTANAS_CONTRASTE) -> pd.DataFrame:
    """Error medio entre ``previous_dayN`` (ecmwf_ifs025) y la corrida que propone cada
    hipótesis (Single Runs de ecmwf_ifs). Menor error = hipótesis más compatible.

    Son modelos hermanos (mismo IFS, distinta rejilla), así que el error nunca es cero:
    la prueba es comparativa, no exacta.
    """
    punto = om.NAVE
    variables = ["temperature_2m", "shortwave_radiation"]
    filas = []
    for d0, d1 in ventanas:
        pr = om.fetch_previous_runs(punto, om.MODELO_PRINCIPAL, d0, d1)
        runs = pd.date_range(
            pd.Timestamp(d0, tz="UTC") - pd.Timedelta(days=4),
            pd.Timestamp(d1, tz="UTC") + pd.Timedelta(hours=18),
            freq="6h",
        )
        sr = pd.concat(
            [om.fetch_single_run(punto, "ecmwf_ifs", r, variables, dias=5) for r in runs]
        )
        for var in variables:
            tab = sr.set_index(["emision_utc", "ts_utc"])[var]
            for n in om.PLAZOS:
                sub = pr[pr["plazo_dias"] == n]
                if var == "shortwave_radiation":
                    sub = sub[sub[var] > 0]
                for nombre, regla in HIPOTESIS_EMISION.items():
                    emis = regla(sub["etiqueta_utc"], n)
                    ref = tab.reindex(list(zip(emis, sub["ts_utc"], strict=True))).to_numpy()
                    err = np.abs(ref - sub[var].to_numpy())
                    filas.append(
                        {
                            "ventana": f"{d0}..{d1}",
                            "variable": var,
                            "plazo": n,
                            "hipótesis": nombre,
                            "error_medio": round(float(np.nanmean(err)), 3),
                            "n": int(np.isfinite(err).sum()),
                        }
                    )
    df = pd.DataFrame(filas)
    df["rango"] = df.groupby(["ventana", "variable", "plazo"])["error_medio"].rank(method="min")
    return df


def resumen_contraste(df: pd.DataFrame) -> pd.DataFrame:
    """Rango medio y número de victorias de cada hipótesis."""
    if df.empty:
        return df
    return (
        df.groupby("hipótesis")
        .agg(rango_medio=("rango", "mean"), victorias=("rango", lambda r: int((r == 1).sum())))
        .reset_index()
        .sort_values("rango_medio")
        .round(2)
    )


# --- 4. calidad de las previsiones y FV (solo Desarrollo) --------------------------


def calidad_previsiones(root: Path, zones: Zones) -> pd.DataFrame:
    """Error de GHI (W/m², horas de día) frente a ERA5, en Desarrollo."""
    dev = zones.zonas["desarrollo"]
    loader = L.almacen(root, zones)
    nave = om.NAVE.nombre
    ini, fin = dev.inicio, dev.fin + timedelta(days=1)
    try:
        real = loader.get(om.serie_real(nave), ini, fin)[["ts_utc", "shortwave_radiation"]]
    except KeyError:
        return pd.DataFrame()
    real = real.rename(columns={"shortwave_radiation": "ghi_real"})
    filas = []
    candidatos = [(om.serie_hf(om.MODELO_HF, nave), None)]
    for modelo in (om.MODELO_PRINCIPAL, om.MODELO_SECUNDARIO):
        for n in om.PLAZOS:
            candidatos.append((om.serie_prev(modelo, nave), n))
    for serie, n in candidatos:
        try:
            df = loader.get(serie, ini, fin)
        except KeyError:
            continue
        if n is not None:
            df = df[df["plazo_dias"] == n]
        m = df[["ts_utc", "shortwave_radiation"]].merge(real, on="ts_utc").dropna()
        m = m[(m["ghi_real"] > 0) | (m["shortwave_radiation"] > 0)]
        if m.empty:
            continue
        e = m["shortwave_radiation"] - m["ghi_real"]
        filas.append(
            {
                "previsión": serie + (f" (día {n})" if n else ""),
                "desde": m["ts_utc"].min().tz_convert(TZ_LOCAL).date(),
                "horas": len(m),
                "sesgo": round(float(e.mean()), 1),
                "MAE": round(float(e.abs().mean()), 1),
            }
        )
    return pd.DataFrame(filas)


def rendimiento_fv(root: Path, zones: Zones) -> pd.DataFrame:
    loader = L.almacen(root, zones)
    filas = []
    for anio in (2021, 2022, 2023, 2024, 2025):
        try:
            met = loader.get(om.serie_real(om.NAVE.nombre), f"{anio}-01-01", f"{anio + 1}-01-01")
        except KeyError:
            return pd.DataFrame()
        if met.empty:
            continue
        pot = potencia_fv(met, PLANTA_REFERENCIA)
        filas.append(
            {
                "año": anio,
                "horas": len(met),
                "kWh/kWp (ERA5, 90 kWp sur 15°, inversor 80 kW)": round(
                    rendimiento_especifico(pot, PLANTA_REFERENCIA), 0
                ),
            }
        )
    return pd.DataFrame(filas)


# --- informe -------------------------------------------------------------------------


def escribir_informe(
    root: Path | None = None,
    zones: Zones | None = None,
    destino: Path | None = None,
    *,
    contrastar_corridas: bool = True,
) -> Path:
    exigir_sin_entrenamiento_vivo("auditoría")
    root = Path(root) if root is not None else DATA_ROOT
    zones = zones or load_zones()
    destino = Path(destino) if destino is not None else REPORTS_DIR / "auditoria_datos.md"
    hoy = now_utc().tz_convert(TZ_LOCAL).date()

    cob = cobertura_series(root, zones, hoy)
    raros, trans = (
        omie_horario(root, zones, hoy)
        if omie.SERIE in L.series_disponibles(root)
        else (pd.DataFrame(), pd.DataFrame())
    )
    disp, ejemplos = tabla_disponibilidad(root, zones)
    contraste = contraste_emision() if contrastar_corridas else pd.DataFrame()
    calidad = calidad_previsiones(root, zones)
    fv = rendimiento_fv(root, zones)

    partes = [
        "# Auditoría de datos (Fase 1)\n",
        f"Generado el {iso_utc(now_utc())} con `marea data audit`. Zonas: `{zones.version}`.\n",
        "Reglas: los valores solo se analizan en pre-entrenamiento y Desarrollo. De la caja "
        "(2026-01-01 a 2026-12-13) y del puente (2026-12-14 a 2027-01-03) solo hay conteos "
        "de filas e instantes, leídos con `loader.cobertura` (únicamente la columna `ts_utc`).\n",
        "## 1. Cobertura por serie y zona\n",
        _md_table(cob),
        "## 2. OMIE: días de 23/25 h, días incompletos y paso a 15 min\n",
        "Esperado: 23/24/25 periodos horarios hasta el 30/09/2025 y 92/96/100 cuartos desde "
        "el 01/10/2025. `instantes` = periodos guardados.\n",
        _md_table(raros),
        "Transición a 15 minutos:\n",
        _md_table(trans),
        "Regla de disponibilidad: `available_at` = 13:00 Europe/Madrid de D-1 (estimada; "
        "decisión a las 14:00).\n",
        "## 3. Meteo: qué emisión está disponible a las 14:00 de D-1 (solo Desarrollo)\n",
        "Previous Runs da, para cada hora objetivo t, el valor previsto N días antes "
        "(`previous_dayN`). Emisión estimada = floor_6h(etiqueta) - N días. Regla causal "
        "elegida (conservadora): se suma una incertidumbre de 6 h a la emisión y un retraso "
        "de publicación de 8 h; `available_at` = emisión + 14 h. En el corte de las 14:00 "
        "de D-1 (12:00 o 13:00 UTC) solo son visibles corridas iniciadas hasta las 00 UTC "
        "de D-1 en el peor caso, así que casi todo D sale de `previous_day2` y la primera "
        "hora local de D de `previous_day1`.\n",
        _md_table(disp),
        "Comprobación con el cargador (`as_of(corte).get(latest=True)`) en días sueltos:\n",
        _md_table(ejemplos),
    ]
    if not contraste.empty:
        partes += [
            "### Contraste de la regla de emisión con corridas sueltas\n",
            "Se compara `previous_dayN` de ecmwf_ifs025 con corridas concretas de ecmwf_ifs "
            "(HRES, Single Runs API) bajo cada hipótesis de emisión, en dos ventanas de "
            "Desarrollo. Al ser rejillas distintas el error nunca es cero: es una prueba "
            "comparativa. Rango 1 = la hipótesis con menor error.\n",
            _md_table(resumen_contraste(contraste)),
            "<details><summary>Detalle por ventana, variable y plazo</summary>\n\n",
            _md_table(contraste),
            "</details>\n",
        ]
    partes += [
        "## 4. Calidad de la previsión de GHI frente a ERA5 (Desarrollo, horas de sol)\n",
        "Historical Forecast (HF) pega las primeras horas de cada corrida: no es una "
        "previsión con emisión real y solo sirve para pre-entrenamiento. Aquí se mide su "
        "sesgo frente a las previsiones reales para el experimento del protocolo §4.\n",
        _md_table(calidad),
        "## 5. Comprobación FV (pvlib + ERA5)\n",
        "Rango esperado de la propuesta del banco: 1.500-1.650 kWh/kWp (supuesto a contrastar "
        "con PVGIS).\n",
        _md_table(fv),
    ]
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n".join(partes), encoding="utf-8", newline="\n")
    return destino
