"""Evaluador caja_v1: cifras del informe, cobertura, precomprobación y ejecución sintética.

Nunca se usa la caja real: la ejecución corre sobre una caja SINTÉTICA (zonas de prueba en
2024 y datos en memoria) y la cobertura sobre un almacén temporal con archivos de prueba.
"""

from __future__ import annotations

import itertools
from datetime import date

import numpy as np
import pandas as pd
import pytest

from marea.data.loader import MemoryBackend, _isolated_vault_access, live_training_granted
from marea.errors import ProtocolError
from marea.protocol import caja, caja_runner, provenance, stats, vault
from marea.protocol.zones import load_zones
from marea.timeutils import local_midnight_utc, to_utc
from tests import sintetico
from tests.conftest import commit_all
from tests.test_forecast import PUNTOS, meteo_prevista
from tests.test_vault_open import _request
from tests.test_vault_open import ctx as ctx

ZONAS_SINTETICAS = """\
version: zonas-prueba
zona_horaria: Europe/Madrid
zonas:
  pre_entrenamiento: {inicio: 2024-01-01, fin: 2024-02-29, acceso: libre}
  desarrollo: {inicio: 2024-03-01, fin: 2024-03-24, acceso: libre}
  caja: {inicio: 2024-03-25, fin: 2024-04-03, acceso: bloqueada}
  puente: {inicio: 2024-04-04, fin: 2024-04-10, acceso: solo_vivo}
  vivo: {inicio: 2024-04-11, fin: null, acceso: vivo}
"""

CFG = {
    "nombre": "E7-sintetico",
    "cliente": "mixto",
    "reentrenamiento": {"cadencia": "dias", "dias": 3},
    "previsores": {
        "precio": {"tipo": "lgbm", "ventana_dias": 60, "puntos": list(PUNTOS)},
        "fv": {"tipo": "meteo_pvlib"},
        "t_ext": {"tipo": "meteo"},
        "consumo": {"tipo": "lgbm", "ventana_dias": 60},
    },
}


# --- informe ------------------------------------------------------------------------------


def _dias(n: int = 60, semilla: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    dias = pd.date_range("2026-01-20", periods=n, freq="D").date
    c = 100 + rng.normal(0, 5, n)
    return pd.DataFrame(
        {
            "dia": dias,
            "A": c + 20,
            "B": c + 10,
            "C": c,
            "C2": c + 1,
            "E": c - 15,
            "D": c - 6 + rng.normal(0, 4, n),
        }
    )


def test_informe_cifras_preregistradas():
    dias = _dias()
    out = caja.informe(dias)
    assert out["comparador"] == "C"
    assert out["dias"] == 60
    d = (dias["C"] - dias["D"]).to_numpy()
    assert out["ahorro_D_vs_Cstar_eur_dia"] == pytest.approx(d.mean(), abs=1e-4)
    e = (dias["C"] - dias["E"]).mean()
    assert out["fraccion_D_sobre_E"] == pytest.approx(d.mean() / e, abs=1e-4)
    assert out["dias_D_peor_que_Cstar"] == int((d < 0).sum())
    p = stats.ParametrosPromocion()
    for b in (7, 14):
        lo, hi = out["ic95_ahorro_D_vs_Cstar_eur_dia"][str(b)]
        # La misma función (y semilla) que la regla de promoción.
        assert lo == pytest.approx(stats.limite_inferior(d, b, p), abs=1e-4)
        assert lo < d.mean() < hi
    assert [m["mes"] for m in out["mensual"]] == ["2026-01", "2026-02", "2026-03"]
    assert sum(m["dias"] for m in out["mensual"]) == 60
    assert all("C*" in m["coste_eur_dia"] for m in out["mensual"])
    # Serializable para el registro encadenado.
    from marea.protocol.registry import canonical

    canonical(out)


def test_informe_rechaza_huecos():
    dias = _dias()
    dias.loc[3, "D"] = np.nan
    with pytest.raises(ProtocolError):
        caja.informe(dias)


def test_comparar_ensayo():
    nuevo = _dias()
    viejo = nuevo.set_index("dia").copy()
    viejo.loc[viejo.index[40], "D"] += 0.5
    out = caja.comparar_ensayo(nuevo, viejo, date(2026, 2, 1))
    assert out["dias_comparados"] == 48
    assert out["dias_fuera_de_tolerancia"]["D"] == 1
    assert not out["coincide"]
    assert caja.comparar_ensayo(nuevo, nuevo.set_index("dia"), date(2026, 2, 1))["coincide"]


# --- cobertura y precomprobación ------------------------------------------------------------


def test_series_requeridas_e7():
    s = caja.series_requeridas(CFG)
    assert s["omie_precio"] == 15 and s["meteo_real__zaragoza"] == 60
    assert {f"meteo_prev__ecmwf_ifs025__{p}" for p in PUNTOS} <= set(s)
    assert "meteo_prev__icon_eu__zaragoza" in s


def _almacen(root, serie: str, paso: str, hasta: str, quitar: str | None = None) -> None:
    """Archivos de PRUEBA (solo ts_utc) en el almacén temporal, particionados por mes local."""
    zones = load_zones()
    v = zones.vault
    ts = pd.date_range(v.start_utc, to_utc(f"{hasta} 00:00+01:00"), freq=paso, inclusive="left")
    if quitar:
        dia = ts.tz_convert("Europe/Madrid").date
        ts = ts[dia != date.fromisoformat(quitar)]
    df = pd.DataFrame({"ts_utc": ts, "available_at": ts})
    mes = ts.tz_convert("Europe/Madrid").strftime("%Y-%m")
    carpeta = root / "vault" / serie
    carpeta.mkdir(parents=True)
    for m, sub in df.groupby(mes):
        sub.to_parquet(carpeta / f"{m}.parquet", index=False)


def test_cobertura_caja_detecta_dias_incompletos(tmp_path):
    _almacen(tmp_path, "omie_precio", "15min", "2026-12-14", quitar="2026-03-29")
    _almacen(tmp_path, "meteo_real__zaragoza", "1h", "2026-12-09")
    out = caja.cobertura_caja(load_zones(), dict(caja.SERIES_VERDAD), tmp_path)
    assert out["omie_precio"]["dias"] == 347
    assert out["omie_precio"]["dias_incompletos"] == 1  # día de cambio de hora incluido
    assert out["omie_precio"]["primer_incompleto"] == "2026-03-29"
    assert out["meteo_real__zaragoza"]["dias_incompletos"] == 5
    assert out["meteo_real__zaragoza"]["ultimo_completo"] == "2026-12-08"


def test_precomprobacion_falla_sin_consumir_apertura(ctx, monkeypatch):
    llamadas = []

    def falla(vctx, etiqueta):
        llamadas.append(etiqueta)
        raise ProtocolError("La caja no puede evaluarse entera: prueba")

    monkeypatch.setattr(caja, "precomprobar_apertura", falla)
    with pytest.raises(ProtocolError, match="evaluarse entera"):
        _request(ctx, evaluador="caja_v1")
    assert llamadas == ["cand-v1"]
    assert ctx.registry.vault_openings() == 0
    assert list(ctx.registry.vault_log.entries()) == []


def test_precomprobacion_en_paso_2_deja_la_solicitud_pendiente(ctx, monkeypatch):
    estado = {"ok": True}

    def pre(vctx, etiqueta):
        if not estado["ok"]:
            raise ProtocolError("La caja no puede evaluarse entera: prueba")
        return {"evaluador": "caja_v1"}

    monkeypatch.setattr(caja, "precomprobar_apertura", pre)
    monkeypatch.setitem(vault.EVALUADORES, "caja_v1", lambda c: {"ok": 1})
    entry = _request(ctx, evaluador="caja_v1")
    assert entry["datos"]["precomprobacion"] == {"evaluador": "caja_v1"}
    commit_all(ctx.repo, "solicitud")
    estado["ok"] = False
    with pytest.raises(ProtocolError, match="evaluarse entera"):
        vault.execute_opening(ctx, frase="frase-temporal-de-pruebas", sin_ancla=True)
    assert vault.pending_request(ctx.registry) is not None  # sin apertura_iniciada
    estado["ok"] = True
    out = vault.execute_opening(ctx, frase="frase-temporal-de-pruebas", sin_ancla=True)
    assert out["tipo"] == "apertura_resultado"


def test_evaluador_exige_apertura():
    with pytest.raises(ProtocolError, match="apertura registrada"):
        caja.evaluador_caja_v1(None)


# --- guarda de entrenamiento en memoria -------------------------------------------------------


def test_rango_en_memoria_dentro_de_la_apertura():
    zones = load_zones()
    v = zones.vault
    dentro = (v.start_utc - pd.Timedelta(days=30), v.start_utc + pd.Timedelta(days=30))
    fuera = (v.end_utc - pd.Timedelta(days=3), v.end_utc + pd.Timedelta(days=1))
    assert provenance.range_problems(*dentro, zones, entrenamiento_vivo=True)
    with _isolated_vault_access("prueba"):
        assert provenance.range_problems(*dentro, zones, entrenamiento_vivo=True) == []
        assert provenance.range_problems(*dentro, zones)  # manifiesto escrito: nunca
        assert provenance.range_problems(*fuera, zones, entrenamiento_vivo=True)


def _guarda_antigua(inicio, fin, zones, *, entrenamiento_vivo=False):
    """La guarda tal como está en las etiquetas congeladas (sin el permiso de la apertura)."""
    start, end = to_utc(inicio), to_utc(fin)
    if end <= start:
        return ["rango vacío"]
    if zones.overlaps_vault(start, end) and not (entrenamiento_vivo and live_training_granted()):
        return ["toca la caja fuerte"]
    return []


# --- ejecución sobre una caja sintética -----------------------------------------------------------


@pytest.fixture(scope="module")
def sintetica(tmp_path_factory):
    path = tmp_path_factory.mktemp("zonas") / "zones.yaml"
    path.write_text(ZONAS_SINTETICAS, encoding="utf-8")
    f = sintetico.frames("2024-01-01", "2024-04-20")
    real = f[sintetico.SERIES["meteo"]]
    for i, p in enumerate(PUNTOS):
        f[f"meteo_prev__ecmwf_ifs025__{p}"] = meteo_prevista(real, 20 + i)
    f["meteo_prev__icon_eu__zaragoza"] = meteo_prevista(real, 29)
    perfil = pd.DataFrame(
        list(itertools.product(("laborable", "sabado", "festivo"), range(1, 13), range(96))),
        columns=["tipo_dia", "mes", "cuarto"],
    )
    perfil["pu"] = np.where(perfil["tipo_dia"] == "laborable", 1.3, 0.6)
    return load_zones(path), f, perfil


def _tramo(sintetica, desde, hasta, rol):
    zones, f, perfil = sintetica
    return caja_runner.ejecutar_tramo(
        CFG,
        zones=zones,
        desde=desde,
        hasta=hasta,
        rol=rol,
        backend=MemoryBackend(f),
        perfil=perfil,
    )


def test_caja_sintetica_sin_permiso_no_corre(sintetica):
    with pytest.raises(PermissionError):
        _tramo(sintetica, date(2024, 3, 25), date(2024, 4, 3), "dev")


def test_tramo_no_puede_cruzar_zonas(sintetica):
    with pytest.raises(ValueError):
        _tramo(sintetica, date(2024, 3, 20), date(2024, 3, 27), "dev")


def test_caja_sintetica_completa(sintetica, monkeypatch):
    """Toda la caja sintética con la semilla caja, la guarda antigua parcheada y DST incluido."""
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-pruebas")
    monkeypatch.setattr(provenance, "range_problems", _guarda_antigua)
    with _isolated_vault_access("prueba"):
        out = _tramo(sintetica, date(2024, 3, 25), date(2024, 4, 3), "caja")
    dias, r = out["dias"], out["resumen"]
    assert len(dias) == 10 and list(dias.columns) == ["dia", *caja_runner.LINEAS]
    assert not dias.isna().any().any()
    assert r["zona"] == "caja" and r["rol_cliente"] == "caja"
    assert r["parches"]  # la guarda antigua se parcheó
    assert r["ajustes_modelo"] > 0  # hubo reentrenamientos con días de la caja
    assert set(r["coste_total_con_liquidacion_eur"]) == set(caja_runner.LINEAS)
    caja.informe(dias)  # las cifras se calculan sin error


def test_consumo_generado_igual_que_el_guardado(sintetica):
    """El consumo del rol se sirve con el nombre de la serie: en dev coincide con el generado."""
    _, _, perfil = sintetica
    r0, r1 = local_midnight_utc(date(2023, 12, 1)), local_midnight_utc(date(2024, 3, 25))
    por_anios = caja_runner.consumo_rol(r0, r1, "dev", perfil)
    from marea import consumo

    entero = consumo.generar_consumo(r0, r1, semilla="dev", perfil=perfil)
    pd.testing.assert_frame_equal(por_anios.reset_index(drop=True), entero)
    with pytest.raises(ProtocolError):  # la semilla caja solo dentro de la apertura
        caja_runner.consumo_rol(r0, r1, "caja", perfil)
