"""Previsión del precio OMIE (columna ``omie``, EUR/kWh).

El precio de D ya está publicado en ``tau`` (subasta diaria, ~13:00 de D-1): nunca se
prevé, se usa el publicado. Solo se prevén los cuartos aún no publicados (D+1).

- ``PrecioSemanal``: mismo cuarto 7 días antes (si estaba publicado en ``tau``).
- ``PrecioLGBM``: LightGBM directo para D+1 (horizonte 2), horario, con lags disponibles en
  ``tau`` (D, D-1, D-6 respecto a D+1, medias del último día y de 7 días publicados),
  calendario español y meteo prevista de varios puntos (viento a 100 m, radiación y
  temperatura). Las tablas de entrenamiento reconstruyen, para cada día pasado, lo que se
  sabía en su propia decisión (14:00 de D-1), y solo usan precios ya publicados en el
  reajuste. Hiperparámetros: los congelados de Pulso (no se ajustan con marea).
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from marea.config import TZ_LOCAL
from marea.consumo import tipo_dia
from marea.forecast.base import (
    LGBM_PULSO,
    Cadencia,
    Contexto,
    Reentrenable,
    corte_horizonte,
    dia_local,
    lgbm,
)
from marea.forecast.consumo import TIPO_COD
from marea.forecast.meteo import MeteoPrevista

SERIE_PRECIO = "omie_precio"
PUNTOS = ("zaragoza", "madrid", "sevilla", "badajoz")
VARIABLES_METEO = ("wind_speed_100m", "shortwave_radiation", "temperature_2m")


def publicado(ctx: Contexto, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
    """Precio (EUR/kWh) de los cuartos ``idx`` ya publicado en ``tau``; NaN si no."""
    idx = pd.DatetimeIndex(idx)
    df = ctx.ultima(SERIE_PRECIO, tau, idx[0].floor("h"), idx[-1] + pd.Timedelta("15min"))
    if df.empty:
        return np.full(len(idx), np.nan)
    # Filas horarias o de 15 min: cada cuarto toma la fila que lo contiene.
    res = pd.to_timedelta(df["resolucion_min"].astype(int), unit="min")
    ini = pd.DatetimeIndex(df["ts_utc"])
    out = np.full(len(idx), np.nan)
    pos = ini.searchsorted(idx, side="right") - 1
    ok = pos >= 0
    fin = (ini + pd.TimedeltaIndex(res)).to_numpy()
    ok[ok] = idx.to_numpy()[ok] < fin[pos[ok]]
    out[ok] = df["precio_es"].to_numpy()[pos[ok]] / 1000.0
    return out


class PrecioSemanal:
    columna = "omie"

    def __init__(self, ctx: Contexto) -> None:
        self.nombre = "precio_semanal"
        self.ctx = ctx

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        idx = pd.DatetimeIndex(idx)
        out = publicado(self.ctx, tau, idx)
        falta = np.isnan(out)
        if falta.any():
            out[falta] = publicado(self.ctx, tau, idx[falta] - pd.Timedelta(days=7))
        return out

    def artefactos(self) -> list[dict]:
        return []


class TablaPrecio:
    """Precio horario (primera publicación, EUR/MWh) y su disponibilidad; medias diarias."""

    def __init__(self, filas: pd.DataFrame) -> None:
        df = filas.drop_duplicates("ts_utc", keep="first")
        hora = pd.DatetimeIndex(df["ts_utc"]).floor("h")
        g = pd.DataFrame(
            {"h": hora, "p": df["precio_es"].to_numpy(), "a": df["available_at"].to_numpy()}
        ).groupby("h")
        self.horario = pd.DataFrame({"precio": g["p"].mean(), "disponible": g["a"].max()})
        self.horario.index = pd.DatetimeIndex(self.horario.index)
        self.horario["disponible"] = pd.to_datetime(self.horario["disponible"], utc=True)
        dia = dia_local(self.horario.index).to_numpy()
        d = pd.DataFrame(
            {"dia": dia, "p": self.horario["precio"].to_numpy(), "a": self.horario["disponible"]}
        ).groupby("dia")
        self.diario = pd.DataFrame({"media": d["p"].mean(), "disponible": d["a"].max()})
        disp = pd.DatetimeIndex(self.diario["disponible"]).as_unit("ns").asi8
        self._disp_acum = np.maximum.accumulate(disp)

    def lag(self, t: pd.DatetimeIndex, dias: int, corte: np.ndarray) -> np.ndarray:
        """Precio de ``t - dias`` si estaba publicado en ``corte`` (ns UTC por fila)."""
        h = self.horario.reindex(t - pd.Timedelta(days=dias))
        disp = pd.DatetimeIndex(h["disponible"]).as_unit("ns").asi8
        ok = h["disponible"].notna().to_numpy() & (disp <= corte)
        return np.where(ok, h["precio"].to_numpy(), np.nan)

    def medias(self, corte: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Media del último día publicado y de los 7 últimos, por instante de corte."""
        pos = np.searchsorted(self._disp_acum, corte, side="right") - 1
        m = self.diario["media"].to_numpy()
        acum = np.concatenate([[0.0], np.cumsum(m)])
        ok = pos >= 0
        ult = np.where(ok, m[np.clip(pos, 0, None)], np.nan)
        lo = np.clip(pos - 6, 0, None)
        n = pos - lo + 1
        m7 = np.where(ok, (acum[np.clip(pos + 1, 0, None)] - acum[lo]) / np.maximum(n, 1), np.nan)
        return ult, m7


def _calendario(t: pd.DatetimeIndex) -> dict:
    local = t.tz_convert(TZ_LOCAL)
    doy = np.asarray(local.day_of_year)
    return {
        "hora": np.asarray(local.hour),
        "dow": np.asarray(local.day_of_week),
        "tipo": np.array([TIPO_COD[x] for x in tipo_dia(dia_local(t))]),
        "mes": np.asarray(local.month),
        "doy_sin": np.sin(2 * np.pi * doy / 365.25),
        "doy_cos": np.cos(2 * np.pi * doy / 365.25),
    }


class PrecioLGBM(Reentrenable):
    columna = "omie"
    min_filas = 24 * 60

    def __init__(
        self,
        ctx: Contexto,
        cadencia: Cadencia,
        *,
        puntos: tuple[str, ...] = PUNTOS,
        modelo_meteo: str = "ecmwf_ifs025",
        ventana_dias: int = 365,
        params: dict | None = None,
        objetivo: str = "regression_l1",
    ) -> None:
        super().__init__(ctx, cadencia)
        self.nombre = "precio_lgbm_d1"
        self.ventana = pd.Timedelta(days=ventana_dias)
        self.params = dict(params or LGBM_PULSO)
        self.objetivo = objetivo
        self.meteo = {p: MeteoPrevista(ctx, f"meteo_prev__{modelo_meteo}__{p}") for p in puntos}
        self._tabla: TablaPrecio | None = None

    def parametros(self) -> dict:
        return {
            "ventana_dias": self.ventana.days,
            "objetivo": self.objetivo,
            "puntos": list(self.meteo),
            **self.params,
        }

    @property
    def precios(self) -> TablaPrecio:
        if self._tabla is None:
            self._tabla = TablaPrecio(self.ctx.filas(SERIE_PRECIO))
        return self._tabla

    def variables(self, t: pd.DatetimeIndex, corte: np.ndarray, meteo: dict) -> pd.DataFrame:
        tp = self.precios
        x = {f"p_lag{k}": tp.lag(t, k, corte) for k in (1, 2, 7)}
        x["p_media_ult"], x["p_media_7d"] = tp.medias(corte)
        x.update(_calendario(t))
        vientos, rads = [], []
        for p, m in meteo.items():
            for v in VARIABLES_METEO:
                x[f"{p}_{v}"] = m[v].to_numpy()
            vientos.append(m["wind_speed_100m"].to_numpy())
            rads.append(m["shortwave_radiation"].to_numpy())
        if meteo:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                x["viento_medio"] = np.nanmean(np.vstack(vientos), axis=0)
                x["radiacion_media"] = np.nanmean(np.vstack(rads), axis=0)
        return pd.DataFrame(x, index=t)

    def tabla(self, corte: pd.Timestamp) -> pd.DataFrame:
        h = self.precios.horario
        h = h[(h["disponible"] <= corte) & (h.index >= corte - self.ventana)]
        if h.empty:
            return pd.DataFrame(columns=["ts_utc", "y", "disponible"])
        t = pd.DatetimeIndex(h.index)
        cortes = corte_horizonte(t, 2)
        meteo, disp_m = {}, []
        for p, m in self.meteo.items():
            sel = m.por_horizonte(2, corte).reindex(t)
            meteo[p] = sel
            disp_m.append(sel["available_at"])
        x = self.variables(t, pd.DatetimeIndex(cortes).as_unit("ns").asi8, meteo)
        x["y"] = h["precio"].to_numpy()
        x["ts_utc"] = t
        disp = pd.concat([h["disponible"], *disp_m], axis=1).max(axis=1)
        x = x.reset_index(drop=True)
        x["disponible"] = pd.DatetimeIndex(disp)
        return x

    def ajustar(self, tabla: pd.DataFrame):
        x = tabla.drop(columns=["y", "ts_utc", "disponible"])
        return lgbm(self.params, objetivo=self.objetivo).fit(x, tabla["y"])

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        idx = pd.DatetimeIndex(idx)
        out = publicado(self.ctx, tau, idx)
        falta = np.isnan(out)
        if not falta.any():
            return out
        self.asegurar(tau)
        if self.modelo is None:
            return out
        horas = pd.DatetimeIndex(np.unique(idx[falta].floor("h")))
        meteo = {p: m.en(tau, horas) for p, m in self.meteo.items()}
        corte = np.full(len(horas), tau.as_unit("ns").value)
        pred = pd.Series(self.modelo.predict(self.variables(horas, corte, meteo)), index=horas)
        out[falta] = pred.reindex(idx[falta].floor("h")).to_numpy() / 1000.0
        return out
