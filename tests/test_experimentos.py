"""Flujo de experimentos: correr, guardar, promover y tabla; control de código confirmado."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from marea.backtest.datos import FuenteDatos
from marea.banco import load_banco
from marea.data.loader import DataLoader, MemoryBackend
from marea.errors import ProtocolError
from marea.protocol import huella
from marea.protocol.experimentos import (
    analisis_oraculo,
    campeon,
    correr_experimento,
    entradas,
    lineas_fijas,
    promover,
    registrar_cambio_regla,
    verificar_experimento,
    version_regla,
)
from marea.protocol.registry import Registry
from marea.protocol.stats import REGLAS, ParametrosPromocion
from marea.timeutils import local_midnight_utc
from tests import sintetico
from tests.conftest import commit_all
from tests.test_forecast import PUNTOS, meteo_prevista

DESDE, HASTA = date(2024, 4, 1), date(2024, 4, 6)


def _cfg(tmp: Path, nombre: str, prev: dict) -> Path:
    path = tmp / f"{nombre}.yaml"
    path.write_text(json.dumps({"nombre": nombre, "previsores": prev}), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def loader():
    f = sintetico.frames("2024-01-01", "2024-04-15")
    for i, p in enumerate(PUNTOS):
        f[f"meteo_prev__ecmwf_ifs025__{p}"] = meteo_prevista(f[sintetico.SERIES["meteo"]], i)
    f["meteo_prev__icon_eu__zaragoza"] = meteo_prevista(f[sintetico.SERIES["meteo"]], 9)
    return DataLoader(MemoryBackend(f), cache=True)


def test_flujo_completo(tmp_path, loader, zones):
    reg = Registry(tmp_path / "registry", repo=tmp_path)
    banco = load_banco("mixto")
    kw = {
        "registry": reg,
        "zones": zones,
        "loader": loader,
        "banco": banco,
        "desde": DESDE,
        "hasta": HASTA,
        "informes": tmp_path / "reports",
        "comprobar_git": False,
        "series": sintetico.SERIES,
    }
    e0 = reg.new_experiment("E0: trivial")["datos"]["id"]
    e1 = reg.new_experiment("E1: FV meteo")["datos"]["id"]
    out0 = correr_experimento(e0, _cfg(tmp_path, "E0", {"fv": {"tipo": "persistencia"}}), **kw)
    cfg1 = {"fv": {"tipo": "meteo_pvlib"}, "t_ext": {"tipo": "meteo"}}
    out1 = correr_experimento(e1, _cfg(tmp_path, "E1", cfg1), **kw)
    for out in (out0, out1):
        r = out["resumen"]
        assert r["nivel2"]["total"]["dias"] == 6
        assert set(r["nivel2"]) == {"dev_a", "dev_b", "total"}
        assert r["nivel1"]["fv_d_nmae"] > 0
    # Las líneas fijas se reutilizan (caché por hash de banco).
    assert len(list((tmp_path / "reports" / "lineas_fijas").iterdir())) == 1
    assert out1["resumen"]["nivel1"]["fv_d_nmae"] < out0["resumen"]["nivel1"]["fv_d_nmae"]
    with pytest.raises(ProtocolError):  # cada experimento se corre una vez
        correr_experimento(e0, _cfg(tmp_path, "E0", {"fv": {"tipo": "persistencia"}}), **kw)

    assert promover(e0, registry=reg, raiz=tmp_path, zones=zones)["aceptada"]
    assert campeon(reg) == e0
    d = promover(
        e1,
        registry=reg,
        raiz=tmp_path,
        zones=zones,
        parametros=ParametrosPromocion(remuestreos=200),
    )
    assert "spa_descriptivo" in d and d["spa_descriptivo"]["familia"] == [e1]
    assert campeon(reg) == (e1 if d["aceptada"] else e0)
    assert len(entradas(reg, "promocion")) == 2
    tabla = (tmp_path / "registry" / "LEADERBOARD.md").read_text(encoding="utf-8")
    assert "Campeón vigente" in tabla and e1 in tabla and "N = 2" in tabla
    assert reg.verify_all() == {"experiments": [], "vault_log": [], "seals": []}


def test_no_corre_si_el_codigo_cambio(repo: Path, loader, zones):
    reg = Registry(repo / "registry", repo=repo)
    cfg = _cfg(repo, "E0", {"fv": {"tipo": "persistencia"}})
    commit_all(repo, "config")
    e = reg.new_experiment("E0: trivial")["datos"]["id"]
    commit_all(repo, "registro")
    (repo / "codigo.py").write_text("X = 2\n", encoding="utf-8")
    commit_all(repo, "cambio de código tras registrar")
    with pytest.raises(ProtocolError, match="cambió"):
        correr_experimento(
            e, cfg, registry=reg, zones=zones, loader=loader, informes=None, series=sintetico.SERIES
        )


def test_config_debe_coincidir_byte_a_byte_con_el_commit_registrado(repo: Path, loader, zones):
    reg = Registry(repo / "registry", repo=repo)
    (repo / "registry").mkdir()
    cfg = _cfg(repo / "registry", "E0", {"fv": {"tipo": "persistencia"}})
    commit_all(repo, "config dentro de registry/")
    e = reg.new_experiment("E0: trivial")["datos"]["id"]
    commit_all(repo, "registro")
    cfg.write_bytes(cfg.read_bytes() + b"\n")  # cambio que antes quedaba excluido
    commit_all(repo, "retoque de la configuración")
    with pytest.raises(ProtocolError, match="byte a byte"):
        correr_experimento(
            e, cfg, registry=reg, zones=zones, loader=loader, informes=None, series=sintetico.SERIES
        )


def test_cache_de_lineas_fijas_con_huella_y_verificada(tmp_path, loader, zones, monkeypatch):
    banco = load_banco("mixto")
    ini, fin = local_midnight_utc(DESDE), local_midnight_utc(HASTA + timedelta(days=1))
    fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, series=sintetico.SERIES)
    kw = {"carpeta": tmp_path, "zonas_sha": "z"}
    dias, info = lineas_fijas(banco, fuente, DESDE, HASTA, **kw)
    assert set(info["huella"]) >= {"codigo_sha256", "datos_sha256", "entorno_sha256"}
    (clave,) = [p.name for p in tmp_path.iterdir()]
    dias2, _ = lineas_fijas(banco, fuente, DESDE, HASTA, **kw)  # de la caché
    assert dias2.equals(dias)
    # Otro código -> otra clave (no reutiliza la caché vieja).
    monkeypatch.setattr(huella, "hash_codigo", lambda rutas: "otro")
    lineas_fijas(banco, fuente, DESDE, HASTA, **kw)
    assert len(list(tmp_path.iterdir())) == 2
    monkeypatch.undo()
    # Parquet alterado -> error.
    dias.assign(A=dias["A"] + 1).to_parquet(tmp_path / clave / "dias.parquet", index=False)
    with pytest.raises(ProtocolError, match="alterado"):
        lineas_fijas(banco, fuente, DESDE, HASTA, **kw)


def test_verificacion_y_analisis_no_cuentan_en_n(tmp_path, loader, zones):
    reg = Registry(tmp_path / "registry", repo=tmp_path)
    kw = {
        "registry": reg,
        "zones": zones,
        "loader": loader,
        "banco": load_banco("mixto"),
        "desde": DESDE,
        "hasta": HASTA,
        "informes": tmp_path / "reports",
        "comprobar_git": False,
        "series": sintetico.SERIES,
    }
    cfg = _cfg(tmp_path, "E1", {"fv": {"tipo": "meteo_pvlib"}, "t_ext": {"tipo": "meteo"}})
    e = reg.new_experiment("E1: FV meteo")["datos"]["id"]
    r = correr_experimento(e, cfg, **kw)["resumen"]
    assert (
        r["datos"]["manifiesto_sha256"]
        and "meteo_prev__ecmwf_ifs025__zaragoza" in (r["datos"]["series"])
    )
    assert "MAREA_DATOS" in r["datos"] and r["entorno"]["python"]
    man = json.loads((tmp_path / r["informe"] / "datos_manifiesto.json").read_text("utf-8"))
    assert man["sha256"] == r["datos"]["manifiesto_sha256"]

    v = verificar_experimento(e, cfg, raiz=tmp_path, **kw)["verificacion"]
    assert v["coincide"] and v["max_dif_eur_dia"]["D"] <= 1e-6
    assert v["datos_manifiesto_sha256"] == r["datos"]["manifiesto_sha256"]

    a = analisis_oraculo("oraculos", cfg, "fv", **kw)
    assert a["analisis"]["nivel1"]["fv_d_nmae"] == 0.0
    with pytest.raises(ProtocolError):
        analisis_oraculo("oraculos", cfg, "nube", **kw)
    assert reg.n_global() == 1
    tabla = (tmp_path / "registry" / "LEADERBOARD.md").read_text(encoding="utf-8")
    assert "## Verificaciones" in tabla and "## Análisis de diagnóstico" in tabla


def test_cambio_de_regla_solo_para_lo_registrado_despues(tmp_path, loader, zones):
    reg = Registry(tmp_path / "registry", repo=tmp_path)
    viejo = reg.new_experiment("E0: antes del cambio")["datos"]["id"]
    # Un cambio de protocolo de otro tipo (p. ej. permisos del vivo) no toca la regla.
    reg.experiments.append("cambio_protocolo", {"id": "CP-vivo", "permiso": "vivo"})
    assert version_regla(reg, viejo) == "v1"
    with pytest.raises(ProtocolError):
        registrar_cambio_regla(reg, "v1", motivo="x", aprobado_por="y")  # ya vigente
    with pytest.raises(ProtocolError):
        registrar_cambio_regla(reg, "v9", motivo="x", aprobado_por="y")
    with pytest.raises(ProtocolError):
        registrar_cambio_regla(reg, "v2", motivo=" ", aprobado_por="y")
    registrar_cambio_regla(reg, "v2", motivo="oráculos parciales", aprobado_por="Marco")
    nuevo = reg.new_experiment("E1: después del cambio")["datos"]["id"]
    assert version_regla(reg, viejo) == "v1"
    assert version_regla(reg, nuevo) == "v2"
    assert REGLAS["v2"].efecto_absoluto_eur_dia == 0.0
    assert REGLAS["v1"].efecto_absoluto_eur_dia == 0.5
    tabla = (tmp_path / "registry" / "LEADERBOARD.md").read_text(encoding="utf-8")
    assert "Cambios de la regla de promoción" not in tabla  # aún sin resultados
    assert reg.n_global() == 2 and reg.verify_all()["experiments"] == []
