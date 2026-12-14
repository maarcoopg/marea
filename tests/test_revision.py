"""Regresiones de la revisión de Codex de la Fase 2 (cada prueba fallaba antes del arreglo)."""

from __future__ import annotations

import dataclasses
from datetime import date

import numpy as np
import pandas as pd
import pytest

from marea.banco import load_banco
from marea.sim.entradas import preparar
from marea.sim.fisica import Estado, Simulador
from marea.sim.liquidacion import liquidar
from marea.timeutils import quarter_hours_utc


def _sin_cargas(banco):
    return dataclasses.replace(
        banco, cliente=dataclasses.replace(banco.cliente, frio=None, flota=None)
    )


@pytest.fixture(scope="module")
def solo_bateria():
    return _sin_cargas(load_banco("mixto"))


def _ent(banco, dia, *, omie, base, fv=0.0, t=15.0):
    idx = quarter_hours_utc(dia)
    n = len(idx)
    f = lambda x: np.broadcast_to(np.asarray(x, dtype=float), (n,)).copy()  # noqa: E731
    return preparar(banco, idx, omie_eur_kwh=f(omie), base_kw=f(base), fv_kw=f(fv), t_ext=f(t))


class _Fijo:
    def __init__(self, bat):
        self.bat = bat

    def cargas(self, k, ent, estado):
        return 0.0, {}

    def bateria(self, k, ent, estado, neto):
        return self.bat[k]


def test_4_compensacion_nunca_negativa(solo_bateria):
    # Mes con término de energía negativo (OMIE muy negativo mientras importa) y algún
    # excedente pagado: la compensación es min(exc_bruto, max(energia, 0)) = 0.
    omie = np.full(96, -0.20)
    omie[48:52] = 0.20
    fv = np.zeros(96)
    fv[48:52] = 40.0
    ent = _ent(solo_bateria, date(2024, 4, 10), omie=omie, base=10.0, fv=fv)
    r = Simulador(solo_bateria).ejecutar(
        ent, [], Estado(solo_bateria.cliente.bateria.e_inicial, None, {}), _Fijo(np.zeros(96))
    )
    coste, dias = liquidar(r.registros, r.estado, solo_bateria)
    assert dias["energia"].sum() < 0 and dias["exc_bruto"].sum() > 0
    assert coste.excedentes == pytest.approx(0.0)
    assert (dias["excedentes"] >= 0).all()


def test_6_c2_criterio_de_desgaste(solo_bateria):
    from marea.lines.controladores import ReglaC2

    ent = _ent(solo_bateria, date(2024, 4, 10), omie=0.05, base=10.0)
    p = np.full(ent.n, 0.08)
    p[:7] = 0.05  # los 7 más baratos
    p[60:76] = 0.125  # los 16 más caros
    serie = pd.Series(p, index=ent.ts)
    c2 = ReglaC2(solo_bateria, precios=lambda dia: serie)
    carga, descarga = c2._conjuntos(0, ent)
    # p_descarga - p_carga/RTE = 0,125 - 0,05/0,88 = 0,068 > 0,06 -> carga de red.
    # (El criterio anterior, p_descarga*RTE - p_carga = 0,060, no cargaba.)
    assert len(carga) == 7 and len(descarga) == 16
    p[60:76] = 0.11  # 0,11 - 0,0568 = 0,053 < 0,06 -> no compensa
    c2 = ReglaC2(solo_bateria, precios=lambda dia: pd.Series(p, index=ent.ts))
    assert c2._conjuntos(0, ent)[0] == set()


def test_5_c2_ordena_con_lo_publicado_en_tau():
    from marea.backtest.datos import FuenteDatos
    from marea.data.loader import DataLoader, MemoryBackend
    from marea.lines.lineas import correr_regla
    from marea.timeutils import local_midnight_utc
    from tests import sintetico

    banco = load_banco("mixto")
    base = sintetico.frames("2024-03-15", "2024-04-25")
    revisado = {k: v.copy() for k, v in base.items()}
    omie = revisado[sintetico.SERIES["precio"]]
    dia = omie["ts_utc"].dt.tz_convert("Europe/Madrid").dt.date == date(2024, 4, 10)
    rev = omie[dia].copy()
    rev["precio_es"] = 300.0 - rev["precio_es"]  # orden invertido, publicado DESPUÉS de D
    rev["available_at"] = pd.Timestamp("2024-04-12", tz="UTC")
    revisado[sintetico.SERIES["precio"]] = pd.concat([omie, rev], ignore_index=True)

    def bateria(frames):
        loader = DataLoader(MemoryBackend(frames), cache=True)
        ini, fin = local_midnight_utc(date(2024, 4, 9)), local_midnight_utc(date(2024, 4, 11))
        f = FuenteDatos(banco, loader, inicio=ini, fin=fin, series=sintetico.SERIES)
        r = correr_regla("C2", banco, f, date(2024, 4, 9), date(2024, 4, 10))
        return r.registros[["carga_kw", "descarga_kw"]].to_numpy()

    assert np.allclose(bateria(base), bateria(revisado))


def test_1_primer_plan_no_usa_el_estado_real_de_la_flota(monkeypatch):
    import marea.lines.lineas as L
    from marea.backtest.datos import FuenteDatos
    from marea.lines.previsores import PrevisorPersistencia
    from marea.timeutils import local_midnight_utc
    from tests import sintetico

    banco = load_banco("mixto")
    vistos = []
    original = L.planificar

    def espia(banco_, ent, sesiones, est0, **kw):
        vistos.append(est0.copia())
        return original(banco_, ent, sesiones, est0, **kw)

    monkeypatch.setattr(L, "planificar", espia)
    loader = sintetico.loader("2024-03-15", "2024-04-25")
    d = date(2024, 4, 9)  # martes: las furgonetas llegaron el lunes después de las 14:00
    ini, fin = local_midnight_utc(d), local_midnight_utc(date(2024, 4, 10))
    f = FuenteDatos(banco, loader, inicio=ini, fin=fin, series=sintetico.SERIES)
    L.correr_optimizador("D", banco, f, PrevisorPersistencia(f), d, d)
    est0 = vistos[0]
    media = banco.cliente.flota.energia_kwh["media"]
    reales = {s.van: s.energia_kwh for s in f.sesiones_reales() if s.llegada < ini < s.salida}
    assert reales and any(abs(e - media) > 1e-6 for e in reales.values())
    assert sorted(est0.ve) == sorted(reales)
    assert all(ev.restante_kwh == pytest.approx(media) for ev in est0.ve.values())


def _plan_y_ejecucion(banco, ent, e0):
    from marea.lines.controladores import ControladorPlan
    from marea.optim.milp import planificar

    plan = planificar(banco, ent, [], Estado(e0, None, {}))
    r = Simulador(banco).ejecutar(ent, [], Estado(e0, None, {}), ControladorPlan(plan.consignas))
    _, dias = liquidar(r.registros, r.estado, banco)
    real = float((dias.energia + dias.peajes - dias.exc_bruto + dias.desgaste).sum())
    return plan, r.registros, real


def test_2_el_plan_no_descarga_mientras_vierte(solo_bateria):
    # Tarde cara con FV aún produciendo: descargar la batería para verter sería rentable,
    # pero el simulador lo prohíbe (la batería solo cubre demanda neta positiva).
    omie = np.full(96, 0.02)
    omie[64:72] = 0.50
    fv = np.zeros(96)
    fv[40:72] = 50.0
    ent = _ent(solo_bateria, date(2024, 4, 10), omie=omie, base=5.0, fv=fv)
    plan, reg, real = _plan_y_ejecucion(solo_bateria, ent, solo_bateria.cliente.bateria.e_max)
    c = plan.consignas
    assert not ((c["plan_exp_kw"] > 1e-6) & (c["bat_kw"] < -1e-6)).any()
    assert np.abs(reg.sp_bat_kw - (reg.carga_kw - reg.descarga_kw)).max() < 1e-6
    assert real == pytest.approx(plan.coste_previsto, abs=1e-6)


def test_3_sin_carga_y_descarga_simultaneas_con_precio_muy_negativo(solo_bateria):
    ent = _ent(solo_bateria, date(2024, 4, 10), omie=-1.0, base=5.0)
    plan, _, real = _plan_y_ejecucion(solo_bateria, ent, solo_bateria.cliente.bateria.e_max)
    assert plan.simultaneidad_kwh < 1e-6
    assert real == pytest.approx(plan.coste_previsto, abs=1e-6)


def test_8_rd1063_misma_base_de_peajes_en_plan_y_liquidacion():
    banco = _sin_cargas(load_banco("mixto", escenario="rd1063"))
    omie = np.full(96, 0.03)
    omie[72:88] = 0.20  # punta de tarde: compensa cargar de noche
    ent = _ent(banco, date(2025, 1, 8), omie=omie, base=30.0)
    plan, reg, real = _plan_y_ejecucion(banco, ent, banco.cliente.bateria.e_min)
    assert reg["carga_kw"].sum() > 0  # carga de la red (exenta de peajes en este escenario)
    assert real == pytest.approx(plan.coste_previsto, abs=1e-6)


def test_7_el_plan_respeta_el_tope_mensual_conocido(solo_bateria):
    from marea.optim.milp import planificar

    fv = np.zeros(96)
    fv[40:72] = 80.0
    ent = _ent(solo_bateria, date(2024, 4, 10), omie=0.10, base=5.0, fv=fv)
    e0 = solo_bateria.cliente.bateria.e_min
    libre = planificar(solo_bateria, ent, [], Estado(e0, None, {}))
    # Tope agotado: el mes ya lleva 1000 EUR de excedentes y 0 de energía -> verter no vale
    # nada y conviene guardar la FV en la batería.
    agotado = planificar(
        solo_bateria, ent, [], Estado(e0, None, {}), saldo_mes={"2024-04": (0.0, 1000.0)}
    )
    exp_libre = libre.consignas["plan_exp_kw"].sum()
    exp_agotado = agotado.consignas["plan_exp_kw"].sum()
    assert exp_agotado < exp_libre - 1.0
    assert (
        agotado.consignas["bat_kw"].clip(lower=0).sum()
        > libre.consignas["bat_kw"].clip(lower=0).sum()
    )


def test_7_saldo_mensual_causal(solo_bateria):
    from marea.lines.lineas import saldo_mensual

    ent = _ent(solo_bateria, date(2024, 4, 10), omie=0.10, base=10.0)
    reg = pd.DataFrame(
        {"ts_utc": ent.ts, "p_energia": 0.12, "p_exc": 0.09, "imp_kw": 10.0, "exp_kw": 4.0}
    )
    tau = pd.Timestamp("2024-04-10 14:00", tz="Europe/Madrid").tz_convert("UTC")
    m0 = pd.Timestamp("2024-04-11", tz="Europe/Madrid").tz_convert("UTC")
    m2 = pd.Timestamp("2024-04-13", tz="Europe/Madrid").tz_convert("UTC")
    s = saldo_mensual(reg, tau, m0, m2)
    # Conocido hasta tau: 14 h. Ritmo diario = 14 h / (14/24 d). Resto fuera de la ventana:
    # 10 h de hoy + días 13..30 de abril (18 días).
    e_hora, b_hora = 0.12 * 10.0, 0.09 * 4.0
    dias_resto = 10 / 24 + 18
    assert s["2024-04"][0] == pytest.approx(e_hora * 14 + e_hora * 24 * dias_resto)
    assert s["2024-04"][1] == pytest.approx(b_hora * 14 + b_hora * 24 * dias_resto)
    assert saldo_mensual(reg.iloc[:0], tau, m0, m2) == {}
