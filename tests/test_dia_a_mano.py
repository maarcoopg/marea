"""Un día reproducido a mano (regla C) y comparado con el simulador y la liquidación.

Día: miércoles 10-abr-2024 (temporada baja -> laborable tipo C). Cliente mixto SIN frío ni
flota y sin FV; carga base constante de 10 kW; OMIE plano de 50 EUR/MWh.

Periodos tipo C: P6 0-8 h (8 h), P5 8-9, 14-18 y 22-24 h (7 h), P4 9-14 y 18-22 h (9 h).
Peaje + cargo 2024 (EUR/kWh): P4 0,010389, P5 0,003561, P6 0,002192.
p_energia = 0,050 + 0,012 (ajustes) + 0,010 (margen) = 0,072 EUR/kWh.

Regla C:
- 00-08 h: carga de red hasta el SoC objetivo de temporada baja (0,40). Se parte de 0,50,
  así que no carga.
- 18-23 h: descarga la demanda neta (10 kW) durante 5 h = 50 kWh AC; salen de la batería
  50 / raiz(0,88) = 53,300 kWh. SoC final = 107,5 - 53,300 = 54,200 kWh (> mínimo 21,5).
- Resto: la red da los 10 kW.

Red (kWh): P6 80; P5 10 (8-9) + 40 (14-18) + 10 (23-24) = 60; P4 50 (9-14) + 0 (18-22).
  Total 190 kWh.
energía  = 190 x 0,072                                   = 13,680000
peajes   = 80 x 0,002192 + 60 x 0,003561 + 50 x 0,010389  =  0,908470
desgaste = 50 x 0,06                                      =  3,000000
liquidación: p_ref = media de p_compra en los 96 cuartos
  = 0,072 + (32 x 0,002192 + 28 x 0,003561 + 36 x 0,010389) / 96 = 0,077665167
  dE = 54,200 - 107,5 = -53,300 kWh -> cargo 53,300 / raiz(0,88) x p_ref = 4,412794
total = 13,68 + 0,90847 + 3,00 + 4,412794 = 22,001264 EUR (sin impuestos)
"""

from __future__ import annotations

import dataclasses
import math
from datetime import date

import numpy as np
import pytest

from marea.banco import load_banco
from marea.lines.controladores import ReglaC
from marea.sim.entradas import preparar
from marea.sim.fisica import Estado, Simulador
from marea.sim.liquidacion import liquidar
from marea.timeutils import quarter_hours_utc


def test_dia_reproducido_a_mano():
    b = load_banco("mixto")
    banco = dataclasses.replace(b, cliente=dataclasses.replace(b.cliente, frio=None, flota=None))
    idx = quarter_hours_utc(date(2024, 4, 10))
    n = len(idx)
    ent = preparar(
        banco,
        idx,
        omie_eur_kwh=np.full(n, 0.050),
        base_kw=np.full(n, 10.0),
        fv_kw=np.zeros(n),
        t_ext=np.full(n, 15.0),
    )
    r = Simulador(banco).ejecutar(ent, [], Estado(107.5, None, {}), ReglaC(banco))
    coste, _ = liquidar(r.registros, r.estado, banco)

    eta = math.sqrt(0.88)
    assert r.registros["imp_kw"].sum() * 0.25 == pytest.approx(190.0)
    assert r.estado.e_bat == pytest.approx(107.5 - 50 / eta)
    assert coste.energia == pytest.approx(190 * 0.072)
    assert coste.peajes == pytest.approx(80 * 0.002192 + 60 * 0.003561 + 50 * 0.010389)
    assert coste.desgaste == pytest.approx(3.0)
    p_ref = 0.072 + (32 * 0.002192 + 28 * 0.003561 + 36 * 0.010389) / 96
    assert coste.liquidacion == pytest.approx((50 / eta) / eta * p_ref)
    assert coste.excedentes == 0.0
    assert coste.total == pytest.approx(22.001264, abs=1e-6)
