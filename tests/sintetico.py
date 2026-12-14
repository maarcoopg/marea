"""Series sintéticas con el formato del almacén (para pruebas sin datos reales).

Se sirven con ``DataLoader(MemoryBackend(...))``: el backtest de prueba usa exactamente
el mismo camino (cargador, zonas, ``as_of``) que el real.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from marea.data.loader import DataLoader, MemoryBackend

SERIES = {"precio": "omie_precio", "meteo": "meteo_real__zaragoza", "consumo": "consumo_base_dev"}


def frames(desde: str, hasta: str, *, semilla: int = 7) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(semilla)
    h = pd.date_range(
        pd.Timestamp(desde, tz="Europe/Madrid"),
        pd.Timestamp(hasta, tz="Europe/Madrid"),
        freq="1h",
        inclusive="left",
    ).tz_convert("UTC")
    local = h.tz_convert("Europe/Madrid")
    hora = np.asarray(local.hour)
    dias = np.asarray(local.normalize().tz_localize(None))
    _, dia_id = np.unique(dias, return_inverse=True)
    nivel = 60 + 25 * rng.standard_normal(dia_id.max() + 1)
    # Precio con valle nocturno y a mediodía y punta de tarde (EUR/MWh).
    forma = 25 * np.cos(2 * np.pi * (hora - 20) / 24) - 15 * np.exp(-((hora - 14) ** 2) / 6)
    precio = np.round(nivel[dia_id] + forma + 5 * rng.standard_normal(len(h)), 2)
    publicado = (local.normalize() - pd.Timedelta(days=1) + pd.Timedelta(hours=13)).tz_convert(
        "UTC"
    )
    omie = pd.DataFrame(
        {
            "ts_utc": h,
            "available_at": publicado,
            "precio_es": precio,
            "resolucion_min": np.int16(60),
        }
    )
    nubes = rng.uniform(0.3, 1.0, dia_id.max() + 1)
    ghi = np.clip(850 * np.sin(np.pi * (hora + 0.5 - 7) / 13), 0, None) * nubes[dia_id]
    meteo = pd.DataFrame(
        {
            "ts_utc": h,
            "available_at": h + pd.Timedelta(days=6),
            "shortwave_radiation": ghi,
            "direct_normal_irradiance": 0.9 * ghi,
            "diffuse_radiation": 0.3 * ghi,
            "temperature_2m": 16 + 8 * np.sin(np.pi * (hora - 9) / 12),
            "wind_speed_10m": 10.0,
        }
    )
    q = pd.date_range(h[0], h[-1] + pd.Timedelta("1h"), freq="15min", inclusive="left")
    lq = q.tz_convert("Europe/Madrid")
    lab = (np.asarray(lq.day_of_week) < 5) & (np.asarray(lq.hour) >= 7) & (np.asarray(lq.hour) < 19)
    pu = np.where(lab, 1.9, 0.5) * (1 + 0.05 * rng.standard_normal(len(q)))
    consumo = pd.DataFrame(
        {"ts_utc": q, "available_at": q + pd.Timedelta("15min"), "consumo_pu": pu}
    )
    return {SERIES["precio"]: omie, SERIES["meteo"]: meteo, SERIES["consumo"]: consumo}


def loader(desde: str, hasta: str, zones=None, **kw) -> DataLoader:
    return DataLoader(MemoryBackend(frames(desde, hasta, **kw)), zones, cache=True)
