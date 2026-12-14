"""Permiso ``vivo_entrenamiento`` (cambio de protocolo aprobado por Marco el 15/12/2026).

(a) El proceso en vivo puede LEER la caja y el puente para entrenar y alimentar previsores.
(b) La puntuación del vivo, los experimentos, el backtest, la auditoría y los manifiestos
    siguen sin poder tocar fechas de la caja, también con el permiso activo.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from marea.banco import load_banco
from marea.data.loader import (
    DataLoader,
    MemoryBackend,
    _live_process_access,
    _live_training_access,
    live_training_granted,
    vault_access_granted,
)
from marea.errors import ProtocolError, VaultLocked
from marea.forecast.base import Cadencia
from marea.forecast.consumo import ConsumoEstacional, ConsumoLGBM
from marea.jobs import nucleo, plan_dia, score_live
from marea.jobs.sellos import AlmacenVivo
from marea.protocol import provenance
from marea.protocol.zones import load_zones
from marea.timeutils import local_midnight_utc
from tests import sintetico

CAJA = ("2026-06-01", "2026-06-08")
CONFIG = "previsores:\n  precio: {tipo: persistencia}\n  consumo: {tipo: persistencia}\n"


@pytest.fixture(scope="module")
def zones():
    return load_zones()


@pytest.fixture(scope="module")
def loader(zones):
    fr = sintetico.frames("2026-05-01", "2027-01-20")
    fr[nucleo.SERIE_CONSUMO_VIVO] = fr.pop(sintetico.SERIES["consumo"])
    return DataLoader(MemoryBackend(fr), zones, cache=True)


def test_a_el_vivo_lee_la_caja_para_entrenar(loader):
    serie = sintetico.SERIES["precio"]
    with _live_process_access("vivo"), _live_training_access("vivo_entrenamiento"):
        assert live_training_granted() and not vault_access_granted()
        df = loader.get(serie, *CAJA)
        assert len(df) == 7 * 24
        # Un ajuste en memoria del vivo puede usar la caja...
        assert provenance.range_problems(*CAJA, load_zones(), entrenamiento_vivo=True) == []
    # ...pero fuera del permiso, no (y lo leído con permiso no quedó en la caché).
    with _live_process_access("vivo"), pytest.raises(VaultLocked):
        loader.get(serie, *CAJA)
    with pytest.raises(VaultLocked):
        loader.get(serie, *CAJA)


def test_a_el_plan_del_vivo_usa_historia_de_la_caja(tmp_path, loader, monkeypatch):
    """D = 16/12/2026: la persistencia necesita consumo de D-7 (caja) y FV de un día
    completo con ERA5 (caja). Sin el permiso caería a respaldo; con él hay plan."""
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-prueba")
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")
    dia = date(2026, 12, 16)
    banco = load_banco("mixto")
    modo = nucleo.Modo("vivo", load_zones())
    plan = plan_dia.plan_version(
        dia, cfg, "T", AlmacenVivo(tmp_path / "e"), modo, dia, loader=loader, banco=banco
    )
    assert len(plan["consignas"]["ts_utc"]) == 96
    texto = str(plan)
    assert "2026-06" not in texto  # el plan no expone nada de fechas de la caja


def _contexto(banco, loader, modo, dia):
    m0 = local_midnight_utc(dia)
    fd = nucleo.fuente(banco, loader, modo, m0, m0 + pd.Timedelta(days=2))
    ctx = nucleo.ContextoVivo(banco, fd, loader, modo.zones, artefactos_dir=None)
    ctx.inicio_modo = modo.inicio
    return ctx


def test_a_el_consumo_del_vivo_aprende_del_cliente_vivo(zones, monkeypatch):
    """Los previsores de consumo leen la serie del cliente del modo (antes: siempre la de
    Desarrollo, también en el vivo). Las dos series difieren para que se note cuál se usa."""
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-prueba")
    fr = sintetico.frames("2026-05-01", "2027-01-20")
    dev = fr[sintetico.SERIES["consumo"]]
    fr[nucleo.SERIE_CONSUMO_VIVO] = dev.assign(consumo_pu=dev["consumo_pu"] * 1.5)
    ld = DataLoader(MemoryBackend(fr), zones, cache=True)
    banco = load_banco("mixto")
    dia = date(2026, 12, 16)
    tau = pd.Timestamp("2026-12-15T13:00Z")
    idx = pd.date_range(local_midnight_utc(dia), periods=96, freq="15min")
    modo = nucleo.Modo("vivo", zones).para_entrenar()
    with modo.permiso():
        ctx = _contexto(banco, ld, modo, dia)
        est = ConsumoEstacional(ctx)
        assert est.serie == nucleo.SERIE_CONSUMO_VIVO
        assert ConsumoLGBM(ctx, Cadencia()).est.serie == nucleo.SERIE_CONSUMO_VIVO
        pred = est.prever(tau, idx)
        vivo = ConsumoEstacional(ctx, nucleo.SERIE_CONSUMO_VIVO).prever(tau, idx)
        de_dev = ConsumoEstacional(ctx, sintetico.SERIES["consumo"]).prever(tau, idx)
    assert np.isfinite(pred).all()
    np.testing.assert_allclose(pred, vivo)
    np.testing.assert_allclose(pred, de_dev * 1.5)
    # En el modo simulado (Desarrollo) sigue siendo la serie de Desarrollo.
    ctx_sim = _contexto(banco, ld, nucleo.Modo("simulado", zones), date(2024, 4, 9))
    assert ConsumoEstacional(ctx_sim).serie == sintetico.SERIES["consumo"]


def test_a_plan_vivo_con_consumo_estacional_sin_serie_de_desarrollo(tmp_path, loader, monkeypatch):
    """Con solo la serie del cliente vivo, el previsor de consumo no cae a respaldo."""
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-prueba")
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "previsores:\n  precio: {tipo: persistencia}\n  consumo: {tipo: estacional}\n",
        encoding="utf-8",
    )
    dia = date(2026, 12, 16)
    modo = nucleo.Modo("vivo", load_zones())
    plan = plan_dia.plan_version(
        dia,
        cfg,
        "T",
        AlmacenVivo(tmp_path / "e"),
        modo,
        dia,
        loader=loader,
        banco=load_banco("mixto"),
    )
    consumo = plan["respaldos_prevision"]["base_kw"]
    assert consumo["cuartos"] > 0 and consumo["respaldo"] == 0


def test_b_el_permiso_solo_existe_dentro_del_vivo():
    with pytest.raises(ProtocolError), _live_training_access("x"):
        pass
    with pytest.raises(ValueError):
        nucleo.Modo("simulado", load_zones(), entrenamiento=True)


def test_b_la_puntuacion_nunca_corre_con_el_permiso(tmp_path):
    with (
        _live_process_access("vivo"),
        _live_training_access("vivo_entrenamiento"),
        pytest.raises(ProtocolError, match="score_live"),
    ):
        score_live.puntuar(estado=tmp_path, modo="vivo", db=None)


def test_b_la_puntuacion_no_lee_la_caja(loader, zones):
    """La puntuación usa el modo sin entrenamiento: con el permiso del vivo, la caja falla."""
    banco = load_banco("mixto")
    m = nucleo.Modo("vivo", zones)
    assert not m.entrenamiento and m.inicio == zones.zonas["puente"].start_utc
    with m.permiso(), pytest.raises(VaultLocked):
        nucleo.fuente(
            banco,
            loader,
            m,
            pd.Timestamp("2026-06-01", tz="UTC"),
            pd.Timestamp("2026-06-03", tz="UTC"),
        ).reales(pd.Timestamp("2026-06-01T22:00Z"), pd.Timestamp("2026-06-02T22:00Z"))


def test_b_experimentos_backtest_y_auditoria_prohibidos_con_el_permiso(tmp_path):
    from marea.backtest import runner
    from marea.data import auditoria
    from marea.protocol import experimentos
    from marea.protocol.registry import Registry

    with _live_process_access("vivo"), _live_training_access("vivo_entrenamiento"):
        with pytest.raises(ProtocolError, match="exp run"):
            experimentos.correr_experimento(
                "EXP-0001", tmp_path / "c.yaml", registry=Registry(tmp_path / "r")
            )
        with pytest.raises(ProtocolError, match="backtest"):
            runner.ejecutar(date(2024, 4, 8), date(2024, 4, 9))
        with pytest.raises(ProtocolError, match="auditoría"):
            auditoria.escribir_informe(root=tmp_path, destino=tmp_path / "a.md")


def test_b_ningun_manifiesto_escrito_toca_la_caja(tmp_path):
    art = tmp_path / "modelo.bin"
    art.write_bytes(b"x")
    with _live_process_access("vivo"), _live_training_access("vivo_entrenamiento"):
        with pytest.raises(VaultLocked):
            provenance.write_manifest(
                art, inicio=CAJA[0], fin=CAJA[1], hash_entradas="h", repo=tmp_path
            )
        # Sin la marca de ajuste en memoria, el rango con caja sigue siendo un problema.
        assert provenance.range_problems(*CAJA, load_zones())
