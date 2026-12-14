"""Previsor del planificador montado a partir de una configuración (YAML del experimento).

``PrevisorExperimento`` cumple la interfaz ``marea.lines.previsores.Previsor``: parte de la
persistencia trivial (``PrevisorPersistencia``, que también da flota y estado observado) y
sustituye cada columna por su componente configurado. Si un componente no sabe (NaN), se
queda la persistencia en esos cuartos y se cuenta como respaldo (se publica).

Esquema de la configuración::

    previsores:
      precio:  {tipo: persistencia | semanal | lgbm, ventana_dias, puntos, objetivo}
      fv:      {tipo: persistencia | meteo_pvlib | meteo_pvlib_lgbm, serie, respaldo, ventana_dias}
      t_ext:   {tipo: persistencia | meteo, serie, respaldo}
      consumo: {tipo: persistencia | estacional | lgbm, ventana_dias}
    reentrenamiento: {cadencia: mensual | dias, dias: 30}
"""

from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd

from marea.forecast.base import Cadencia, Componente, Contexto
from marea.forecast.consumo import ConsumoEstacional, ConsumoLGBM
from marea.forecast.meteo import SERIE_PRINCIPAL, SERIE_RESPALDO, FVCorregida, FVMeteo, TempMeteo
from marea.forecast.precio import PrecioLGBM, PrecioSemanal
from marea.lines.previsores import PrevisorPersistencia
from marea.sim.fisica import Estado

COLUMNA = {"precio": "omie", "fv": "fv_kw", "t_ext": "t_ext", "consumo": "base_kw"}
TIPOS = {
    "precio": ("persistencia", "semanal", "lgbm"),
    "fv": ("persistencia", "meteo_pvlib", "meteo_pvlib_lgbm"),
    "t_ext": ("persistencia", "meteo"),
    "consumo": ("persistencia", "estacional", "lgbm"),
}


def cadencia_de(cfg: dict) -> Cadencia:
    r = cfg.get("reentrenamiento") or {}
    return Cadencia(tipo=r.get("cadencia", "mensual"), dias=int(r.get("dias", 30)))


def validar(cfg: dict) -> None:
    prev = cfg.get("previsores")
    if not isinstance(prev, dict):
        raise ValueError("La configuración necesita 'previsores'")
    for var, spec in prev.items():
        if var not in TIPOS:
            raise ValueError(f"Variable desconocida {var!r}; válidas: {list(TIPOS)}")
        tipo = (spec or {}).get("tipo")
        if tipo not in TIPOS[var]:
            raise ValueError(f"{var}: tipo {tipo!r} no válido; válidos: {TIPOS[var]}")
    cadencia_de(cfg)


def componente(var: str, spec: dict, ctx: Contexto, cadencia: Cadencia) -> Componente | None:
    tipo = spec["tipo"]
    serie = spec.get("serie", SERIE_PRINCIPAL)
    respaldo = spec.get("respaldo", SERIE_RESPALDO)
    ventana = int(spec.get("ventana_dias", 365))
    if tipo == "persistencia":
        return None
    if var == "precio":
        if tipo == "semanal":
            return PrecioSemanal(ctx)
        puntos = tuple(spec.get("puntos", ("zaragoza", "madrid", "sevilla", "badajoz")))
        return PrecioLGBM(
            ctx,
            cadencia,
            puntos=puntos,
            ventana_dias=ventana,
            objetivo=spec.get("objetivo", "regression_l1"),
        )
    if var == "fv":
        if tipo == "meteo_pvlib":
            return FVMeteo(ctx, serie, respaldo)
        return FVCorregida(ctx, cadencia, serie=serie, respaldo=respaldo, ventana_dias=ventana)
    if var == "t_ext":
        return TempMeteo(ctx, serie, respaldo)
    if tipo == "estacional":
        return ConsumoEstacional(ctx)
    return ConsumoLGBM(ctx, cadencia, ventana_dias=ventana)


class PrevisorExperimento:
    def __init__(self, nombre: str, ctx: Contexto, componentes: dict[str, Componente]) -> None:
        self.nombre = nombre
        self.ctx = ctx
        self.base = PrevisorPersistencia(ctx.fuente)
        self.componentes = componentes
        self.respaldos: Counter = Counter()
        self.cuartos: Counter = Counter()

    @classmethod
    def desde_config(cls, nombre: str, cfg: dict, ctx: Contexto) -> PrevisorExperimento:
        validar(cfg)
        cad = cadencia_de(cfg)
        comps = {}
        for var, spec in cfg["previsores"].items():
            c = componente(var, spec, ctx, cad)
            if c is not None:
                comps[COLUMNA[var]] = c
        return cls(nombre, ctx, comps)

    def series(self, tau: pd.Timestamp, inicio: pd.Timestamp, fin: pd.Timestamp) -> pd.DataFrame:
        out = self.base.series(tau, inicio, fin).copy()
        for col, comp in self.componentes.items():
            v = np.asarray(comp.prever(tau, out.index), dtype=float)
            nan = ~np.isfinite(v)
            self.cuartos[col] += len(v)
            if nan.any():
                self.respaldos[col] += int(nan.sum())
                v = np.where(nan, out[col].to_numpy(), v)
            out[col] = v
        return out

    def sesiones(self, tau, inicio, fin) -> list:
        return self.base.sesiones(tau, inicio, fin)

    def estado_observado(self, tau, foto: Estado) -> Estado:
        return self.base.estado_observado(tau, foto)

    def artefactos(self) -> list[dict]:
        return [a for c in self.componentes.values() for a in c.artefactos()]

    def resumen_respaldos(self) -> dict:
        return {
            col: {"cuartos": self.cuartos[col], "respaldo": self.respaldos[col]}
            for col in self.componentes
        }
