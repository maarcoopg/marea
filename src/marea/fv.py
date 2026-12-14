"""Producción fotovoltaica a partir de irradiancia (pvlib).

Funciones, no parámetros cerrados: la planta (kWp, inclinación, azimut, pérdidas...) la
fija el banco congelado (``banco-v1``). Cadena de cálculo por intervalo:

1. Posición solar en el punto medio del intervalo (la radiación de Open-Meteo es la
   media del intervalo).
2. Irradiancia en el plano (transposición Hay-Davies, albedo fijo) a partir de GHI, DNI
   y DHI.
3. Temperatura de célula (modelo de Faiman) con temperatura y viento a 10 m.
4. Potencia DC PVWatts con coeficiente de temperatura; pérdidas del sistema como factor
   único (al estilo PVGIS, incluye inversor y cableado); recorte por potencia del inversor.

El resultado es la potencia AC media del intervalo (kW). Para pasar a 15 min se repite
constante dentro de la hora (``marea.data.paso.a_paso`` con la potencia como intensiva).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pvlib


@dataclass(frozen=True)
class PlantaFV:
    lat: float
    lon: float
    kwp: float
    inclinacion: float = 15.0  # grados sobre la horizontal
    azimut: float = 180.0  # convención pvlib: 180 = sur
    perdidas: float = 0.14  # fracción
    coef_temp: float = -0.0035  # 1/K
    inversor_kw: float | None = None  # None = sin recorte
    altitud: float = 0.0
    albedo: float = 0.2


def posicion_solar(ts_utc: pd.Series, planta: PlantaFV, intervalo: str = "1h") -> pd.DataFrame:
    medio = pd.DatetimeIndex(ts_utc) + pd.Timedelta(intervalo) / 2
    return pvlib.solarposition.get_solarposition(medio, planta.lat, planta.lon, planta.altitud)


def potencia_fv(
    meteo: pd.DataFrame,
    planta: PlantaFV,
    *,
    intervalo: str = "1h",
    ghi: str = "shortwave_radiation",
    dni: str = "direct_normal_irradiance",
    dhi: str = "diffuse_radiation",
    temperatura: str = "temperature_2m",
    viento_kmh: str = "wind_speed_10m",
) -> pd.DataFrame:
    """Potencia AC media (kW) por intervalo. Conserva ``ts_utc`` y ``available_at``.

    ``meteo`` tiene una fila por intervalo (``ts_utc`` = inicio) con irradiancias en W/m²,
    temperatura en °C y viento en km/h (unidades por defecto de Open-Meteo).
    """
    sol = posicion_solar(meteo["ts_utc"], planta, intervalo)
    idx = sol.index
    dni_extra = pvlib.irradiance.get_extra_radiation(idx)
    values = {
        k: pd.Series(meteo[c].to_numpy(dtype=float), index=idx).fillna(0.0).clip(lower=0.0)
        for k, c in (("ghi", ghi), ("dni", dni), ("dhi", dhi))
    }
    poa = pvlib.irradiance.get_total_irradiance(
        surface_tilt=planta.inclinacion,
        surface_azimuth=planta.azimut,
        solar_zenith=sol["apparent_zenith"],
        solar_azimuth=sol["azimuth"],
        dni=values["dni"],
        ghi=values["ghi"],
        dhi=values["dhi"],
        dni_extra=dni_extra,
        albedo=planta.albedo,
        model="haydavies",
    )["poa_global"].fillna(0.0)
    temp_aire = pd.Series(meteo[temperatura].to_numpy(dtype=float), index=idx)
    viento = pd.Series(meteo[viento_kmh].to_numpy(dtype=float), index=idx) / 3.6
    temp_celula = pvlib.temperature.faiman(poa, temp_aire, viento.fillna(1.0))
    dc_w = pvlib.pvsystem.pvwatts_dc(
        poa, temp_celula, pdc0=planta.kwp * 1000.0, gamma_pdc=planta.coef_temp
    )
    ac_kw = np.asarray(dc_w, dtype=float) * (1.0 - planta.perdidas) / 1000.0
    if planta.inversor_kw is not None:
        ac_kw = np.minimum(ac_kw, planta.inversor_kw)
    ac_kw = np.where(np.isfinite(ac_kw), np.clip(ac_kw, 0.0, None), np.nan)
    # Sin dato de irradiancia → sin dato de potencia (no se inventa un cero).
    sin_dato = meteo[ghi].isna().to_numpy()
    ac_kw[sin_dato] = np.nan
    out = meteo[["ts_utc", *(["available_at"] if "available_at" in meteo else [])]].copy()
    out["potencia_kw"] = ac_kw
    return out.reset_index(drop=True)


def rendimiento_especifico(
    potencia: pd.DataFrame, planta: PlantaFV, intervalo: str = "1h"
) -> float:
    """kWh producidos por kWp en el periodo de ``potencia``."""
    horas = pd.Timedelta(intervalo).total_seconds() / 3600
    return float(potencia["potencia_kw"].sum() * horas / planta.kwp)
