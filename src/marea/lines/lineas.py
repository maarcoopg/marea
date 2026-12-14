"""Líneas base y optimizador, simuladas de forma continua (SoC y estados arrastrados).

- A: sin FV ni batería; frío y flota con control por defecto.
- B: FV sin batería; control por defecto.
- C: FV + batería con la regla TOU del banco.
- C2: como C, pero la batería usa los precios de D ya publicados.
- D: optimizador con un ``Previsor`` (trivial de persistencia por ahora).
- E: optimizador con previsión perfecta (oráculo del horizonte, no es un techo global).
- Oráculos parciales: D con solo la FV perfecta o solo el precio perfecto.

Para D/E, cada día D: a las 14:00 de D-1 se toma el estado real (foto del simulador), el
previsor dice lo que sabe de él, y se estima el estado a las 00:00 de D simulando el resto
de D-1 con el plan anterior y las previsiones (PROTOCOLO §0.7). Con ese estado se planifica
la ventana D, D+1 y se ejecuta solo D con datos reales.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from marea.backtest.datos import FuenteDatos
from marea.banco import Banco
from marea.config import TZ_LOCAL
from marea.lines.controladores import ControladorPlan, ControlPorDefecto, ReglaC, ReglaC2
from marea.lines.previsores import (
    Previsor,
    PrevisorCompuesto,
    PrevisorPerfecto,
    PrevisorPersistencia,
)
from marea.optim.milp import ValorTerminal, planificar
from marea.sim.entradas import Entradas, preparar
from marea.sim.fisica import Estado, EstadoVE, Simulador, estado_inicial
from marea.sim.liquidacion import Coste, liquidar
from marea.timeutils import local_midnight_utc

LINEAS = ("A", "B", "C", "C2", "D", "E", "E_fv", "E_precio")
HORA_DECISION = 14


@dataclass
class ResultadoLinea:
    nombre: str
    registros: pd.DataFrame
    dias: pd.DataFrame
    coste: Coste
    segundos: float
    planes: list[dict] = field(default_factory=list)
    ve_incumplida_kwh: float = 0.0


def _entradas(banco: Banco, df: pd.DataFrame, *, sin_fv: bool = False) -> Entradas:
    return preparar(
        banco,
        df.index,
        omie_eur_kwh=df["omie"].to_numpy(),
        base_kw=df["base_kw"].to_numpy(),
        fv_kw=0.0 * df["fv_kw"].to_numpy() if sin_fv else df["fv_kw"].to_numpy(),
        t_ext=df["t_ext"].to_numpy(),
    )


def decision(dia: date) -> pd.Timestamp:
    """Instante de decisión para el día ``dia``: 14:00 de D-1, hora de España."""
    v = dia - timedelta(days=1)
    return pd.Timestamp(v.year, v.month, v.day, HORA_DECISION, tz=TZ_LOCAL).tz_convert("UTC")


def precios_publicados(banco: Banco, fuente: FuenteDatos, dia: date) -> pd.Series:
    """p_compra de los cuartos de ``dia`` según lo publicado en su decisión (as_of)."""
    m0, m1 = local_midnight_utc(dia), local_midnight_utc(dia + timedelta(days=1))
    omie = fuente.vista(decision(dia))["omie"].loc[m0 : m1 - pd.Timedelta("1ns")]
    idx = pd.DatetimeIndex(omie.index)
    peaje = banco.tarifa.energia(idx, banco.calendario.periodo(idx))
    return pd.Series(banco.precios.energia(omie.to_numpy()) + peaje, index=idx)


def correr_regla(
    nombre: str, banco: Banco, fuente: FuenteDatos, desde: date, hasta: date
) -> ResultadoLinea:
    t0 = time.perf_counter()
    ini, fin = local_midnight_utc(desde), local_midnight_utc(hasta + timedelta(days=1))
    ent = _entradas(banco, fuente.reales(ini, fin), sin_fv=nombre == "A")
    if nombre == "C2":
        ctrl = ReglaC2(banco, precios=lambda dia: precios_publicados(banco, fuente, dia))
    else:
        ctrl = {"A": ControlPorDefecto, "B": ControlPorDefecto, "C": ReglaC}[nombre](banco)
    ses = fuente.sesiones_reales()
    res = Simulador(banco).ejecutar(ent, ses, estado_inicial(banco, ses, ini), ctrl)
    coste, dias = liquidar(res.registros, res.estado, banco)
    return ResultadoLinea(
        nombre,
        res.registros,
        dias,
        coste,
        time.perf_counter() - t0,
        ve_incumplida_kwh=res.ve_incumplida_kwh,
    )


def estado_inicial_estimado(
    banco: Banco,
    fuente: FuenteDatos,
    previsor: Previsor,
    tau: pd.Timestamp,
    m0: pd.Timestamp,
    estado_real: Estado,
) -> Estado:
    """Estado a las 00:00 del primer día tal y como se conoce en ``tau`` (14:00 de D-1).

    Batería y frío: los de inicio de periodo, fijados por el banco (convención conocida de
    antemano). Flota: furgonetas ya conectadas en ``tau`` (observadas, vía el previsor) más
    las llegadas PREVISTAS entre ``tau`` y las 00:00; nunca las sesiones reales posteriores.
    El estado real de ejecución (``estado_real``) sigue aparte.
    """
    conectadas = {
        s.van: EstadoVE(s.salida, s.energia_kwh)
        for s in fuente.sesiones_reales()
        if s.llegada <= tau < s.salida
    }
    est = previsor.estado_observado(tau, Estado(estado_real.e_bat, estado_real.t_frio, conectadas))
    for s in previsor.sesiones(tau, tau, m0):
        if s.salida > m0:
            est.ve[s.van] = EstadoVE(s.salida, s.energia_kwh)
    return est


def correr_optimizador(
    nombre: str,
    banco: Banco,
    fuente: FuenteDatos,
    previsor: Previsor,
    desde: date,
    hasta: date,
    *,
    valor_terminal: ValorTerminal | None = None,
) -> ResultadoLinea:
    t0 = time.perf_counter()
    sim = Simulador(banco)
    ses_reales = fuente.sesiones_reales()
    ini = local_midnight_utc(desde)
    estado = estado_inicial(banco, ses_reales, ini)
    foto = None
    plan_prev = None
    registros, planes = [], []
    incumplida = 0.0
    d = desde
    while d <= hasta:
        m0 = local_midnight_utc(d)
        m1 = local_midnight_utc(d + timedelta(days=1))
        m2 = local_midnight_utc(d + timedelta(days=2))
        if fuente.limite is not None:
            m2 = min(m2, fuente.limite)
        tau = decision(d)
        # 1) Estado estimado a las 00:00 de D con lo que se sabe en tau (§0.7).
        if plan_prev is None:
            est0 = estado_inicial_estimado(banco, fuente, previsor, tau, m0, estado)
        else:
            obs = previsor.estado_observado(tau, foto)
            ent_r = _entradas(banco, previsor.series(tau, tau, m0))
            ses_r = previsor.sesiones(tau, tau, m0)
            est0 = sim.ejecutar(ent_r, ses_r, obs, ControladorPlan(plan_prev.consignas)).estado
        # 2) Plan de la ventana D, D+1 con lo que se sabe en tau.
        ent_p = _entradas(banco, previsor.series(tau, m0, m2))
        n_d = ent_p.posicion(m1)
        plan = planificar(
            banco,
            ent_p,
            previsor.sesiones(tau, m0, m2),
            est0,
            valor_terminal=valor_terminal,
            n_ejecutados=n_d,
        )
        # 3) Ejecución real de D desde el estado real.
        ent_d = _entradas(banco, fuente.reales(m0, m1))
        foto_en = decision(d + timedelta(days=1))  # 14:00 de D: decisión de D+1
        res = sim.ejecutar(
            ent_d, ses_reales, estado, ControladorPlan(plan.consignas), instantaneas_en=[foto_en]
        )
        estado, foto, plan_prev = res.estado, res.instantaneas[foto_en], plan
        incumplida += res.ve_incumplida_kwh
        registros.append(res.registros)
        planes.append(
            {
                "dia": d,
                "segundos": plan.segundos,
                "coste_previsto": plan.coste_previsto,
                "simultaneidad_kwh": plan.simultaneidad_kwh,
                "holguras": plan.holguras,
            }
        )
        d += timedelta(days=1)
    reg = pd.concat(registros, ignore_index=True)
    coste, dias = liquidar(reg, estado, banco)
    return ResultadoLinea(nombre, reg, dias, coste, time.perf_counter() - t0, planes, incumplida)


def correr(
    nombre: str,
    banco: Banco,
    fuente: FuenteDatos,
    desde: date,
    hasta: date,
    *,
    valor_terminal: ValorTerminal | None = None,
) -> ResultadoLinea:
    if nombre in ("A", "B", "C", "C2"):
        return correr_regla(nombre, banco, fuente, desde, hasta)
    perfecto = PrevisorPerfecto(fuente)
    trivial = PrevisorPersistencia(fuente)
    previsores = {
        "D": trivial,
        "E": perfecto,
        "E_fv": PrevisorCompuesto("solo_fv_perfecta", trivial, perfecto, ("fv_kw",)),
        "E_precio": PrevisorCompuesto("solo_precio_perfecto", trivial, perfecto, ("omie",)),
    }
    if nombre not in previsores:
        raise KeyError(f"Línea desconocida {nombre!r}: {LINEAS}")
    return correr_optimizador(
        nombre, banco, fuente, previsores[nombre], desde, hasta, valor_terminal=valor_terminal
    )
