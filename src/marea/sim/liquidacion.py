"""Coste de un periodo simulado (EUR sin IVA ni impuesto eléctrico), según el banco.

- energía: ``sum(p_energia · E_red)``; peajes: ``sum(peaje · E_red)`` (escenario rd1063: la
  parte de la importación que carga la batería no paga peajes ni cargos);
- excedentes: ``sum(p_exc · E_exc)`` con tope mensual (mes natural local, sin remanente)
  ``<= max(sum(p_energia · E_red), 0)``;
- desgaste: ``coste · E_descargada`` (AC);
- liquidación final (banco §5): batería, flota pendiente y deuda de frío a precio de
  referencia de los últimos 7 días del periodo.
El término de potencia es fijo y se informa aparte (no entra en el total).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from marea.banco import Banco
from marea.config import TZ_LOCAL
from marea.sim.entradas import DT_H
from marea.sim.fisica import Estado


@dataclass
class Coste:
    energia: float
    peajes: float
    excedentes: float  # compensación (resta)
    excedentes_perdidos: float  # lo que el tope no deja compensar (informativo)
    desgaste: float
    liquidacion: float
    meses_con_tope: int
    potencia_fijo: float  # aparte, fuera del total

    @property
    def total(self) -> float:
        return self.energia + self.peajes - self.excedentes + self.desgaste + self.liquidacion

    @property
    def sin_desgaste(self) -> float:
        return self.total - self.desgaste

    def como_dict(self) -> dict:
        return {**asdict(self), "total": self.total, "sin_desgaste": self.sin_desgaste}


def _peaje_base(reg: pd.DataFrame, banco: Banco) -> np.ndarray:
    imp = reg["imp_kw"].to_numpy()
    if banco.precios.carga_bateria_sin_peajes:
        imp = imp - np.minimum(imp, reg["carga_kw"].to_numpy())
    return imp


def costes_diarios(reg: pd.DataFrame, banco: Banco) -> pd.DataFrame:
    """Coste por día local; el tope de excedentes se reparte en proporción dentro del mes."""
    local = pd.DatetimeIndex(reg["ts_utc"]).tz_convert(TZ_LOCAL)
    imp = reg["imp_kw"].to_numpy() * DT_H
    df = pd.DataFrame(
        {
            "dia": local.date,
            "mes": local.strftime("%Y-%m"),
            "energia": reg["p_energia"].to_numpy() * imp,
            "peajes": reg["peaje"].to_numpy() * _peaje_base(reg, banco) * DT_H,
            "exc_bruto": reg["p_exc"].to_numpy() * reg["exp_kw"].to_numpy() * DT_H,
            "desgaste": banco.cliente.bateria.coste_desgaste_eur_kwh
            * reg["descarga_kw"].to_numpy()
            * DT_H,
            "imp_kwh": imp,
            "exp_kwh": reg["exp_kw"].to_numpy() * DT_H,
        }
    )
    mes = df.groupby("mes")[["energia", "exc_bruto"]].sum()
    if banco.precios.tope_mensual:
        # compensación = min(exc_bruto, max(energia, 0)): nunca negativa ni mayor que el bruto
        tope = np.maximum(mes["energia"].to_numpy(), 0.0)
        bruto = mes["exc_bruto"].to_numpy()
        factor = np.where(bruto > 0, np.minimum(1.0, tope / np.where(bruto > 0, bruto, 1.0)), 1.0)
    else:
        factor = np.ones(len(mes))
    df["factor_tope"] = df["mes"].map(dict(zip(mes.index, factor, strict=True)))
    dia = df.groupby("dia").agg(
        mes=("mes", "first"),
        energia=("energia", "sum"),
        peajes=("peajes", "sum"),
        exc_bruto=("exc_bruto", "sum"),
        desgaste=("desgaste", "sum"),
        imp_kwh=("imp_kwh", "sum"),
        exp_kwh=("exp_kwh", "sum"),
        factor_tope=("factor_tope", "first"),
    )
    dia["excedentes"] = dia["exc_bruto"] * dia["factor_tope"]
    dia["coste"] = dia["energia"] + dia["peajes"] - dia["excedentes"] + dia["desgaste"]
    return dia.reset_index()


def precios_referencia(reg: pd.DataFrame, banco: Banco) -> tuple[float, float]:
    """p_ref y p_ref_valle: medias de p_compra en los últimos N días locales del periodo."""
    n = int(banco.liquidacion["dias_referencia"])
    local = pd.DatetimeIndex(reg["ts_utc"]).tz_convert(TZ_LOCAL)
    dias = np.array(local.date)
    ultimos = sorted(set(dias))[-n:]
    sel = np.isin(dias, ultimos)
    p = (reg["p_energia"] + reg["peaje"]).to_numpy()
    valle = sel & (reg["periodo"].to_numpy() == 6)
    return float(p[sel].mean()), float(p[valle].mean() if valle.any() else p[sel].mean())


def liquidacion_final(reg: pd.DataFrame, estado: Estado, banco: Banco) -> dict:
    cli, bat = banco.cliente, banco.cliente.bateria
    p_ref, p_valle = precios_referencia(reg, banco)
    de = estado.e_bat - bat.e_inicial
    v_bat = -de * bat.eta_d * p_ref if de > 0 else -de / bat.eta_c * p_ref
    v_ve = 0.0
    if cli.flota is not None:
        pend = sum(max(e.restante_kwh, 0.0) for e in estado.ve.values())
        v_ve = pend / cli.flota.rendimiento * p_valle
    v_frio = 0.0
    if cli.frio is not None:
        cop_ref = float(banco.liquidacion["frio"]["cop_ref"])
        deuda = cli.frio.capacidad_kwh_k * (estado.t_frio - cli.frio.consigna_c)
        v_frio = deuda / cop_ref * p_valle
    return {"bateria": v_bat, "flota": v_ve, "frio": v_frio, "p_ref": p_ref, "p_valle": p_valle}


def liquidar(reg: pd.DataFrame, estado_final: Estado, banco: Banco) -> tuple[Coste, pd.DataFrame]:
    dia = costes_diarios(reg, banco)
    liq = liquidacion_final(reg, estado_final, banco)
    dias = list(dia["dia"])
    coste = Coste(
        energia=float(dia["energia"].sum()),
        peajes=float(dia["peajes"].sum()),
        excedentes=float(dia["excedentes"].sum()),
        excedentes_perdidos=float((dia["exc_bruto"] - dia["excedentes"]).sum()),
        desgaste=float(dia["desgaste"].sum()),
        liquidacion=liq["bateria"] + liq["flota"] + liq["frio"],
        meses_con_tope=int((dia.groupby("mes")["factor_tope"].first() < 1.0).sum()),
        potencia_fijo=banco.tarifa.coste_potencia(dias, banco.cliente.potencias_contratadas_kw),
    )
    return coste, dia
