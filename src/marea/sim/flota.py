"""Sesiones de carga de la flota (cliente simulado).

Cada furgoneta llega un día laborable por la tarde y sale el siguiente laborable por la
mañana (viernes -> lunes: ventana de fin de semana). Horas y energía se sortean por día y
furgoneta con semillas por rol (las de ``marea.consumo``): generar un rango más corto da
las mismas sesiones. Las horas se redondean al cuarto (llegada hacia arriba, salida hacia
abajo): la furgoneta está conectada en los cuartos completos entre ambas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from marea.banco import Banco
from marea.config import TZ_LOCAL
from marea.consumo import _entropia, _rng


@dataclass(frozen=True)
class Sesion:
    van: int
    llegada: pd.Timestamp  # UTC, inicio del primer cuarto conectado
    salida: pd.Timestamp  # UTC, fin del último cuarto conectado
    energia_kwh: float  # lado batería del vehículo


def _laborable(banco: Banco, d: date) -> bool:
    return bool(banco.calendario.laborable(pd.DatetimeIndex([pd.Timestamp(d)]))[0])


def siguiente_laborable(banco: Banco, d: date) -> date:
    d = d + timedelta(days=1)
    while not _laborable(banco, d):
        d += timedelta(days=1)
    return d


def _instante(d: date, horas: float, *, arriba: bool) -> pd.Timestamp:
    cuartos = horas * 4
    cuartos = int(np.ceil(cuartos - 1e-9)) if arriba else int(np.floor(cuartos + 1e-9))
    local = pd.Timestamp(d, tz=TZ_LOCAL) + pd.Timedelta(minutes=15 * cuartos)
    return local.tz_convert("UTC")


def _truncada(rng: np.random.Generator, p: dict) -> float:
    for _ in range(1000):
        x = rng.normal(p["media"], p["sd"])
        if p["min"] <= x <= p["max"]:
            return float(x)
    return float(np.clip(p["media"], p["min"], p["max"]))


def generar_sesiones(banco: Banco, desde: date, hasta: date, *, semilla: str = "dev") -> list:
    """Sesiones reales cuya llegada cae en los días locales [desde, hasta]."""
    fl = banco.cliente.flota
    if fl is None:
        return []
    entropia = _entropia(semilla)
    out = []
    d = desde
    while d <= hasta:
        if _laborable(banco, d):
            sale = siguiente_laborable(banco, d)
            for v in range(fl.n):
                rng = _rng(entropia, 2, d.toordinal(), v)
                out.append(
                    Sesion(
                        van=v,
                        llegada=_instante(d, _truncada(rng, fl.llegada_h), arriba=True),
                        salida=_instante(sale, _truncada(rng, fl.salida_h), arriba=False),
                        energia_kwh=_truncada(rng, fl.energia_kwh),
                    )
                )
        d += timedelta(days=1)
    return out


def sesiones_esperadas(banco: Banco, desde: date, hasta: date) -> list:
    """Previsión trivial de la flota: horas y energía medias en cada laborable."""
    fl = banco.cliente.flota
    if fl is None:
        return []
    out = []
    d = desde
    while d <= hasta:
        if _laborable(banco, d):
            sale = siguiente_laborable(banco, d)
            for v in range(fl.n):
                out.append(
                    Sesion(
                        van=v,
                        llegada=_instante(d, fl.llegada_h["media"], arriba=True),
                        salida=_instante(sale, fl.salida_h["media"], arriba=False),
                        energia_kwh=float(fl.energia_kwh["media"]),
                    )
                )
        d += timedelta(days=1)
    return out
