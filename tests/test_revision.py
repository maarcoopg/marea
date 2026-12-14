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
