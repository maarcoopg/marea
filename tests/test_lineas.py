"""Líneas y planificador sobre datos sintéticos servidos por el cargador (mismo camino que
el backtest real): invariantes físicos, plan perfecto = ejecución, D perfecto = E, orden de
costes, tiempos y que nunca se toca la caja."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from marea.backtest.datos import FuenteDatos
from marea.backtest.runner import comprobar_rango, ejecutar
from marea.banco import load_banco
from marea.errors import ProtocolError
from marea.lines.lineas import correr_optimizador
from marea.lines.previsores import PrevisorPerfecto
from marea.protocol.zones import load_zones
from marea.timeutils import local_midnight_utc
from tests import sintetico

DESDE, HASTA = date(2024, 4, 8), date(2024, 4, 12)  # lunes a viernes (incluye fin de semana VE)
LINEAS = ("A", "B", "C", "C2", "D", "E")


@pytest.fixture(scope="module")
def banco():
    return load_banco("mixto")


@pytest.fixture(scope="module")
def corrida(banco):
    loader = sintetico.loader("2024-03-15", "2024-04-25")
    return ejecutar(
        DESDE, HASTA, lineas=LINEAS, loader=loader, banco=banco, series=sintetico.SERIES
    )


@pytest.mark.parametrize("linea", LINEAS)
def test_invariantes_fisicos(corrida, banco, linea):
    r = corrida["resultados"][linea]
    g = r.registros
    cli, b = banco.cliente, banco.cliente.bateria
    balance = (
        g.imp_kw
        - g.exp_kw
        - (g.base_kw + g.frio_kw + g.ve_kw + g.carga_kw - g.descarga_kw - g.fv_usada_kw)
    )
    assert np.abs(balance).max() < 1e-9
    assert (g.carga_kw * g.descarga_kw == 0).all()  # nunca a la vez
    assert (g.imp_kw * g.exp_kw == 0).all()
    assert g.e_bat.between(b.e_min - 1e-9, b.e_max + 1e-9).all()
    assert (g.carga_kw <= b.potencia_kw + 1e-9).all() and (
        g.descarga_kw <= b.potencia_kw + 1e-9
    ).all()
    assert (g.exp_kw <= cli.limite_vertido_kw + 1e-9).all()
    assert (g.exp_kw <= g.fv_usada_kw + 1e-9).all()
    assert (g.fv_usada_kw <= g.fv_kw + 1e-9).all()
    assert g.t_frio.between(cli.frio.t_min - 1e-9, cli.frio.t_max + 1e-9).all()
    pmax = np.asarray(cli.potencias_contratadas_kw)[g.periodo - 1]
    assert (g.imp_kw <= pmax + g.exceso_kw + 1e-9).all()
    assert r.ve_incumplida_kwh == pytest.approx(0.0, abs=1e-6)
    if linea in ("A", "B"):
        assert (g.carga_kw == 0).all() and (g.descarga_kw == 0).all()
    if linea == "A":
        assert (g.fv_usada_kw == 0).all()


def test_plan_perfecto_se_ejecuta_sin_recortes(corrida):
    r = corrida["resultados"]["E"]
    g = r.registros
    assert np.abs(g.sp_bat_kw - (g.carga_kw - g.descarga_kw)).max() < 1e-6
    assert np.abs(g.sp_frio_kw - g.frio_kw).max() < 1e-6
    assert np.abs(g.sp_ve_kw - g.ve_kw).max() < 1e-6
    assert g.ve_forzada_kw.max() < 1e-6
    previsto = sum(p["coste_previsto"] for p in r.planes)
    real = (r.dias.energia + r.dias.peajes - r.dias.exc_bruto + r.dias.desgaste).sum()
    assert real == pytest.approx(previsto, abs=1e-6)
    assert max(p["simultaneidad_kwh"] for p in r.planes) < 1e-6
    assert max(p["holguras"] for p in r.planes) < 1e-6


def test_tiempo_del_planificador(corrida):
    for linea in ("D", "E"):
        assert max(p["segundos"] for p in corrida["resultados"][linea].planes) < 5.0


def test_orden_de_costes(corrida):
    c = {k: r.coste.total for k, r in corrida["resultados"].items()}
    assert c["E"] <= c["D"] + 1e-6  # E <= D con error de previsión
    assert c["E"] <= c["C"] + 1e-6 and c["E"] <= c["C2"] + 1e-6
    assert c["B"] <= c["A"]
    m = corrida["resumen"]["metricas"]
    assert m["comparador"] in ("C", "C2")
    assert m["ahorro_eur"]["E"] >= m["ahorro_eur"]["D"] - 1e-6


def test_D_con_prevision_perfecta_es_E(corrida, banco):
    loader = sintetico.loader("2024-03-15", "2024-04-25")
    ini, fin = local_midnight_utc(DESDE), local_midnight_utc(HASTA)
    fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, limite=None, series=sintetico.SERIES)
    d = correr_optimizador("D", banco, fuente, PrevisorPerfecto(fuente), DESDE, HASTA)
    e = corrida["resultados"]["E"]
    assert d.coste.total == pytest.approx(e.coste.total, abs=1e-6)
    assert np.allclose(d.registros.e_bat, e.registros.e_bat)


def test_rango_fuera_de_desarrollo(corrida):
    zones = load_zones()
    with pytest.raises(ProtocolError):
        comprobar_rango(date(2026, 1, 2), date(2026, 1, 3), zones)
    with pytest.raises(ProtocolError):
        comprobar_rango(date(2024, 3, 1), date(2024, 3, 10), zones)  # pre-entrenamiento


def test_final_de_desarrollo_no_toca_la_caja(banco):
    # Datos sintéticos que llegan hasta 2026: la ventana D+1 del último día se recorta al
    # final de Desarrollo y el cargador (zonas reales) no lanza VaultLocked.
    loader = sintetico.loader("2025-12-01", "2026-01-05")
    out = ejecutar(
        date(2025, 12, 30),
        date(2025, 12, 31),
        lineas=("C", "E"),
        loader=loader,
        banco=banco,
        series=sintetico.SERIES,
    )
    assert len(out["resultados"]["E"].dias) == 2
