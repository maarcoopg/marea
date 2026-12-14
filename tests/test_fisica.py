"""Física del simulador: RTE, límites de red, vertido, frío, flota forzada, 23/25 h,
tope de compensación y liquidación final."""

from __future__ import annotations

import dataclasses
from datetime import date

import numpy as np
import pandas as pd
import pytest

from marea.banco import load_banco
from marea.sim.entradas import DT_H, preparar
from marea.sim.fisica import Estado, EstadoVE, Simulador
from marea.sim.flota import Sesion
from marea.sim.liquidacion import costes_diarios, liquidacion_final, liquidar
from marea.timeutils import quarter_hours_utc


@pytest.fixture(scope="module")
def banco():
    return load_banco("mixto")


@pytest.fixture(scope="module")
def solo_bateria(banco):
    """Cliente mixto sin frío ni flota (para aislar la batería)."""
    return dataclasses.replace(
        banco, cliente=dataclasses.replace(banco.cliente, frio=None, flota=None)
    )


def _ent(banco, dias, *, base=10.0, fv=0.0, omie=0.05, t=15.0):
    idx = quarter_hours_utc(dias[0])
    for d in dias[1:]:
        idx = idx.append(quarter_hours_utc(d))
    n = len(idx)
    f = lambda x: np.broadcast_to(np.asarray(x, dtype=float), (n,)).copy()  # noqa: E731
    return preparar(banco, idx, omie_eur_kwh=f(omie), base_kw=f(base), fv_kw=f(fv), t_ext=f(t))


class Fijo:
    """Controlador de prueba: consignas fijas o funciones de (k, estado, neto)."""

    def __init__(self, bat=0.0, frio=0.0, ve=None):
        self.b, self.f, self.v = bat, frio, ve

    def cargas(self, k, ent, estado):
        f = self.f(k, estado) if callable(self.f) else self.f
        v = self.v(k, estado) if callable(self.v) else (self.v or {})
        return f, v

    def bateria(self, k, ent, estado, neto):
        return self.b(k, estado, neto) if callable(self.b) else self.b


def _estado(banco, **kw):
    b = banco.cliente.bateria
    return Estado(kw.get("e", b.e_inicial), kw.get("t"), kw.get("ve", {}))


def test_rte_repartida_entre_carga_y_descarga(solo_bateria):
    b = solo_bateria.cliente.bateria
    ent = _ent(solo_bateria, [date(2024, 4, 10)], base=50.0)

    def bat(k, est, neto):
        if k < 4:
            return 40.0  # 40 kW durante 1 h = 40 kWh AC de la red
        return -min((est.e_bat - b.e_inicial) * b.eta_d / DT_H, 1000.0)

    r = Simulador(solo_bateria).ejecutar(ent, [], _estado(solo_bateria), Fijo(bat=bat))
    reg = r.registros
    entra = reg["carga_kw"].sum() * DT_H
    sale = reg["descarga_kw"].sum() * DT_H
    assert entra == pytest.approx(40.0)
    assert reg["e_bat"].iloc[3] - b.e_inicial == pytest.approx(40.0 * np.sqrt(0.88))
    assert r.estado.e_bat == pytest.approx(b.e_inicial)
    assert sale / entra == pytest.approx(0.88)


def test_soc_y_potencia_acotados(solo_bateria):
    b = solo_bateria.cliente.bateria
    ent = _ent(solo_bateria, [date(2024, 4, 13)], base=80.0)  # sábado: P6, contratada 100
    r = Simulador(solo_bateria).ejecutar(ent, [], _estado(solo_bateria), Fijo(bat=500.0))
    assert r.registros["carga_kw"].max() <= 20.0 + 1e-9  # 100 contratada - 80 de base
    assert r.registros["e_bat"].max() <= b.e_max + 1e-9
    r = Simulador(solo_bateria).ejecutar(ent, [], _estado(solo_bateria), Fijo(bat=-500.0))
    assert r.registros["descarga_kw"].max() <= b.potencia_kw + 1e-9
    assert r.registros["e_bat"].min() >= b.e_min - 1e-9
    assert r.estado.e_bat == pytest.approx(b.e_min)


def test_limite_de_importacion_y_exceso(solo_bateria):
    ent = _ent(solo_bateria, [date(2024, 4, 13)], base=120.0)
    r = Simulador(solo_bateria).ejecutar(ent, [], _estado(solo_bateria, e=21.5), Fijo(bat=50.0))
    reg = r.registros
    assert (reg["carga_kw"] == 0).all()  # la batería cede primero
    assert reg["exceso_kw"].to_numpy() == pytest.approx(20.0)
    assert reg["imp_kw"].to_numpy() == pytest.approx(120.0)


def test_vertido_limitado_y_bateria_sin_exportar(solo_bateria):
    ent = _ent(solo_bateria, [date(2024, 4, 10)], base=0.0, fv=200.0)
    sim = Simulador(solo_bateria)
    r = sim.ejecutar(ent, [], _estado(solo_bateria), Fijo(bat=-108.0))
    reg = r.registros
    assert (reg["descarga_kw"] == 0).all()
    assert reg["exp_kw"].max() == pytest.approx(60.0)
    assert reg["fv_usada_kw"].max() == pytest.approx(60.0)
    assert (reg["exp_kw"] <= reg["fv_usada_kw"] + 1e-9).all()


def test_frio_dentro_de_banda(banco):
    sin_flota = dataclasses.replace(banco, cliente=dataclasses.replace(banco.cliente, flota=None))
    fr = sin_flota.cliente.frio
    sim = Simulador(sin_flota)
    calor = _ent(sin_flota, [date(2024, 7, 10)], t=33.0)
    r = sim.ejecutar(calor, [], _estado(sin_flota, t=2.0), Fijo(frio=0.0))
    assert r.registros["t_frio"].max() <= fr.t_max + 1e-9
    assert r.registros["frio_kw"].max() > 0  # el guardián enciende el compresor
    # Temperatura exterior de diseño (40 C) en laborable: el control por defecto (termostato
    # 2 +-0,5 C) mantiene la banda sin que el guardián tenga que intervenir.
    from marea.lines.controladores import ControlPorDefecto

    horno = _ent(sin_flota, [date(2024, 7, 10), date(2024, 7, 11)], t=40.0)
    r = sim.ejecutar(horno, [], _estado(sin_flota, t=2.0), ControlPorDefecto(sin_flota))
    assert r.registros["t_frio"].max() <= 2.5 + 0.5  # holgura de un cuarto sobre la histéresis
    assert (r.registros["frio_kw"] <= fr.compresor_kw + 1e-9).all()
    assert (r.registros["sp_frio_kw"] == r.registros["frio_kw"]).mean() > 0.95
    frio_ext = _ent(sin_flota, [date(2024, 1, 10)], t=0.0)
    r = sim.ejecutar(frio_ext, [], _estado(sin_flota, t=2.0), Fijo(frio=fr.compresor_kw))
    assert r.registros["t_frio"].min() >= fr.t_min - 1e-9
    # Paso de Euler a mano en el primer cuarto con consigna 0
    r = sim.ejecutar(calor, [], _estado(sin_flota, t=2.0), Fijo(frio=0.0))
    q = fr.carga_interna_kw + fr.ua_kw_k * (33.0 - 2.0)  # 00:00, sin carga laborable
    assert r.registros["t_frio"].iloc[0] == pytest.approx(2.0 + DT_H / 40 * q)


def test_flota_forzada_cumple_la_salida(banco):
    sin_frio = dataclasses.replace(banco, cliente=dataclasses.replace(banco.cliente, frio=None))
    ent = _ent(sin_frio, [date(2024, 4, 10), date(2024, 4, 11)])
    t = ent.ts
    ses = [Sesion(0, t[70], t[96 + 27], 45.0), Sesion(1, t[72], t[96 + 26], 20.0)]
    r = Simulador(sin_frio).ejecutar(ent, ses, _estado(sin_frio), Fijo(ve={}))
    reg = r.registros
    assert r.ve_incumplida_kwh == pytest.approx(0.0, abs=1e-6)
    entregado = reg["ve_kw"].sum() * DT_H * 0.92
    assert entregado == pytest.approx(65.0)
    assert reg["ve_forzada_kw"].sum() > 0
    assert (reg["ve_kw"] <= 22.0 + 1e-9).all()
    # Sin carga antes de la llegada ni después de la salida
    assert reg["ve_kw"].iloc[:70].sum() == 0 and reg["ve_kw"].iloc[96 + 27 :].sum() == 0


def test_estado_inicial_flota_y_continuidad(banco):
    sin_frio = dataclasses.replace(banco, cliente=dataclasses.replace(banco.cliente, frio=None))
    ent = _ent(sin_frio, [date(2024, 4, 10)])
    est = _estado(sin_frio, ve={0: EstadoVE(ent.ts[30], 10.0)})
    sim = Simulador(sin_frio)
    r = sim.ejecutar(ent, [], est, Fijo(ve={0: 11.0}))
    assert r.registros["ve_kw"].sum() * DT_H * 0.92 == pytest.approx(10.0)
    # Simular en dos tramos da lo mismo que en uno (estado arrastrado)
    a = sim.ejecutar(ent.tramo(0, 40), [], est, Fijo(ve={0: 11.0}))
    b = sim.ejecutar(ent.tramo(40, ent.n), [], a.estado, Fijo(ve={0: 11.0}))
    juntos = pd.concat([a.registros, b.registros], ignore_index=True)
    assert np.allclose(juntos["ve_kw"], r.registros["ve_kw"])


@pytest.mark.parametrize(("dia", "n"), [(date(2024, 3, 31), 92), (date(2024, 10, 27), 100)])
def test_dias_de_23_y_25_horas(solo_bateria, dia, n):
    ent = _ent(solo_bateria, [dia], base=10.0)
    r = Simulador(solo_bateria).ejecutar(ent, [], _estado(solo_bateria), Fijo())
    assert len(r.registros) == n
    d = costes_diarios(r.registros, solo_bateria)
    assert len(d) == 1 and d["dia"].iloc[0] == dia
    assert d["imp_kwh"].iloc[0] == pytest.approx(10.0 * n / 4)


def test_tope_mensual_de_compensacion(solo_bateria):
    # Marzo: solo importa. Abril: vierte mucho e importa poco -> el tope ata en abril y el
    # saldo de marzo no se arrastra (sin remanente entre meses).
    marzo = _ent(solo_bateria, [date(2024, 3, 28)], base=50.0, fv=0.0, omie=0.10)
    abril = _ent(solo_bateria, [date(2024, 4, 10)], base=5.0, fv=0.0, omie=0.10)
    abril.fv_kw[40:72] = 65.0  # 10:00-18:00 locales (UTC+2)
    sim = Simulador(solo_bateria)
    r1 = sim.ejecutar(marzo, [], _estado(solo_bateria), Fijo())
    r2 = sim.ejecutar(abril, [], r1.estado, Fijo())
    reg = pd.concat([r1.registros, r2.registros], ignore_index=True)
    coste, dias = liquidar(reg, r2.estado, solo_bateria)
    p_en = 0.10 + 0.012 + 0.010
    imp_abril = 5.0 * 16  # 16 h sin FV
    exp_abril = 60.0 * 8  # vertido limitado a 60 kW
    bruto = (0.10 - 0.010) * exp_abril
    tope = p_en * imp_abril
    assert bruto > tope
    assert coste.excedentes == pytest.approx(tope)
    assert coste.excedentes_perdidos == pytest.approx(bruto - tope)
    assert coste.meses_con_tope == 1
    assert dias["excedentes"].sum() == pytest.approx(coste.excedentes)


def test_liquidacion_final_a_mano(banco):
    ent = _ent(banco, [date(2024, 4, 10)], omie=0.05)
    reg = pd.DataFrame(
        {
            "ts_utc": ent.ts,
            "periodo": ent.periodo,
            "p_energia": ent.p_energia,
            "peaje": ent.peaje,
        }
    )
    b, fr = banco.cliente.bateria, banco.cliente.frio
    p = ent.p_energia + ent.peaje
    p_ref, p_valle = p.mean(), p[ent.periodo == 6].mean()
    est = Estado(b.e_inicial + 20.0, 3.0, {0: EstadoVE(ent.ts[-1], 10.0)})
    liq = liquidacion_final(reg, est, banco)
    assert liq["bateria"] == pytest.approx(-20.0 * np.sqrt(0.88) * p_ref)
    assert liq["flota"] == pytest.approx(10.0 / 0.92 * p_valle)
    assert liq["frio"] == pytest.approx(fr.capacidad_kwh_k * 1.0 / 2.8 * p_valle)
    est = Estado(b.e_inicial - 20.0, 2.0, {})
    liq = liquidacion_final(reg, est, banco)
    assert liq["bateria"] == pytest.approx(20.0 / np.sqrt(0.88) * p_ref)
    assert liq["frio"] == pytest.approx(0.0) and liq["flota"] == 0.0
