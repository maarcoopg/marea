"""FV y temperatura desde la meteo PREVISTA (Open-Meteo Previous Runs), con pvlib.

Regla causal (Fase 1, PROTOCOLO §0.10): cada fila de ``meteo_prev__*`` lleva su emisión y
su ``available_at`` (emisión + 14 h). Al decidir en ``tau`` se usa, para cada hora, la
emisión más reciente con ``available_at <= tau`` (plazo 2 para D, 3 para D+1). Si la serie
principal no tiene dato en una hora (p. ej. radiación ECMWF antes del 06/03/2024) se usa la
de respaldo; si tampoco, NaN y el previsor combinado tira de la persistencia.

- ``FVMeteo``: potencia AC con la cadena pvlib del banco (misma que la FV "real", que sale
  de ERA5) aplicada a la meteo prevista.
- ``TempMeteo``: temperatura a 2 m prevista.
- ``FVCorregida``: ``FVMeteo`` + residuo aprendido con LightGBM frente a la FV "real"
  (pvlib sobre ERA5). Las etiquetas respetan el retraso real de ERA5 (~6 días): solo
  entran horas con ``available_at <= tau`` del reajuste.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from marea.config import TZ_LOCAL
from marea.forecast.base import (
    LGBM_PULSO,
    Cadencia,
    Contexto,
    Reentrenable,
    a_cuartos,
    horizonte_de,
    lgbm,
    seleccion_horizonte,
)
from marea.fv import potencia_fv

COLUMNAS_METEO = (
    "shortwave_radiation",
    "direct_normal_irradiance",
    "diffuse_radiation",
    "temperature_2m",
    "cloud_cover",
    "wind_speed_10m",
    "wind_speed_100m",
)
SERIE_PRINCIPAL = "meteo_prev__ecmwf_ifs025__zaragoza"
SERIE_RESPALDO = "meteo_prev__icon_eu__zaragoza"


def _horas(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(idx)
    return pd.date_range(idx[0].floor("h"), idx[-1].floor("h"), freq="h")


def _rellenar(principal: pd.DataFrame, respaldo: pd.DataFrame | None) -> pd.DataFrame:
    if respaldo is None:
        return principal
    out = principal.copy()
    for c in COLUMNAS_METEO:
        if c in out and c in respaldo:
            out[c] = out[c].fillna(respaldo[c])
    # La radiación va en bloque: si falta la GHI principal, las tres del respaldo.
    sin_ghi = principal["shortwave_radiation"].isna()
    for c in ("shortwave_radiation", "direct_normal_irradiance", "diffuse_radiation"):
        out.loc[sin_ghi, c] = respaldo.loc[sin_ghi, c]
    return out


class MeteoPrevista:
    """Meteo prevista horaria (inicio de hora UTC) tal y como se conocía en ``tau``."""

    def __init__(self, ctx: Contexto, serie: str, respaldo: str | None = None) -> None:
        self.ctx, self.serie, self.respaldo = ctx, serie, respaldo
        self._memo: tuple | None = None

    def en(self, tau: pd.Timestamp, horas: pd.DatetimeIndex) -> pd.DataFrame:
        clave = (tau, horas[0], horas[-1], len(horas))
        if self._memo is not None and self._memo[0] == clave:
            return self._memo[1]
        fin = horas[-1] + pd.Timedelta("1h")

        def leer(serie: str) -> pd.DataFrame:
            df = self.ctx.ultima(serie, tau, horas[0], fin)
            return df.set_index("ts_utc").reindex(horas)

        out = _rellenar(leer(self.serie), leer(self.respaldo) if self.respaldo else None)
        self._memo = (clave, out)
        return out

    def por_horizonte(self, horizonte: int, corte: pd.Timestamp) -> pd.DataFrame:
        """Histórico: cada hora con la emisión disponible al decidir a ``horizonte`` días."""

        def sel(serie: str) -> pd.DataFrame:
            return seleccion_horizonte(self.ctx.filas(serie), horizonte, corte).set_index("ts_utc")

        prin = sel(self.serie)
        if not self.respaldo:
            return prin
        resp = sel(self.respaldo)
        horas = prin.index.union(resp.index)
        out = _rellenar(prin.reindex(horas), resp.reindex(horas))
        disp = pd.concat(
            [prin["available_at"].reindex(horas), resp["available_at"].reindex(horas)], axis=1
        ).max(axis=1)
        return out.assign(available_at=disp)


def fv_desde_meteo(meteo: pd.DataFrame, planta) -> pd.Series:
    """Potencia AC horaria (kW) con pvlib; NaN donde no hay irradiancia."""
    df = meteo.drop(columns=["ts_utc"], errors="ignore").reset_index(drop=True)
    df.insert(0, "ts_utc", pd.DatetimeIndex(meteo.index))
    fv = potencia_fv(df, planta, intervalo="1h")
    return pd.Series(fv["potencia_kw"].to_numpy(), index=pd.DatetimeIndex(df["ts_utc"]))


class FVMeteo:
    columna = "fv_kw"

    def __init__(
        self, ctx: Contexto, serie: str = SERIE_PRINCIPAL, respaldo: str | None = SERIE_RESPALDO
    ) -> None:
        self.nombre = "fv_meteo_pvlib"
        self.ctx = ctx
        self.meteo = MeteoPrevista(ctx, serie, respaldo)
        self.planta = ctx.banco.cliente.planta

    def horario(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> pd.Series:
        return fv_desde_meteo(self.meteo.en(tau, _horas(idx)), self.planta)

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        return a_cuartos(self.horario(tau, idx), idx)

    def artefactos(self) -> list[dict]:
        return []


class TempMeteo:
    columna = "t_ext"

    def __init__(
        self, ctx: Contexto, serie: str = SERIE_PRINCIPAL, respaldo: str | None = SERIE_RESPALDO
    ) -> None:
        self.nombre = "t_ext_meteo"
        self.meteo = MeteoPrevista(ctx, serie, respaldo)

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        return a_cuartos(self.meteo.en(tau, _horas(idx))["temperature_2m"], idx)

    def artefactos(self) -> list[dict]:
        return []


def _variables_fv(meteo: pd.DataFrame, fv: pd.Series, horizonte) -> pd.DataFrame:
    local = pd.DatetimeIndex(meteo.index).tz_convert(TZ_LOCAL)
    doy = np.asarray(local.day_of_year)
    return pd.DataFrame(
        {
            "fv_pvlib": fv.to_numpy(),
            "ghi": meteo["shortwave_radiation"].to_numpy(),
            "nubes": meteo["cloud_cover"].to_numpy(),
            "temp": meteo["temperature_2m"].to_numpy(),
            "hora": np.asarray(local.hour),
            "doy_sin": np.sin(2 * np.pi * doy / 365.25),
            "doy_cos": np.cos(2 * np.pi * doy / 365.25),
            "horizonte": horizonte,
        },
        index=meteo.index,
    )


class FVCorregida(Reentrenable):
    """FV pvlib + corrección LightGBM del residuo frente a la FV observada (ERA5)."""

    columna = "fv_kw"
    min_filas = 24 * 30

    def __init__(
        self,
        ctx: Contexto,
        cadencia: Cadencia,
        *,
        serie: str = SERIE_PRINCIPAL,
        respaldo: str | None = SERIE_RESPALDO,
        serie_real: str = "meteo_real__zaragoza",
        ventana_dias: int = 365,
        params: dict | None = None,
    ) -> None:
        super().__init__(ctx, cadencia)
        self.nombre = "fv_corregida_lgbm"
        self.base = FVMeteo(ctx, serie, respaldo)
        self.serie_real = serie_real
        self.ventana = pd.Timedelta(days=ventana_dias)
        self.params = dict(params or LGBM_PULSO)

    def parametros(self) -> dict:
        return {"ventana_dias": self.ventana.days, **self.params}

    def tabla(self, corte: pd.Timestamp) -> pd.DataFrame:
        real = self.ctx.filas(self.serie_real)
        real = real[(real["available_at"] <= corte) & (real["ts_utc"] >= corte - self.ventana)]
        real = real.drop_duplicates("ts_utc", keep="last").set_index("ts_utc")
        if real.empty:
            return pd.DataFrame(columns=["ts_utc", "y", "disponible"])
        y = fv_desde_meteo(real, self.base.planta)
        partes = []
        for h in (1, 2):
            prev = self.base.meteo.por_horizonte(h, corte).reindex(real.index)
            fv = fv_desde_meteo(prev.drop(columns="available_at"), self.base.planta)
            x = _variables_fv(prev, fv, h)
            x["y"] = (y - fv).to_numpy()
            x["ts_utc"] = real.index
            x["disponible"] = pd.concat([real["available_at"], prev["available_at"]], axis=1).max(
                axis=1
            )
            partes.append(x[np.isfinite(x["y"]) & np.isfinite(x["fv_pvlib"])])
        return pd.concat(partes, ignore_index=True)

    def ajustar(self, tabla: pd.DataFrame):
        x = tabla.drop(columns=["y", "ts_utc", "disponible"])
        return lgbm(self.params, objetivo="regression").fit(x, tabla["y"])

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        self.asegurar(tau)
        horas = _horas(idx)
        meteo = self.base.meteo.en(tau, horas)
        fv = fv_desde_meteo(meteo, self.base.planta)
        if self.modelo is None:
            return a_cuartos(fv, idx)
        x = _variables_fv(meteo, fv, horizonte_de(tau, horas))
        corr = fv.to_numpy() + self.modelo.predict(x)
        tope = self.base.planta.inversor_kw or self.base.planta.kwp
        corr = np.where(np.isfinite(fv.to_numpy()), np.clip(corr, 0.0, tope), np.nan)
        corr = np.where(fv.to_numpy() <= 0.0, 0.0, corr)  # de noche no se inventa sol
        return a_cuartos(pd.Series(corr, index=horas), idx)
