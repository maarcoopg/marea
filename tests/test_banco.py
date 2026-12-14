"""Banco congelado: hash, bloqueo, calendario P1-P6 (festivos, 23/25 h), tarifa por vigencia."""

from __future__ import annotations

import shutil
from datetime import date

import numpy as np
import pandas as pd
import pytest
import yaml

from marea.banco import bloqueo, load_banco
from marea.errors import BancoLockMismatch, ProtocolError
from marea.timeutils import quarter_hours_utc


@pytest.fixture(scope="module")
def banco():
    return load_banco("mixto")


def _p(banco, local: str) -> int:
    ts = pd.DatetimeIndex([pd.Timestamp(local, tz="Europe/Madrid").tz_convert("UTC")])
    return int(banco.calendario.periodo(ts)[0])


def test_hash_estable_y_bloqueo(tmp_path):
    d = tmp_path / "v1"
    shutil.copytree(bloqueo.BANCO_DIR, d)
    (d / bloqueo.LOCK_NAME).unlink(missing_ok=True)
    h = bloqueo.hash_banco(d)
    assert h == bloqueo.hash_banco(d)
    assert bloqueo.verify_lock(d) is None
    data = bloqueo.lock(d, version="banco-v1")
    assert data["sha256"] == h and bloqueo.verify_lock(d) == h
    with pytest.raises(ProtocolError):
        bloqueo.lock(d, version="banco-v1")
    # CRLF no cambia el hash; un cambio de contenido sí.
    p = d / "precios.yaml"
    p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
    assert bloqueo.verify_lock(d) == h
    p.write_text(p.read_text(encoding="utf-8").replace("0.010", "0.011", 1), encoding="utf-8")
    with pytest.raises(BancoLockMismatch):
        bloqueo.verify_lock(d)


def test_periodos_laborable_temporada_alta(banco):
    # Miércoles 8-ene-2025 (alta, tipo A)
    assert _p(banco, "2025-01-08 03:00") == 6
    assert _p(banco, "2025-01-08 08:30") == 2
    assert _p(banco, "2025-01-08 10:00") == 1
    assert _p(banco, "2025-01-08 16:00") == 2
    assert _p(banco, "2025-01-08 19:45") == 1
    assert _p(banco, "2025-01-08 23:15") == 2
    # Abril (baja, tipo C) y junio (media, B1)
    assert _p(banco, "2024-04-10 10:00") == 4
    assert _p(banco, "2024-04-10 15:00") == 5
    assert _p(banco, "2024-06-12 10:00") == 3


def test_festivos_p6(banco):
    assert _p(banco, "2024-08-15 12:00") == 6  # jueves, Asunción
    assert _p(banco, "2025-01-06 12:00") == 6  # lunes, Reyes (mención expresa)
    assert _p(banco, "2024-03-29 10:00") == 2  # Viernes Santo NO es P6 (fecha móvil)
    assert _p(banco, "2024-04-13 10:00") == 6  # sábado


@pytest.mark.parametrize(("dia", "n"), [(date(2024, 3, 31), 92), (date(2024, 10, 27), 100)])
def test_dias_23_25_horas(banco, dia, n):
    idx = quarter_hours_utc(dia)
    assert len(idx) == n
    assert (banco.calendario.periodo(idx) == 6).all()  # domingos y cambio dentro de P6


def test_cambio_de_hora_en_laborable_sigue_p6(banco):
    # Las 02-03 h existen o se repiten siempre dentro de P6 (0-8 h) en cualquier tipo de día.
    idx = quarter_hours_utc(date(2024, 10, 28))
    local = idx.tz_convert("Europe/Madrid")
    per = banco.calendario.periodo(idx)
    assert (per[local.hour < 8] == 6).all()


def test_tarifa_por_vigencia(banco):
    raw = yaml.safe_load((bloqueo.BANCO_DIR / "tarifa.yaml").read_text(encoding="utf-8"))
    for v in raw["vigencias"]:
        assert np.allclose(np.add(v["peaje_energia"], v["cargo_energia"]), v["total_energia"])
        assert np.allclose(
            np.add(v["peaje_potencia"], v["cargo_potencia"]), v["total_potencia"], atol=2e-6
        )
    t = banco.tarifa
    assert t.vigencia(date(2021, 9, 16)).energia[0] == pytest.approx(0.020793)
    assert t.vigencia(date(2021, 9, 15)).energia[0] == pytest.approx(0.077436)
    assert t.vigencia(date(2024, 2, 14)).energia[5] == pytest.approx(0.002192)
    assert t.vigencia(date(2025, 7, 1)).energia[0] == pytest.approx(0.061031)
    with pytest.raises(ValueError):
        t.vigencia(date(2021, 5, 31))
    idx = quarter_hours_utc(date(2025, 1, 8))
    per = banco.calendario.periodo(idx)
    e = t.energia(idx, per)
    assert e[per == 1] == pytest.approx(0.061031)
    assert e[per == 6] == pytest.approx(0.002631)


def test_sensibilidades(banco):
    b = load_banco("solo_flota", cambios={"comunes.bateria.ventana_soc": [0.2, 0.8]})
    assert b.cliente.bateria.soc_min == 0.2 and b.cliente.planta.kwp == 60
    assert b.cliente.frio is None and b.cliente.flota is not None
    b2 = load_banco(cambios={"precios.margen_mas_ajustes_eur_kwh": 0.044})
    assert b2.precios.margen_eur_kwh + b2.precios.ajustes_eur_kwh == pytest.approx(0.044)
    assert b2.sha256 == banco.sha256 and b2.cambios
    with pytest.raises(KeyError):
        load_banco(cambios={"comunes.bateria.no_existe": 1})
    assert load_banco(escenario="rd1063").precios.carga_bateria_sin_peajes
