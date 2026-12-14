"""Regresiones de la revisión de Codex de la Fase 2 (cada prueba fallaba antes del arreglo)."""

from __future__ import annotations

import dataclasses
from datetime import date

import numpy as np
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
