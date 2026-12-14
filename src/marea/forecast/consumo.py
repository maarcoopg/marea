"""Previsión de la carga base (kW).

- ``ConsumoEstacional``: para cada día objetivo, el perfil (cuartos de reloj local) del día
  más reciente del MISMO tipo de día español (laborable, sábado, domingo/festivo; festivos
  nacionales y de Aragón, ``marea.consumo.tipo_dia``) que estuviera completo en ``tau``.
- ``ConsumoLGBM``: LightGBM sobre calendario, el valor estacional anterior y la
  temperatura prevista; reentrenado walk-forward.

El consumo observado llega con 15 min de retraso: en ``tau`` (14:00 de D-1) se conoce hasta
esa hora; el último día completo es D-2.

La serie de consumo es, por defecto, la del cliente de la fuente de datos del contexto
(``ctx.fuente.series["consumo"]``): ``consumo_base_dev`` en Desarrollo y en el modo simulado,
``consumo_base_vivo`` en el vivo. Hasta la versión ``vivo-E7`` el valor por defecto era fijo
(``consumo_base_dev``) y el vivo aprendía del cliente de Desarrollo (docs/limitaciones.md).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from marea.config import TZ_LOCAL
from marea.consumo import tipo_dia
from marea.forecast.base import (
    LGBM_PULSO,
    Cadencia,
    Contexto,
    Reentrenable,
    cuarto_del_dia,
    decision,
    dia_local,
    lgbm,
)
from marea.forecast.meteo import SERIE_PRINCIPAL, SERIE_RESPALDO, MeteoPrevista

TIPO_COD = {"laborable": 0, "sabado": 1, "festivo": 2}


def _cuartos_esperados(dias: pd.DatetimeIndex) -> np.ndarray:
    ini = dias.tz_localize(TZ_LOCAL)
    fin = (dias + pd.Timedelta(days=1)).tz_localize(TZ_LOCAL)
    return np.asarray((fin - ini) // pd.Timedelta("15min"))


class TablaDiaria:
    """Perfil de cada día local (96 cuartos de reloj), si está completo y cuándo lo estuvo."""

    def __init__(self, filas: pd.DataFrame, columna: str, escala: float = 1.0) -> None:
        df = filas.drop_duplicates("ts_utc", keep="first")  # primera publicación: causal
        dia = dia_local(df["ts_utc"])
        q = cuarto_del_dia(pd.DatetimeIndex(df["ts_utc"]))
        tabla = (
            pd.DataFrame({"dia": dia.to_numpy(), "q": q, "v": df[columna].to_numpy() * escala})
            .groupby(["dia", "q"])["v"]
            .mean()
            .unstack("q")
            .reindex(columns=range(96))
        )
        g = pd.DataFrame(
            {"dia": dia.to_numpy(), "a": df["available_at"].to_numpy(), "v": df[columna].to_numpy()}
        ).groupby("dia")
        n = g["v"].count().reindex(tabla.index)
        self.dias = pd.DatetimeIndex(tabla.index)
        completo = (n.to_numpy() == _cuartos_esperados(self.dias)) & (
            tabla.isna().sum(axis=1).to_numpy() <= 4  # 23 h: falta la hora del cambio
        )
        self.perfiles = tabla.ffill(axis=1).bfill(axis=1).to_numpy()
        self.disponible = pd.DatetimeIndex(g["a"].max().reindex(tabla.index))
        self.completo = completo
        self.tipos = np.asarray(tipo_dia(self.dias))

    def ultimo(self, objetivo: pd.Timestamp, tau: pd.Timestamp) -> int | None:
        """Posición del día más reciente del tipo de ``objetivo`` completo en ``tau``."""
        tipo = tipo_dia(pd.DatetimeIndex([objetivo]))[0]
        ok = (
            self.completo & (self.disponible <= tau) & (self.dias < objetivo) & (self.tipos == tipo)
        )
        pos = np.flatnonzero(ok)
        return int(pos[-1]) if len(pos) else None


def serie_consumo(ctx: Contexto) -> str:
    """Serie de consumo del cliente que sirve la fuente de datos (dev, vivo o caja)."""
    return ctx.fuente.series["consumo"]


class ConsumoEstacional:
    columna = "base_kw"

    def __init__(self, ctx: Contexto, serie: str | None = None) -> None:
        self.nombre = "consumo_estacional_tipo_dia"
        self.ctx, self.serie = ctx, serie or serie_consumo(ctx)
        self._tabla: TablaDiaria | None = None

    @property
    def tabla(self) -> TablaDiaria:
        if self._tabla is None:
            escala = self.ctx.banco.cliente.carga_base_media_kw
            self._tabla = TablaDiaria(self.ctx.filas(self.serie), "consumo_pu", escala)
        return self._tabla

    def estacional(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        dias = dia_local(idx).to_numpy()
        q = cuarto_del_dia(idx)
        out = np.full(len(idx), np.nan)
        for d in np.unique(dias):
            pos = self.tabla.ultimo(pd.Timestamp(d), tau)
            if pos is not None:
                sel = dias == d
                out[sel] = self.tabla.perfiles[pos][q[sel]]
        return out

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        # La tabla se construye con todas las filas, pero ``ultimo`` exige disponible <= tau.
        return self.estacional(tau, pd.DatetimeIndex(idx))

    def artefactos(self) -> list[dict]:
        return []


def _variables_consumo(idx: pd.DatetimeIndex, estacional, temp) -> pd.DataFrame:
    local = pd.DatetimeIndex(idx).tz_convert(TZ_LOCAL)
    tipos = tipo_dia(dia_local(idx))
    return pd.DataFrame(
        {
            "cuarto": cuarto_del_dia(idx),
            "tipo": [TIPO_COD[t] for t in tipos],
            "dow": np.asarray(local.day_of_week),
            "mes": np.asarray(local.month),
            "estacional": estacional,
            "temp": temp,
        }
    )


class ConsumoLGBM(Reentrenable):
    columna = "base_kw"
    min_filas = 96 * 28

    def __init__(
        self,
        ctx: Contexto,
        cadencia: Cadencia,
        *,
        serie: str | None = None,
        meteo: str = SERIE_PRINCIPAL,
        respaldo: str | None = SERIE_RESPALDO,
        ventana_dias: int = 365,
        params: dict | None = None,
    ) -> None:
        super().__init__(ctx, cadencia)
        self.nombre = "consumo_lgbm"
        self.est = ConsumoEstacional(ctx, serie)
        self.meteo = MeteoPrevista(ctx, meteo, respaldo)
        self.ventana = pd.Timedelta(days=ventana_dias)
        self.params = dict(params or LGBM_PULSO)

    def parametros(self) -> dict:
        return {"ventana_dias": self.ventana.days, **self.params}

    def tabla(self, corte: pd.Timestamp) -> pd.DataFrame:
        t = self.est.tabla
        ok = t.completo & (t.disponible <= corte) & (t.disponible >= corte - self.ventana)
        temp_h = self.meteo.por_horizonte(1, corte)
        partes = []
        for pos in np.flatnonzero(ok):
            dia = t.dias[pos]
            tau_d = decision(dia.date())
            ref = t.ultimo(dia, tau_d)
            if ref is None:
                continue
            ini = dia.tz_localize(TZ_LOCAL).tz_convert("UTC")
            fin = (dia + pd.Timedelta(days=1)).tz_localize(TZ_LOCAL).tz_convert("UTC")
            idx = pd.date_range(ini, fin, freq="15min", inclusive="left")
            q = cuarto_del_dia(idx)
            horas = temp_h.reindex(idx.floor("h"))
            x = _variables_consumo(idx, t.perfiles[ref][q], horas["temperature_2m"].to_numpy())
            x["y"] = t.perfiles[pos][q]
            x["ts_utc"] = idx
            disp = pd.Series(horas["available_at"].to_numpy(), dtype="datetime64[ns, UTC]")
            x["disponible"] = disp.fillna(t.disponible[pos]).clip(lower=t.disponible[pos])
            partes.append(x)
        if not partes:
            return pd.DataFrame(columns=["ts_utc", "y", "disponible"])
        return pd.concat(partes, ignore_index=True)

    def ajustar(self, tabla: pd.DataFrame):
        x = tabla.drop(columns=["y", "ts_utc", "disponible"])
        return lgbm(self.params, objetivo="regression").fit(x, tabla["y"])

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
        self.asegurar(tau)
        idx = pd.DatetimeIndex(idx)
        est = self.est.estacional(tau, idx)
        if self.modelo is None:
            return est
        horas = pd.date_range(idx[0].floor("h"), idx[-1].floor("h"), freq="h")
        temp = self.meteo.en(tau, horas)["temperature_2m"].reindex(idx.floor("h")).to_numpy()
        pred = self.modelo.predict(_variables_consumo(idx, est, temp))
        return np.where(np.isnan(est), np.nan, np.clip(pred, 0.0, None))
