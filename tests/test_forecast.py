"""Previsores de la Fase 3: sin fuga (recortar el futuro no cambia nada), procedencia y
coherencia con la persistencia trivial. Datos sintéticos por el mismo cargador."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from marea.backtest.datos import FuenteDatos
from marea.banco import load_banco
from marea.data.loader import DataLoader, MemoryBackend
from marea.errors import ProtocolError, VaultLocked
from marea.forecast.base import Cadencia, Contexto, Reentrenable, corte_horizonte, decision
from marea.forecast.combinado import PrevisorExperimento
from marea.forecast.consumo import ConsumoEstacional, ConsumoLGBM
from marea.forecast.meteo import FVCorregida, FVMeteo, TempMeteo
from marea.forecast.precio import PrecioLGBM, PrecioSemanal
from marea.lines.previsores import PrevisorPersistencia
from marea.protocol import provenance
from marea.timeutils import local_midnight_utc
from tests import sintetico

DESDE, HASTA = "2024-01-01", "2024-05-01"
PUNTOS = ("zaragoza", "madrid", "sevilla", "badajoz")


def meteo_prevista(real: pd.DataFrame, semilla: int) -> pd.DataFrame:
    """Previous Runs sintéticas: plazos 1-3, emisión = floor6(etiqueta) - N días, +14 h."""
    rng = np.random.default_rng(semilla)
    partes = []
    etiqueta = real["ts_utc"] + pd.Timedelta("1h")
    for n in (1, 2, 3):
        emision = etiqueta.dt.floor("6h") - pd.Timedelta(days=n)
        df = real.drop(columns="available_at").copy()
        ruido = 1 + 0.1 * n * rng.standard_normal(len(df))
        for c in ("shortwave_radiation", "direct_normal_irradiance", "diffuse_radiation"):
            df[c] = (df[c] * ruido).clip(lower=0)
        df["temperature_2m"] += n * rng.standard_normal(len(df))
        df["cloud_cover"] = 50.0
        df["wind_speed_100m"] = 20 + 5 * rng.standard_normal(len(df))
        df["plazo_dias"] = n
        df["available_at"] = emision + pd.Timedelta(hours=14)
        partes.append(df)
    return pd.concat(partes, ignore_index=True)


@pytest.fixture(scope="module")
def frames():
    f = sintetico.frames(DESDE, HASTA)
    real = f[sintetico.SERIES["meteo"]]
    for i, p in enumerate(PUNTOS):
        f[f"meteo_prev__ecmwf_ifs025__{p}"] = meteo_prevista(real, 10 + i)
    f["meteo_prev__icon_eu__zaragoza"] = meteo_prevista(real, 99)
    return f


@pytest.fixture(scope="module")
def banco():
    return load_banco("mixto")


def contexto(frames, banco, zones, tau=None, artefactos=None) -> Contexto:
    if tau is not None:
        frames = {k: v[v["available_at"] <= tau] for k, v in frames.items()}
    loader = DataLoader(MemoryBackend(frames), zones, cache=True)
    ini, fin = local_midnight_utc(date(2024, 4, 1)), local_midnight_utc(date(2024, 4, 20))
    fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, series=sintetico.SERIES)
    return Contexto(banco, fuente, loader, zones, artefactos_dir=artefactos)


COMPONENTES = {
    "fv_meteo": lambda c: FVMeteo(c),
    "t_ext": lambda c: TempMeteo(c),
    "fv_corregida": lambda c: FVCorregida(c, Cadencia()),
    "consumo_estacional": lambda c: ConsumoEstacional(c),
    "consumo_lgbm": lambda c: ConsumoLGBM(c, Cadencia()),
    "precio_semanal": lambda c: PrecioSemanal(c),
    "precio_lgbm": lambda c: PrecioLGBM(c, Cadencia(), puntos=PUNTOS),
}


@pytest.mark.parametrize("nombre", list(COMPONENTES))
def test_recortar_el_futuro_no_cambia_la_prevision(nombre, frames, banco, zones):
    dia = date(2024, 4, 10)
    tau = decision(dia)
    m0 = local_midnight_utc(dia)
    idx = pd.date_range(m0, m0 + pd.Timedelta(days=2), freq="15min", inclusive="left")
    completo = COMPONENTES[nombre](contexto(frames, banco, zones)).prever(tau, idx)
    recortado = COMPONENTES[nombre](contexto(frames, banco, zones, tau=tau)).prever(tau, idx)
    np.testing.assert_array_equal(completo, recortado)
    assert np.isfinite(completo).mean() > 0.95


def test_precio_de_D_es_el_publicado(frames, banco, zones):
    dia = date(2024, 4, 10)
    tau = decision(dia)
    m0 = local_midnight_utc(dia)
    idx = pd.date_range(m0, m0 + pd.Timedelta(days=2), freq="15min", inclusive="left")
    ctx = contexto(frames, banco, zones)
    prev = PrecioLGBM(ctx, Cadencia(), puntos=PUNTOS).prever(tau, idx)
    real = ctx.fuente.reales(idx[0], idx[-1] + pd.Timedelta("15min"))["omie"].to_numpy()
    np.testing.assert_allclose(prev[:96], real[:96])  # D: publicado, no previsto
    assert not np.allclose(prev[96:], real[96:])  # D+1: previsto


def test_reentrenamiento_mensual_y_procedencia(frames, banco, zones, tmp_path):
    ctx = contexto(frames, banco, zones, artefactos=tmp_path)
    comp = PrecioLGBM(ctx, Cadencia("mensual"), puntos=PUNTOS)
    for d in (date(2024, 3, 30), date(2024, 3, 31), date(2024, 4, 2), date(2024, 4, 15)):
        tau = decision(d)
        m0 = local_midnight_utc(d)
        comp.prever(tau, pd.date_range(m0, m0 + pd.Timedelta(days=2), freq="15min"))
    arts = comp.artefactos()
    assert [a["tau"][:10] for a in arts] == ["2024-03-29", "2024-04-01"]  # uno por mes
    for a in arts:
        # El precio de D ya está publicado en tau: el rango llega como mucho al final de D.
        assert pd.Timestamp(a["rango_datos"][1]) <= pd.Timestamp(a["tau"]) + pd.Timedelta("36h")
        path = tmp_path / a["artefacto"]
        assert provenance.check_manifest(provenance.manifest_path(path), zones) == []
    tabla = comp.tabla(decision(date(2024, 4, 2)))
    # Las variables de cada fila son las de su propia decisión (horizonte 2).
    assert (tabla["disponible"] <= decision(date(2024, 4, 2))).all()
    assert (corte_horizonte(tabla["ts_utc"], 2) < tabla["ts_utc"]).all()


def test_cadencia_por_dias():
    c = Cadencia("dias", dias=7)
    t = pd.Timestamp("2024-04-01 12:00", tz="UTC")
    assert c.toca(None, t)
    assert not c.toca(t, t + pd.Timedelta(days=6))
    assert c.toca(t, t + pd.Timedelta(days=7))
    with pytest.raises(ValueError):
        Cadencia("semanal")


def test_tabla_que_toca_la_caja_se_rechaza(frames, banco, zones):
    class Tramposo(Reentrenable):
        nombre = "tramposo"
        min_filas = 1

        def tabla(self, corte):
            ts = pd.date_range("2026-02-01", periods=3, freq="h", tz="UTC")
            return pd.DataFrame({"ts_utc": ts, "y": 1.0, "disponible": corte})

        def ajustar(self, tabla):
            return object()

    t = Tramposo(contexto(frames, banco, zones), Cadencia())
    with pytest.raises(VaultLocked):
        t.asegurar(decision(date(2024, 4, 10)))


def test_tabla_con_datos_posteriores_a_tau_se_rechaza(frames, banco, zones):
    class Futuro(Reentrenable):
        nombre = "futuro"
        min_filas = 1

        def tabla(self, corte):
            ts = pd.date_range("2024-03-01", periods=3, freq="h", tz="UTC")
            return pd.DataFrame({"ts_utc": ts, "y": 1.0, "disponible": corte + pd.Timedelta("1h")})

    with pytest.raises(VaultLocked):
        Futuro(contexto(frames, banco, zones), Cadencia()).asegurar(decision(date(2024, 4, 10)))


def test_config_trivial_es_la_persistencia(frames, banco, zones):
    ctx = contexto(frames, banco, zones)
    cfg = {
        "previsores": {v: {"tipo": "persistencia"} for v in ("precio", "fv", "t_ext", "consumo")}
    }
    p = PrevisorExperimento.desde_config("E0", cfg, ctx)
    q = PrevisorPersistencia(ctx.fuente)
    d = date(2024, 4, 10)
    m0, tau = local_midnight_utc(d), decision(d)
    m2 = m0 + pd.Timedelta(days=2)
    pd.testing.assert_frame_equal(p.series(tau, m0, m2), q.series(tau, m0, m2))


def test_config_invalida(frames, banco, zones):
    ctx = contexto(frames, banco, zones)
    with pytest.raises(ValueError):
        PrevisorExperimento.desde_config("X", {"previsores": {"fv": {"tipo": "magia"}}}, ctx)
    with pytest.raises(ValueError):
        PrevisorExperimento.desde_config("X", {"previsores": {"viento": {"tipo": "x"}}}, ctx)


def test_previsor_combinado_usa_respaldo_y_lo_cuenta(frames, banco, zones):
    ctx = contexto(frames, banco, zones)
    cfg = {
        "previsores": {
            "fv": {"tipo": "meteo_pvlib", "serie": "meteo_prev__ecmwf_ifs025__madrid"},
            "consumo": {"tipo": "estacional"},
        }
    }
    p = PrevisorExperimento.desde_config("E", cfg, ctx)
    d = date(2024, 4, 10)
    m0, tau = local_midnight_utc(d), decision(d)
    out = p.series(tau, m0, m0 + pd.Timedelta(days=2))
    assert np.isfinite(out.to_numpy()).all()
    assert set(p.resumen_respaldos()) == {"fv_kw", "base_kw"}


def test_tau_anterior_al_ajuste_se_rechaza(frames, banco, zones):
    comp = PrecioLGBM(contexto(frames, banco, zones), Cadencia("mensual"), puntos=PUNTOS)
    comp.asegurar(decision(date(2024, 4, 15)))
    comp.asegurar(decision(date(2024, 4, 15)))  # mismo instante: vale
    with pytest.raises(ProtocolError, match="anterior"):
        comp.asegurar(decision(date(2024, 4, 10)))  # mismo mes, antes del ajuste
    with pytest.raises(ValueError):
        Cadencia("dias").toca(decision(date(2024, 4, 15)), decision(date(2024, 4, 1)))
