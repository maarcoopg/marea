import json

import pandas as pd
import pytest
from typer.testing import CliRunner

from marea.errors import VaultLocked
from marea.protocol import provenance
from marea.protocol.cli import app


@pytest.fixture
def artefacto(repo):
    path = repo / "modelos" / "modelo.bin"
    path.parent.mkdir()
    path.write_bytes(b"pesos")
    entrada = repo / "entrada.csv"
    entrada.write_text("a,b\n1,2\n", encoding="utf-8")
    return path, provenance.hash_inputs([entrada])


def test_manifiesto_valido(repo, artefacto, zones):
    path, h = artefacto
    m = provenance.write_manifest(
        path, inicio="2021-01-01", fin="2026-01-01", hash_entradas=h, repo=repo, zones=zones
    )
    data = json.loads(m.read_text(encoding="utf-8"))
    assert data["rango_datos"] == {
        "inicio_utc": "2020-12-31T23:00:00Z",
        "fin_utc": "2025-12-31T23:00:00Z",
    }
    assert data["commit"] and data["hash_entradas"] == h
    assert provenance.check_tree(repo, zones) == {}


def test_se_niega_a_escribir_si_toca_la_caja(repo, artefacto, zones):
    path, h = artefacto
    with pytest.raises(VaultLocked):
        provenance.write_manifest(
            path, inicio="2024-01-01", fin="2026-01-02", hash_entradas=h, repo=repo, zones=zones
        )


def test_check_detecta_manifiesto_manipulado(repo, artefacto, zones):
    path, h = artefacto
    m = provenance.write_manifest(
        path, inicio="2024-01-01", fin="2025-06-01", hash_entradas=h, repo=repo, zones=zones
    )
    data = json.loads(m.read_text(encoding="utf-8"))
    data["rango_datos"]["fin_utc"] = "2026-03-01T00:00:00Z"
    m.write_text(json.dumps(data), encoding="utf-8")
    path.write_bytes(b"otros pesos")
    problems = provenance.check_tree(repo, zones)[m]
    assert any("caja" in p for p in problems)
    assert any("hash" in p for p in problems)
    runner = CliRunner()
    res = runner.invoke(app, ["--raiz", str(repo), "provenance", "check"])
    assert res.exit_code == 1


def test_hash_frame_estable_y_sensible():
    df = pd.DataFrame({"a": [1, 2]}, index=pd.date_range("2024-01-01", periods=2, tz="UTC"))
    assert provenance.hash_frame(df) == provenance.hash_frame(df.copy())
    assert provenance.hash_frame(df) != provenance.hash_frame(df.assign(a=[1, 3]))


def test_origen_datos_sin_rutas_absolutas(tmp_path, monkeypatch):
    from marea.config import PROJECT_ROOT
    from marea.protocol import huella

    assert huella.ruta_publica(PROJECT_ROOT / "data") == "data"
    fuera = huella.ruta_publica(tmp_path / "otro" / "data")
    assert fuera.startswith("externo:") and str(tmp_path.name) not in fuera
    monkeypatch.setenv("MAREA_DATOS", str(tmp_path))
    origen = huella.origen_datos()
    for v in origen.values():
        assert ":/" not in v and ":\\" not in v and not v.startswith("/")
