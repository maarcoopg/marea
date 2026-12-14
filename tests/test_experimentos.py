"""Flujo de experimentos: correr, guardar, promover y tabla; control de código confirmado."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from marea.banco import load_banco
from marea.data.loader import DataLoader, MemoryBackend
from marea.errors import ProtocolError
from marea.protocol.experimentos import campeon, correr_experimento, entradas, promover
from marea.protocol.registry import Registry
from marea.protocol.stats import ParametrosPromocion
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
