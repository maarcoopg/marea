"""Entradas del simulador y del optimizador: series de 15 min alineadas, con tarifa y calendario.

Las mismas funciones sirven para datos reales (ejecución) y para previsiones (plan), así
que el optimizador y el simulador ven exactamente la misma física y los mismos precios.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

import numpy as np
import pandas as pd

from marea.banco import Banco
from marea.config import TZ_LOCAL

DT_H = 0.25  # horas por cuarto
CUARTO = pd.Timedelta("15min")


@dataclass
class Entradas:
    ts: pd.DatetimeIndex  # inicio de cada cuarto, UTC
    omie: np.ndarray  # EUR/kWh
    base_kw: np.ndarray
    fv_kw: np.ndarray
    t_ext: np.ndarray  # grados C
    periodo: np.ndarray
    p_energia: np.ndarray  # EUR/kWh, parte de energía de la compra
    peaje: np.ndarray  # EUR/kWh, peaje + cargo de energía
    p_exc: np.ndarray  # EUR/kWh, valor del excedente
    pmax_imp: np.ndarray  # kW, potencia contratada del periodo
    laborable: np.ndarray
    hora: np.ndarray  # hora local (0-23)
    temporada: np.ndarray
    q_int: np.ndarray  # kW térmicos de carga interna del frío
    cop: np.ndarray

    @property
    def n(self) -> int:
        return len(self.ts)

    @property
    def p_compra(self) -> np.ndarray:
        return self.p_energia + self.peaje

    def tramo(self, i0: int, i1: int) -> Entradas:
        vals = {}
        for f in fields(self):
            v = getattr(self, f.name)
            vals[f.name] = v[i0:i1]
        return Entradas(**vals)

    def posicion(self, ts: pd.Timestamp) -> int:
        """Índice del cuarto que empieza en ``ts`` (o el primero posterior)."""
        return int(self.ts.searchsorted(ts))


def preparar(
    banco: Banco,
    ts: pd.DatetimeIndex,
    *,
    omie_eur_kwh: np.ndarray,
    base_kw: np.ndarray,
    fv_kw: np.ndarray,
    t_ext: np.ndarray,
) -> Entradas:
    ts = pd.DatetimeIndex(ts)
    if ts.tz is None:
        raise ValueError("Índice sin zona horaria")
    ts = ts.tz_convert("UTC")
    n = len(ts)
    for nombre, arr in (("omie", omie_eur_kwh), ("base", base_kw), ("fv", fv_kw), ("t", t_ext)):
        if len(arr) != n:
            raise ValueError(f"{nombre}: {len(arr)} valores para {n} cuartos")
        if np.isnan(np.asarray(arr, dtype=float)).any():
            raise ValueError(f"{nombre}: hay valores vacíos")
    cal = banco.calendario
    local = ts.tz_convert(TZ_LOCAL)
    periodo = cal.periodo(ts)
    laborable = cal.laborable(local)
    hora = np.asarray(local.hour)
    omie = np.asarray(omie_eur_kwh, dtype=float)
    cli = banco.cliente
    t_ext = np.asarray(t_ext, dtype=float)
    if cli.frio is not None:
        q_int = cli.frio.carga_interna(hora, laborable)
        cop = cli.frio.cop(t_ext)
    else:
        q_int = np.zeros(n)
        cop = np.ones(n)
    return Entradas(
        ts=ts,
        omie=omie,
        base_kw=np.asarray(base_kw, dtype=float),
        fv_kw=np.asarray(fv_kw, dtype=float),
        t_ext=t_ext,
        periodo=periodo,
        p_energia=banco.precios.energia(omie),
        peaje=banco.tarifa.energia(ts, periodo),
        p_exc=banco.precios.excedente(omie),
        pmax_imp=np.asarray(cli.potencias_contratadas_kw)[periodo - 1],
        laborable=laborable,
        hora=hora,
        temporada=np.array([cal.temporada_por_mes[m] for m in local.month]),
        q_int=q_int,
        cop=cop,
    )
