"""Planificador del día D (línea D/E): programa lineal en Pyomo resuelto con HiGHS.

Ventana: D y D+1 (se ejecuta solo D; D+1 da visión de futuro). Estado inicial = estado
ESTIMADO a las 00:00 de D (PROTOCOLO §0.7, lo calcula ``marea.lines``). Misma física y
discretización que el simulador, así que con previsiones perfectas el plan se ejecuta sin
recortes.

Variables por cuarto t (dt = 0,25 h): imp, exp, carga, descarga, e (energía al final de t),
fv_usada, p_frio, T (al final de t) y la potencia de cada sesión de carga de furgoneta.

- Balance: ``imp - exp = base + p_frio + Σve + carga - descarga - fv_usada``.
- ``imp ≤ contratada(t)`` (holgura muy penalizada); ``exp ≤ límite``; ``exp ≤ fv_usada``
  (la batería no vierte); ``fv_usada ≤ fv``.
- Batería: ``e_t = e_{t-1} + (carga·eta_c - descarga/eta_d)·dt``, ``e ∈ [e_min, e_max]``.
- Frío: ``T_t = T_{t-1} + dt/C·(Q_int + UA·(T_ext - T_{t-1}) - COP·p_frio)``, ``T ∈ [t_min,
  t_max]`` (holgura penalizada solo para que nunca sea infactible).
- Flota: cada sesión carga solo conectada, a ≤ cargador; si sale dentro de la ventana,
  entrega exactamente lo que falta (holgura penalizada); si no, ≤ lo que falta y lo
  pendiente se valora al final.

Objetivo: ``Σ dt·(p_compra·imp - p_exc·exp + desgaste·descarga) + penalizaciones -
valor_terminal``. Valor terminal (parametrizable, ``ValorTerminal``): precio ``vt`` = factor x
media de p_compra prevista en los últimos ``ventana_cuartos``; batería ``vt·eta_d·e_fin``;
flota pendiente ``-vt/rendimiento`` por kWh; frío ``-C·(T_fin - consigna)/cop_ref·vt``.

Binarias mínimas, solo donde la relajación lineal podría hacer algo que el simulador no
permite: (a) importar y verter a la vez, en cuartos con p_compra <= p_exc; (b) modo de la
batería (carga/reposo frente a descarga sin verter), en cuartos con FV prevista o con
p_compra <= 0. ``exclusividad_bateria=True`` pone (b) en todos los cuartos.
Tope mensual de compensación: opcional vía ``saldo_mes`` (ver ``planificar``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyomo.environ as pyo

from marea.banco import Banco
from marea.sim.entradas import DT_H, Entradas
from marea.sim.fisica import Estado
from marea.sim.flota import Sesion

PEN_VE = 5.0  # EUR/kWh no entregado a tiempo
PEN_T = 50.0  # EUR/K·cuarto fuera de banda
PEN_IMP = 5.0  # EUR/kWh por encima de la contratada
SOLVER = "appsi_highs"


@dataclass(frozen=True)
class ValorTerminal:
    """Precio al que se valora la energía que queda al final de la ventana.

    ``modo="media"`` (por defecto, líneas D/E): media de p_compra prevista en los últimos
    ``ventana_cuartos``. ``modo="cuantil"``: cuantil ``q`` de esos mismos precios (la
    batería desplaza compras en las horas caras, no en una hora media).
    """

    factor: float = 1.0
    ventana_cuartos: int = 96
    modo: str = "media"
    q: float = 0.75

    def __post_init__(self) -> None:
        if self.modo not in ("media", "cuantil"):
            raise ValueError(f"Valor terminal: modo {self.modo!r} desconocido")
        if not 0.0 <= self.q <= 1.0:
            raise ValueError(f"Valor terminal: cuantil {self.q} fuera de [0, 1]")

    def precio(self, ent: Entradas) -> float:
        p = ent.p_compra[-self.ventana_cuartos :]
        base = float(np.quantile(p, self.q)) if self.modo == "cuantil" else float(np.mean(p))
        return self.factor * base


@dataclass
class Plan:
    consignas: pd.DataFrame  # índice ts_utc; bat_kw, frio_kw, ve{v}_kw
    coste_previsto: float  # objetivo sin valor terminal ni penalizaciones, solo el tramo D
    objetivo: float
    segundos: float
    simultaneidad_kwh: float  # Σ min(carga, descarga)·dt (debe ser ~0)
    holguras: float


def _trabajos(ent: Entradas, sesiones: list[Sesion], est0: Estado) -> list[tuple]:
    """(van, k0, k1, energía, sale_dentro) de las sesiones que tocan la ventana."""
    fin = ent.ts[-1] + pd.Timedelta("15min")
    out = []
    for van, ev in est0.ve.items():
        if ev.restante_kwh > 1e-9:
            k1 = min(ent.posicion(ev.salida), ent.n)
            out.append((van, 0, k1, ev.restante_kwh, ev.salida <= fin))
    for s in sesiones:
        if ent.ts[0] <= s.llegada < fin:
            k0 = ent.posicion(s.llegada)
            k1 = min(ent.posicion(s.salida), ent.n)
            out.append((s.van, k0, k1, s.energia_kwh, s.salida <= fin))
    return out


def planificar(
    banco: Banco,
    ent: Entradas,
    sesiones: list[Sesion],
    est0: Estado,
    *,
    valor_terminal: ValorTerminal | None = None,
    n_ejecutados: int | None = None,
    exclusividad_bateria: bool = False,
    saldo_mes: dict[str, tuple[float, float]] | None = None,
) -> Plan:
    """Plan para la ventana de ``ent``. ``n_ejecutados``: cuartos del día D (para el coste).

    ``saldo_mes``: por mes local ``AAAA-MM``, (energía, excedente bruto) en EUR del mes que
    quedan FUERA de la ventana (lo ya medido en tau + estimación causal del resto). Con él,
    la compensación del mes en el objetivo es ``min(B_fijo + Σ p_exc·exp, E_fijo + Σ
    p_energia·imp)`` (tope mensual). Aproximación: no se modela el suelo ``max(E, 0)``.
    Meses sin saldo: excedentes sin tope (como antes)."""
    t_ini = time.perf_counter()
    vt_cfg = valor_terminal or ValorTerminal()
    cli, bat, fr, fl = banco.cliente, banco.cliente.bateria, banco.cliente.frio, banco.cliente.flota
    n = ent.n
    vt = vt_cfg.precio(ent)
    trab = _trabajos(ent, sesiones, est0) if fl is not None else []

    m = pyo.ConcreteModel()
    m.T = pyo.RangeSet(0, n - 1)
    m.imp = pyo.Var(m.T, bounds=(0, None))
    m.s_imp = pyo.Var(m.T, bounds=(0, None))
    m.exp = pyo.Var(m.T, bounds=(0, cli.limite_vertido_kw))
    m.ch = pyo.Var(m.T, bounds=(0, bat.potencia_kw))
    m.dis = pyo.Var(m.T, bounds=(0, bat.potencia_kw))
    m.e = pyo.Var(m.T, bounds=(bat.e_min, bat.e_max))
    m.pvu = pyo.Var(m.T, bounds=lambda _m, t: (0, float(ent.fv_kw[t])))

    J = range(len(trab))
    m.J = pyo.Set(initialize=list(J))
    conectado = [(j, t) for j in J for t in range(trab[j][1], trab[j][2])]
    m.JT = pyo.Set(initialize=conectado, dimen=2)
    m.v = pyo.Var(m.JT, bounds=(0, fl.cargador_kw if fl else 0))
    m.s_ve = pyo.Var(m.J, bounds=(0, None))
    ve_en = {t: [] for t in range(n)}
    for j, t in conectado:
        ve_en[t].append(j)

    if fr is not None:
        m.pf = pyo.Var(m.T, bounds=(0, fr.compresor_kw))
        m.temp = pyo.Var(m.T)
        m.s_hi = pyo.Var(m.T, bounds=(0, None))
        m.s_lo = pyo.Var(m.T, bounds=(0, None))
        a = DT_H / fr.capacidad_kwh_k

        def _frio(m, t):
            prev = est0.t_frio if t == 0 else m.temp[t - 1]
            q = ent.q_int[t] + fr.ua_kw_k * (ent.t_ext[t] - prev)
            return m.temp[t] == prev + a * (q - ent.cop[t] * m.pf[t])

        m.c_frio = pyo.Constraint(m.T, rule=_frio)
        m.c_thi = pyo.Constraint(m.T, rule=lambda m, t: m.temp[t] <= fr.t_max + m.s_hi[t])
        m.c_tlo = pyo.Constraint(m.T, rule=lambda m, t: m.temp[t] >= fr.t_min - m.s_lo[t])

    def _pf(m, t):
        return m.pf[t] if fr is not None else 0.0

    def _balance(m, t):
        ve = sum(m.v[j, t] for j in ve_en[t])
        return m.imp[t] - m.exp[t] == (
            ent.base_kw[t] + _pf(m, t) + ve + m.ch[t] - m.dis[t] - m.pvu[t]
        )

    m.c_bal = pyo.Constraint(m.T, rule=_balance)
    m.c_imp = pyo.Constraint(m.T, rule=lambda m, t: m.imp[t] <= float(ent.pmax_imp[t]) + m.s_imp[t])
    m.c_exp = pyo.Constraint(m.T, rule=lambda m, t: m.exp[t] <= m.pvu[t])
    # Binarias mínimas: solo donde importar y verter a la vez podría "compensar"
    # (p_compra <= p_exc, p. ej. OMIE muy negativo). El contador saldará el cuarto igual.
    cuartos_y = [t for t in range(n) if ent.p_compra[t] <= ent.p_exc[t] + 1e-9]
    if cuartos_y:
        m.TY = pyo.Set(initialize=cuartos_y)
        m.y = pyo.Var(m.TY, domain=pyo.Binary)
        big = float(max(ent.pmax_imp.max(), 1.0)) * 2
        m.c_yi = pyo.Constraint(m.TY, rule=lambda m, t: m.imp[t] <= big * m.y[t])
        m.c_ye = pyo.Constraint(
            m.TY, rule=lambda m, t: m.exp[t] <= cli.limite_vertido_kw * (1 - m.y[t])
        )

    def _bat(m, t):
        prev = est0.e_bat if t == 0 else m.e[t - 1]
        return m.e[t] == prev + (bat.eta_c * m.ch[t] - m.dis[t] / bat.eta_d) * DT_H

    m.c_bat = pyo.Constraint(m.T, rule=_bat)
    # Modo de la batería (binaria u): u=1 carga/reposo (puede verter), u=0 descarga (sin
    # cargar y sin verter). Igual que el simulador: una sola consigna con signo y la
    # descarga limitada a la demanda neta positiva (nunca descarga mientras vierte FV).
    # Solo hace falta donde puede convenir lo contrario: cuartos con FV prevista (descargar
    # para verter caro) o con p_compra <= 0 (cargar y descargar a la vez para disipar).
    if exclusividad_bateria:
        cuartos_u = list(range(n))
    else:
        cuartos_u = [t for t in range(n) if ent.fv_kw[t] > 1e-9 or ent.p_compra[t] <= 1e-9]
    if cuartos_u:
        pb = bat.potencia_kw
        m.TU = pyo.Set(initialize=cuartos_u)
        m.u = pyo.Var(m.TU, domain=pyo.Binary)
        m.c_uc = pyo.Constraint(m.TU, rule=lambda m, t: m.ch[t] <= pb * m.u[t])
        m.c_ud = pyo.Constraint(m.TU, rule=lambda m, t: m.dis[t] <= pb * (1 - m.u[t]))
        m.c_ue = pyo.Constraint(m.TU, rule=lambda m, t: m.exp[t] <= cli.limite_vertido_kw * m.u[t])

    pend = {}
    for j in J:
        _van, k0, k1, energia, sale = trab[j]
        entregado = sum(m.v[j, t] for t in range(k0, k1)) * DT_H * fl.rendimiento
        if sale:
            m.add_component(f"c_ve{j}", pyo.Constraint(expr=entregado + m.s_ve[j] == energia))
        else:
            m.add_component(f"c_ve{j}", pyo.Constraint(expr=entregado <= energia))
            pend[j] = energia - entregado

    dt = DT_H
    # Base de peajes y cargos = la de la liquidación. Escenario rd1063: la importación que
    # carga la batería está exenta -> base = max(imp - carga, 0) (convexo: variable q).
    if banco.precios.carga_bateria_sin_peajes:
        m.q = pyo.Var(m.T, bounds=(0, None))
        m.c_q = pyo.Constraint(m.T, rule=lambda m, t: m.q[t] >= m.imp[t] - m.ch[t])
        base_peaje = m.q
    else:
        base_peaje = m.imp
    meses = np.asarray(ent.ts.tz_convert("Europe/Madrid").strftime("%Y-%m"))
    con_tope = {mes for mes in set(meses) if saldo_mes and mes in saldo_mes}
    coste = sum(
        dt * (ent.p_energia[t] * m.imp[t] + ent.peaje[t] * base_peaje[t])
        - (0 if meses[t] in con_tope else dt * ent.p_exc[t] * m.exp[t])
        + dt * bat.coste_desgaste_eur_kwh * m.dis[t]
        for t in range(n)
    )
    if con_tope:  # compensación del mes = mínimo de bruto y energía (tope mensual)
        m.M = pyo.Set(initialize=sorted(con_tope))
        m.comp = pyo.Var(m.M)
        idx = {mes: [t for t in range(n) if meses[t] == mes] for mes in con_tope}
        m.c_cb = pyo.Constraint(
            m.M,
            rule=lambda m, mes: (
                m.comp[mes]
                <= saldo_mes[mes][1] + sum(dt * ent.p_exc[t] * m.exp[t] for t in idx[mes])
            ),
        )
        m.c_ce = pyo.Constraint(
            m.M,
            rule=lambda m, mes: (
                m.comp[mes]
                <= saldo_mes[mes][0] + sum(dt * ent.p_energia[t] * m.imp[t] for t in idx[mes])
            ),
        )
        coste -= sum(m.comp[mes] for mes in con_tope)
    penal = sum(dt * PEN_IMP * m.s_imp[t] for t in range(n)) + sum(PEN_VE * m.s_ve[j] for j in J)
    terminal = vt * bat.eta_d * m.e[n - 1]
    if fl is not None:
        terminal -= sum(vt / fl.rendimiento * expr for expr in pend.values())
    if fr is not None:
        penal += sum(PEN_T * (m.s_hi[t] + m.s_lo[t]) for t in range(n))
        cop_ref = float(banco.liquidacion["frio"]["cop_ref"])
        terminal -= fr.capacidad_kwh_k * (m.temp[n - 1] - fr.consigna_c) / cop_ref * vt
    m.obj = pyo.Objective(expr=coste + penal - terminal, sense=pyo.minimize)

    solver = pyo.SolverFactory(SOLVER)
    res = solver.solve(m)
    term = str(res.solver.termination_condition).lower()
    if "optimal" not in term:
        raise RuntimeError(f"El planificador no encontró óptimo: {term}")

    val = lambda var: np.array([pyo.value(var[t]) for t in range(n)])  # noqa: E731
    ch, dis = val(m.ch), val(m.dis)
    cons = pd.DataFrame({"bat_kw": ch - dis}, index=ent.ts)
    cons.index.name = "ts_utc"
    cons["frio_kw"] = val(m.pf) if fr is not None else 0.0
    if fl is not None:
        for v in range(fl.n):
            cons[f"ve{v}_kw"] = 0.0
        arr = {v: np.zeros(n) for v in range(fl.n)}
        for j, t in conectado:
            arr[trab[j][0]][t] += pyo.value(m.v[j, t])
        for v in range(fl.n):
            cons[f"ve{v}_kw"] = arr[v]
    nd = n if n_ejecutados is None else n_ejecutados
    imp, exp = val(m.imp), val(m.exp)
    # Diagnóstico (no son consignas): flujos de red y FV previstos por el plan.
    cons["plan_imp_kw"], cons["plan_exp_kw"], cons["plan_fv_kw"] = imp, exp, val(m.pvu)
    cons["fv_prevista_kw"] = ent.fv_kw  # el recorte de FV sí es consigna (ControladorPlan)
    base_p = np.maximum(imp - ch, 0.0) if banco.precios.carga_bateria_sin_peajes else imp
    coste_d = float(
        (
            dt
            * (
                ent.p_energia * imp
                + ent.peaje * base_p
                - ent.p_exc * exp
                + bat.coste_desgaste_eur_kwh * dis
            )
        )[:nd].sum()
    )
    holg = float(sum(pyo.value(m.s_imp[t]) for t in range(n)))
    holg += float(sum(pyo.value(m.s_ve[j]) for j in J))
    if fr is not None:
        holg += float(sum(pyo.value(m.s_hi[t]) + pyo.value(m.s_lo[t]) for t in range(n)))
    return Plan(
        consignas=cons,
        coste_previsto=coste_d,
        objetivo=float(pyo.value(m.obj)),
        segundos=time.perf_counter() - t_ini,
        simultaneidad_kwh=float((np.minimum(ch, dis) * dt).sum()),
        holguras=holg,
    )
