"""Prueba de tiempo externa (RFC 3161) de los sellos del vivo, con una TSA simulada sin red.

La puntualidad en vivo no depende de git: solo de un sello de tiempo firmado por la TSA,
verificable por terceros con su certificado raíz. Sin prueba, prueba inválida o tardía ->
regla C (el día cuenta igual)."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from marea.jobs import daily_live, horario, score_live, tiempo
from marea.jobs.daily_live import Resultado
from marea.jobs.sellos import AlmacenVivo
from tests.test_vivo import D1, _diario, banco, cfg_repo, loader  # noqa: F401 (fixtures)
from tests.tsa_simulada import TSASimulada

try:
    tiempo.openssl()
except tiempo.SinOpenSSL:  # pragma: no cover
    pytest.skip("Sin openssl", allow_module_level=True)


@pytest.fixture(scope="module")
def tsa(tmp_path_factory):
    return TSASimulada(tmp_path_factory.mktemp("tsa"))


@pytest.fixture(scope="module")
def otra_tsa(tmp_path_factory):
    return TSASimulada(tmp_path_factory.mktemp("otra"))


@pytest.fixture
def ca(tsa, monkeypatch):
    monkeypatch.setenv("MAREA_TSA_CA", str(tsa.ca))
    return tsa.ca


def _sello(alm: AlmacenVivo, dia: date, version: str = "T") -> dict:
    plan = {"dia": dia.isoformat(), "version": version, "tipo": "prueba", "consignas": {}}
    _, sha = alm.guardar_plan(plan)
    return alm.anotar(
        "sello", {"dia": dia.isoformat(), "version": version, "plan_sha256": sha, "a_tiempo": True}
    )


def _manana() -> date:
    return horario.hoy_local(pd.Timestamp.now(tz="UTC")) + timedelta(days=2)


def test_sello_de_tiempo_valido_y_verificable(tmp_path, tsa, ca):
    alm = AlmacenVivo(tmp_path)
    dia = _manana()
    e = _sello(alm, dia)
    res = Resultado(dia.isoformat(), "hecho")
    assert daily_live.probar_tiempo(alm, e, tsa.transporte, res)
    prueba = tiempo.verificar(e["hash"], alm.leer_prueba(dia, "T"))
    assert prueba.valida and abs(prueba.hora_utc - pd.Timestamp.now(tz="UTC")) < pd.Timedelta(
        minutes=5
    )
    plan, motivo, det = score_live.plan_aplicable(alm, "T", dia)
    assert motivo == "plan" and plan is not None and det["tsa_utc"]


def test_sin_prueba_otra_huella_otra_tsa_o_sin_raiz_van_a_regla_c(
    tmp_path, tsa, otra_tsa, ca, monkeypatch
):
    alm = AlmacenVivo(tmp_path)
    dia = _manana()
    e = _sello(alm, dia)
    # Sin prueba: no cuenta como a tiempo (aunque la cadena diga a_tiempo=true).
    assert score_live.plan_aplicable(alm, "T", dia)[:2] == (None, "sin_prueba_tiempo")
    # Prueba de OTRA huella (p. ej. de otro día) copiada encima.
    otro = tiempo.solicitar("0" * 64, tsa.transporte)
    alm.guardar_prueba(dia, "T", otro)
    assert score_live.plan_aplicable(alm, "T", dia)[1] == "prueba_tiempo_invalida"
    # Firmada por una TSA que no es la de confianza.
    alm.guardar_prueba(dia, "T", tiempo.solicitar(e["hash"], otra_tsa.transporte))
    assert score_live.plan_aplicable(alm, "T", dia)[1] == "prueba_tiempo_invalida"
    # Token alterado.
    bueno = tiempo.solicitar(e["hash"], tsa.transporte)
    roto = bytearray(bueno)
    roto[-20] ^= 0xFF
    alm.guardar_prueba(dia, "T", bytes(roto))
    assert score_live.plan_aplicable(alm, "T", dia)[1] == "prueba_tiempo_invalida"
    # Válido, pero sin la raíz de la TSA en el repo: no se puede acreditar.
    alm.guardar_prueba(dia, "T", bueno)
    assert score_live.plan_aplicable(alm, "T", dia)[1] == "plan"
    monkeypatch.setenv("MAREA_TSA_CA", str(tmp_path / "no-existe.pem"))
    assert score_live.plan_aplicable(alm, "T", dia)[1] == "sin_raiz_tsa"


def test_sello_de_tiempo_posterior_al_corte_es_tardio(tmp_path, tsa, ca):
    """Un sello con la cadena diciendo a_tiempo=true pero sellado por la TSA después del
    corte (p. ej. commit con fecha falsa empujado tarde) no cuenta."""
    alm = AlmacenVivo(tmp_path)
    dia = date(2026, 1, 10)  # corte ya pasado: la TSA firma con la hora real (ahora)
    e = _sello(alm, dia)
    alm.guardar_prueba(dia, "T", tiempo.solicitar(e["hash"], tsa.transporte))
    plan, motivo, _ = score_live.plan_aplicable(alm, "T", dia)
    assert plan is None and motivo == "prueba_tiempo_tardia"
    # Sin exigir prueba (modo simulado, sin TSA) el sello vale por sí mismo.
    assert score_live.plan_aplicable(alm, "T", dia, exigir_prueba=False)[1] == "plan"


def test_tsa_caida_no_rompe_el_sello_y_se_reintenta(tmp_path, tsa, ca):
    alm = AlmacenVivo(tmp_path)
    dia = _manana()
    e = _sello(alm, dia)
    res = Resultado(dia.isoformat(), "hecho")

    def caida(_peticion: bytes) -> bytes:
        raise OSError("TSA no disponible")

    assert not daily_live.probar_tiempo(alm, e, caida, res)
    assert "T" in res.sin_prueba and alm.leer_prueba(dia, "T") is None
    assert daily_live.probar_tiempo(alm, e, tsa.transporte, res)
    assert "T" not in res.sin_prueba and alm.leer_prueba(dia, "T")
    assert alm.verificar() == []


def test_la_respuesta_debe_ser_de_la_peticion(tsa):
    respuesta_ajena = tsa.transporte(tiempo.consulta("1" * 64))
    with pytest.raises(RuntimeError):
        tiempo.solicitar("2" * 64, lambda _q: respuesta_ajena)


def test_proceso_diario_guarda_la_prueba_de_cada_sello(
    tmp_path,
    cfg_repo,  # noqa: F811
    loader,  # noqa: F811
    banco,  # noqa: F811
    tsa,
):
    est = tmp_path / "estado"
    res = _diario(est, cfg_repo, D1, loader, banco, tsa=tsa.transporte)
    alm = AlmacenVivo(est)
    assert sorted(res.sellos) == ["C", "C2", "T"] and not res.sin_prueba
    for v in res.sellos:
        sello = alm.sello_valido(v, D1)
        prueba = tiempo.verificar(sello["hash"], alm.leer_prueba(D1, v), ca=tsa.ca)
        assert prueba.valida
