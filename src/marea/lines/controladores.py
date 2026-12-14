"""Controladores para el simulador: control por defecto (A, B), regla C, regla C2 y plan (D, E).

Los controles basados en reglas son reactivos (como un inversor o un termostato reales):
ven el estado y la medida del cuarto actual, nunca el futuro. C2 además usa los precios
del día D, ya publicados a las 14:00 de D-1 (PROTOCOLO §0.14).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import numpy as np
import pandas as pd

from marea.banco import Banco
from marea.config import TZ_LOCAL
from marea.sim.entradas import DT_H, Entradas
from marea.sim.fisica import Estado


class _Termostato:
    """Todo/nada a potencia máxima con histéresis alrededor de una consigna."""

    def __init__(self, banco: Banco, histeresis: float) -> None:
        self.fr = banco.cliente.frio
        self.h = histeresis
        self.encendido = False

    def potencia(self, t: float, consigna: float) -> float:
        if t >= consigna + self.h:
            self.encendido = True
        elif t <= consigna - self.h:
            self.encendido = False
        return self.fr.compresor_kw if self.encendido else 0.0


class ControlPorDefecto:
    """Líneas A y B: termostato a 2 °C y flota cargando al llegar; sin batería."""

    def __init__(self, banco: Banco) -> None:
        cfg = banco.reglas["por_defecto"]["frio"]
        self.consigna = cfg["consigna_c"]
        self.termo = _Termostato(banco, cfg["histeresis_c"]) if banco.cliente.frio else None
        self.fl = banco.cliente.flota

    def cargas(self, k: int, ent: Entradas, estado: Estado):
        p = self.termo.potencia(estado.t_frio, self.consigna) if self.termo else 0.0
        ve = {v: self.fl.cargador_kw for v in estado.ve} if self.fl else {}
        return p, ve

    def bateria(self, k, ent, estado, neto_kw) -> float:
        return 0.0


class ReglaC:
    """Regla de instalador (banco, regla_C): TOU por calendario, sin precios ni previsión."""

    def __init__(self, banco: Banco) -> None:
        r = banco.reglas["regla_C"]
        self.rb, self.rf = r["bateria"], r["frio"]
        self.inicio_flota = int(r["flota"]["inicio_h"])
        self.bat = banco.cliente.bateria
        self.fl = banco.cliente.flota
        self.termo = _Termostato(banco, self.rf["histeresis_c"]) if banco.cliente.frio else None

    def _consigna_frio(self, k: int, ent: Entradas) -> float:
        h = ent.hora[k]
        p0, p1 = self.rf["punta_horas"]
        if ent.periodo[k] == 6:
            return self.rf["consigna_p6_c"]
        if ent.laborable[k] and p0 <= h < p1:
            return self.rf["consigna_punta_c"]
        return self.rf["consigna_resto_c"]

    def _flota(self, k: int, ent: Entradas, estado: Estado) -> dict:
        if not self.fl:
            return {}
        # Programada en valle: desde las 00:00 (las furgonetas llegan siempre por la tarde).
        activa = self.inicio_flota <= ent.hora[k] < 12
        return {v: self.fl.cargador_kw if activa else 0.0 for v in estado.ve}

    def cargas(self, k: int, ent: Entradas, estado: Estado):
        p = self.termo.potencia(estado.t_frio, self._consigna_frio(k, ent)) if self.termo else 0.0
        return p, self._flota(k, ent, estado)

    def _carga_hasta(self, e_obj: float, estado: Estado) -> float:
        falta = max(e_obj - estado.e_bat, 0.0)
        return min(self.bat.potencia_kw, falta / (self.bat.eta_c * DT_H))

    def bateria(self, k: int, ent: Entradas, estado: Estado, neto_kw: float) -> float:
        if neto_kw < 0:  # excedente FV -> batería
            return -neto_kw
        h = ent.hora[k]
        d0, d1 = self.rb["descarga_horas"]
        if d0 <= h < d1:
            return -neto_kw
        c0, c1 = self.rb["carga_red_horas"]
        if c0 <= h < c1 and ent.laborable[k]:
            obj = self.rb["soc_objetivo_carga_red"][ent.temporada[k]] * self.bat.capacidad_kwh
            return self._carga_hasta(obj, estado)
        return 0.0


class ReglaC2(ReglaC):
    """C con los precios de D: carga de red en los cuartos más baratos del día y descarga
    (solo la demanda neta) en los más caros. Frío y flota como C.

    ``precios(dia)`` da el p_compra (EUR/kWh, índice ts_utc) de los cuartos de ``dia`` tal y
    como estaba PUBLICADO en la decisión (14:00 de D-1, vista ``as_of``); NaN = no publicado.
    Nunca se ordena con los precios reales de la ejecución (podrían incluir revisiones).
    Carga de red solo si ``media(p_descarga) - media(p_carga)/RTE > desgaste`` (por kWh
    descargado: cada kWh entregado exige 1/RTE kWh comprados).
    """

    def __init__(self, banco: Banco, *, precios: Callable[[date], pd.Series]) -> None:
        super().__init__(banco)
        r = banco.reglas["regla_C2"]["bateria"]
        self.n_carga = int(r["cuartos_carga_red"])
        self.n_descarga = int(r["cuartos_descarga"])
        self.precios = precios
        self._dias: dict = {}

    def _conjuntos(self, k: int, ent: Entradas) -> tuple[set, set]:
        dia = ent.ts[k].tz_convert(TZ_LOCAL).date()
        if dia not in self._dias:
            p = self.precios(dia).dropna()
            if p.empty:
                self._dias[dia] = (set(), set())
                return self._dias[dia]
            orden = p.sort_values(kind="stable")
            baratos = orden.iloc[: self.n_carga]
            caros = orden.iloc[::-1].iloc[: self.n_descarga]
            margen = caros.mean() - baratos.mean() / self.bat.rte
            rentable = margen > self.bat.coste_desgaste_eur_kwh
            self._dias[dia] = (set(baratos.index) if rentable else set(), set(caros.index))
        return self._dias[dia]

    def bateria(self, k: int, ent: Entradas, estado: Estado, neto_kw: float) -> float:
        if neto_kw < 0:
            return -neto_kw
        carga, descarga = self._conjuntos(k, ent)
        ts = ent.ts[k]
        if ts in descarga:
            return -neto_kw
        if ts in carga:
            return self._carga_hasta(self.bat.e_max, estado)
        return 0.0


class ControladorPlan:
    """Aplica las consignas de un plan (líneas D y E). Fuera del plan: todo a cero."""

    def __init__(self, consignas: pd.DataFrame) -> None:
        ve_cols = [c for c in consignas.columns if c.startswith("ve")]
        vans = [int(c[2:-3]) for c in ve_cols]
        bat = consignas["bat_kw"].to_numpy()
        frio = consignas["frio_kw"].to_numpy()
        ve = consignas[ve_cols].to_numpy() if ve_cols else np.zeros((len(consignas), 0))
        # Tope de FV solo donde el plan recorta de verdad (si no, sin tope).
        self.fv = {}
        if "plan_fv_kw" in consignas and "fv_prevista_kw" in consignas:
            recorta = consignas["plan_fv_kw"] < consignas["fv_prevista_kw"] - 1e-6
            self.fv = dict(consignas.loc[recorta, "plan_fv_kw"].astype(float).items())
        self.filas = {
            ts: (float(bat[i]), float(frio[i]), dict(zip(vans, map(float, ve[i]), strict=True)))
            for i, ts in enumerate(consignas.index)
        }

    def cargas(self, k: int, ent: Entradas, estado: Estado):
        f = self.filas.get(ent.ts[k])
        return (0.0, {}) if f is None else (f[1], f[2])

    def bateria(self, k: int, ent: Entradas, estado: Estado, neto_kw: float) -> float:
        f = self.filas.get(ent.ts[k])
        return 0.0 if f is None else f[0]

    def limite_fv(self, k: int, ent: Entradas, estado: Estado) -> float | None:
        return self.fv.get(ent.ts[k])
