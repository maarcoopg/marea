"""Meteo de Open-Meteo: verdad (reanálisis), previsiones con emisión y reconstrucción histórica.

Tres productos, cada uno en su serie del almacén:

- ``meteo_real__<punto>``: Archive API, modelo ERA5 (reanálisis). Es la "verdad" con la
  que se simula la FV. ``available_at`` = hora del dato + 6 días (ERA5T se publica con
  ~5 días de retraso; un día de margen).
- ``meteo_prev__<modelo>__<punto>``: Previous Runs API (``<var>_previous_dayN``), una fila
  por hora objetivo y plazo N. Emisión estimada = ``floor_6h(t) - N días`` (corridas cada
  6 h). La auditoría (``marea data audit``) la contrasta con corridas sueltas pero no la
  demuestra con exactitud, así que se usa una cota: ``emision_max_utc`` = estimada +
  ``INCERTIDUMBRE_EMISION`` y ``available_at`` = ``emision_max_utc`` + ``RETRASO_CORRIDA``.
  Con el corte de las 14:00 de D-1, ``as_of(corte).get(latest=True)`` elige así
  ``previous_day2`` para casi todo el día D (``previous_day1`` solo en su primera hora).
- ``meteo_hf__<modelo>__<punto>``: Historical Forecast API (desde 2022). Pega las primeras
  horas de cada corrida: NO es una previsión con fecha de emisión real. Solo para
  pre-entrenamiento y para medir su sesgo frente a Previous Runs en Desarrollo.

Convención horaria: Open-Meteo etiqueta cada hora por su final y la radiación es la media
de la hora anterior. Se guarda ``ts_utc`` = etiqueta - 1 h (inicio del intervalo de la
media de radiación). Temperatura, nubosidad y viento son instantáneos y corresponden al
final del intervalo (``ts_utc + 1 h``).

Licencia: datos CC BY 4.0, "Weather data by Open-Meteo.com"; API gratuita solo para uso
no comercial (ver DATA_SOURCES.md).
"""

from __future__ import annotations

import json
import logging
import time as _time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from marea.config import RAW_ROOT
from marea.data.ingest import http
from marea.timeutils import now_utc

log = logging.getLogger(__name__)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
HISTORICAL_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
SINGLE_RUNS_URL = "https://single-runs-api.open-meteo.com/v1/forecast"


@dataclass(frozen=True)
class Punto:
    nombre: str
    lat: float
    lon: float
    papel: str


# Ubicación de la nave: parámetro del banco (banco-v1, Zaragoza). Los demás puntos solo
# sirven como variables de previsión de precio (sol del sur/oeste y demanda del centro).
NAVE = Punto("zaragoza", 41.65, -0.88, "nave (FV y temperatura); viento del valle del Ebro")
PUNTOS_EXTRA = (
    Punto("sevilla", 37.39, -5.98, "sol"),
    Punto("badajoz", 38.88, -6.97, "sol"),
    Punto("madrid", 40.42, -3.70, "demanda/temperatura"),
)
# Puntos de viento (umbral-v2, 15/12/2026): las grandes zonas eólicas peninsulares que no
# cubre Zaragoza (Galicia, Castilla y León, Castilla-La Mancha, Estrecho). Elegidos por la
# potencia eólica instalada por comunidad, no mirando precios ni EUR de Desarrollo.
PUNTOS_VIENTO = (
    Punto("lugo", 43.01, -7.56, "viento de Galicia"),
    Punto("burgos", 42.34, -3.70, "viento de Castilla y León"),
    Punto("albacete", 38.99, -1.86, "viento de Castilla-La Mancha"),
    Punto("tarifa", 36.01, -5.60, "viento del Estrecho"),
)
PUNTOS = {p.nombre: p for p in (NAVE, *PUNTOS_EXTRA, *PUNTOS_VIENTO)}

VARIABLES = (
    "shortwave_radiation",  # GHI, W/m², media de la hora anterior
    "direct_normal_irradiance",  # DNI
    "diffuse_radiation",  # DHI
    "temperature_2m",
    "cloud_cover",
    "wind_speed_10m",
    "wind_speed_100m",
)
MODELO_REAL = "era5"
MODELO_PRINCIPAL = "ecmwf_ifs025"
MODELO_SECUNDARIO = "icon_eu"
MODELO_HF = "ecmwf_ifs"  # el único con Historical Forecast completo desde 2022 aquí
PLAZOS = (1, 2, 3)
RETRASO_CORRIDA = pd.Timedelta(hours=8)  # emisión → disponible (Open-Meteo dice 4-6 h)
INCERTIDUMBRE_EMISION = pd.Timedelta(hours=6)  # la corrida real podría ser 6 h posterior
RETRASO_REAL = pd.Timedelta(days=6)
PAUSA_S = 0.5


def serie_real(punto: str) -> str:
    return f"meteo_real__{punto}"


def serie_prev(modelo: str, punto: str) -> str:
    return f"meteo_prev__{modelo}__{punto}"


def serie_hf(modelo: str, punto: str) -> str:
    return f"meteo_hf__{modelo}__{punto}"


def raw_dir() -> Path:
    return RAW_ROOT / "openmeteo"


def _chunks(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    while start <= end:
        stop = min(start + timedelta(days=days - 1), end)
        yield start, stop
        start = stop + timedelta(days=1)


def _request(url: str, params: dict[str, Any], cache: Path | None) -> dict[str, Any]:
    if cache is not None and cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    resp = http.get(url, params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"Open-Meteo {resp.status_code}: {resp.text[:300]}")
    payload = resp.json()
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(payload), encoding="utf-8")
    _time.sleep(PAUSA_S)
    return payload


def _labels(payload: dict[str, Any]) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.to_datetime(payload["hourly"]["time"], utc=True))


# --- parseo -------------------------------------------------------------------------


def parse_simple(payload: dict[str, Any], variables: Sequence[str]) -> pd.DataFrame:
    """Respuesta horaria sin plazos → ``ts_utc`` (inicio del intervalo) + variables."""
    labels = _labels(payload)
    hourly = payload["hourly"]
    df = pd.DataFrame({"etiqueta_utc": labels})
    for var in variables:
        df[var] = pd.Series(hourly.get(var, [None] * len(labels)), dtype="float64").to_numpy()
    df["ts_utc"] = df["etiqueta_utc"] - pd.Timedelta(hours=1)
    return df.dropna(subset=list(variables), how="all").reset_index(drop=True)


def emision_previous_run(etiqueta_utc: pd.Series, plazo: pd.Series) -> pd.Series:
    """Corrida de origen de ``<var>_previous_dayN``: ``floor_6h(etiqueta) - N días``."""
    return etiqueta_utc.dt.floor("6h") - pd.to_timedelta(plazo.astype(int), unit="D")


def parse_previous_runs(
    payload: dict[str, Any],
    modelo: str,
    variables: Sequence[str] = VARIABLES,
    plazos: Sequence[int] = PLAZOS,
    descargado_utc: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Formato largo: una fila por hora objetivo y plazo, con emisión y disponibilidad.

    Quita las filas cuya disponibilidad es posterior a la descarga: Open-Meteo rellena
    los plazos que aún no existen con la última corrida, y guardarlos mezclaría emisiones.
    """
    labels = _labels(payload)
    hourly = payload["hourly"]
    descargado = descargado_utc if descargado_utc is not None else now_utc().floor("s")
    frames = []
    for n in plazos:
        f = pd.DataFrame({"etiqueta_utc": labels})
        f["plazo_dias"] = pd.Series(n, index=f.index, dtype="int8")
        for var in variables:
            values = hourly.get(f"{var}_previous_day{n}", [None] * len(labels))
            f[var] = pd.Series(values, dtype="float64").to_numpy()
        frames.append(f.dropna(subset=list(variables), how="all"))
    df = pd.concat(frames, ignore_index=True)
    df["ts_utc"] = df["etiqueta_utc"] - pd.Timedelta(hours=1)
    df["emision_utc"] = emision_previous_run(df["etiqueta_utc"], df["plazo_dias"])
    df["emision_max_utc"] = df["emision_utc"] + INCERTIDUMBRE_EMISION
    df["available_at"] = df["emision_max_utc"] + RETRASO_CORRIDA
    df["modelo"] = modelo
    df["descargado_utc"] = descargado
    df = df[df["available_at"] <= descargado]
    return df.sort_values(["ts_utc", "plazo_dias"]).reset_index(drop=True)


# --- descarga -----------------------------------------------------------------------


def fetch_real(punto: Punto, start: date, end: date) -> pd.DataFrame:
    """ERA5 por años (Archive API)."""
    frames = []
    for first, last in _chunks(start, end, 366):
        cache = raw_dir() / "archive" / f"{MODELO_REAL}_{punto.nombre}_{first}_{last}.json"
        if last >= now_utc().date() - timedelta(days=8):
            cache = None  # datos recientes: aún pueden completarse
        payload = _request(
            ARCHIVE_URL,
            {
                "latitude": punto.lat,
                "longitude": punto.lon,
                "models": MODELO_REAL,
                "hourly": ",".join(VARIABLES),
                "timezone": "UTC",
                "start_date": first.isoformat(),
                "end_date": last.isoformat(),
            },
            cache,
        )
        frames.append(parse_simple(payload, VARIABLES))
    df = pd.concat(frames, ignore_index=True)
    df["available_at"] = df["etiqueta_utc"] + RETRASO_REAL
    df["modelo"] = MODELO_REAL
    df["descargado_utc"] = now_utc().floor("s")
    return df


def fetch_previous_runs(
    punto: Punto, modelo: str, start: date, end: date, plazos: Sequence[int] = PLAZOS
) -> pd.DataFrame:
    """Previous Runs en bloques de 90 días."""
    hourly = [f"{v}_previous_day{n}" for v in VARIABLES for n in plazos]
    frames = []
    for first, last in _chunks(start, end, 90):
        recent = last >= now_utc().date() - timedelta(days=max(plazos) + 2)
        name = f"{modelo}_{punto.nombre}_{first}_{last}.json"
        cache = None if recent else raw_dir() / "previous_runs" / name
        payload = _request(
            PREVIOUS_RUNS_URL,
            {
                "latitude": punto.lat,
                "longitude": punto.lon,
                "models": modelo,
                "hourly": ",".join(hourly),
                "timezone": "UTC",
                "start_date": first.isoformat(),
                "end_date": last.isoformat(),
            },
            cache,
        )
        frames.append(parse_previous_runs(payload, modelo, VARIABLES, plazos))
    return pd.concat(frames, ignore_index=True)


def fetch_historical_forecast(punto: Punto, modelo: str, start: date, end: date) -> pd.DataFrame:
    """Historical Forecast por años. Emisión aproximada: ``floor_6h(etiqueta)``."""
    frames = []
    for first, last in _chunks(start, end, 366):
        cache = raw_dir() / "historical_forecast" / f"{modelo}_{punto.nombre}_{first}_{last}.json"
        payload = _request(
            HISTORICAL_FORECAST_URL,
            {
                "latitude": punto.lat,
                "longitude": punto.lon,
                "models": modelo,
                "hourly": ",".join(VARIABLES),
                "timezone": "UTC",
                "start_date": first.isoformat(),
                "end_date": last.isoformat(),
            },
            cache,
        )
        frames.append(parse_simple(payload, VARIABLES))
    df = pd.concat(frames, ignore_index=True)
    df["emision_aprox_utc"] = df["etiqueta_utc"].dt.floor("6h")
    df["available_at"] = df["emision_aprox_utc"] + RETRASO_CORRIDA
    df["modelo"] = modelo
    df["reconstruccion"] = True
    df["descargado_utc"] = now_utc().floor("s")
    return df


def fetch_single_run(
    punto: Punto, modelo: str, run_utc: pd.Timestamp, variables: Sequence[str], dias: int = 4
) -> pd.DataFrame:
    """Una corrida concreta (Single Runs API). Solo para la auditoría de emisiones."""
    run = pd.Timestamp(run_utc).tz_convert("UTC")
    cache = raw_dir() / "single_runs" / f"{modelo}_{punto.nombre}_{run:%Y%m%dT%H}_{dias}d.json"
    payload = _request(
        SINGLE_RUNS_URL,
        {
            "latitude": punto.lat,
            "longitude": punto.lon,
            "models": modelo,
            "run": run.strftime("%Y-%m-%dT%H:%M"),
            "hourly": ",".join(variables),
            "timezone": "UTC",
            "forecast_days": dias,
        },
        cache,
    )
    df = parse_simple(payload, variables)
    df["emision_utc"] = run
    return df
