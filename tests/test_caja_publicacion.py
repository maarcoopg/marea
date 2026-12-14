"""caja_v1: nada en disco antes del log, recuperación, huellas de la solicitud, JSON finito y
resultado por tubería. Sin la caja real: evaluadores falsos y almacenes temporales.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import yaml

from marea.errors import ProtocolError
from marea.protocol import caja, caja_runner, gitutil, vault
from marea.protocol.registry import canonical
from marea.timeutils import to_utc
from tests.conftest import commit_all, git
from tests.test_caja import CFG, _almacen, _dias
from tests.test_vault_open import FRASE, _request
from tests.test_vault_open import ctx as ctx

SRC = Path(caja_runner.__file__).parents[2]
RAIZ = SRC.parent


def _parquet(semilla: int = 3) -> bytes:
    buf = io.BytesIO()
    _dias(5, semilla).to_parquet(buf, index=False)
    return buf.getvalue()


@pytest.fixture
def abierta(ctx, monkeypatch, tmp_path):
    """Solicitud ``caja_v1`` commiteada con precomprobación, huellas y evaluador falsos."""
    estado = {"huellas": {"entradas": {"sha256": "a"}, "semilla": {"sal": "s"}}, "semilla": 3}
    informes = tmp_path / "reports"
    vistos = []

    def evaluador(c):
        parquet = _parquet(estado["semilla"])
        inf = {
            "candidato": {"etiqueta": c.candidato},
            "dias_sha256": hashlib.sha256(parquet).hexdigest(),
        }

        def pub(informe_log):
            vistos.append([e["tipo"] for e in ctx.registry.vault_log.entries()])
            return caja.publicar(informes, informe_log, parquet)

        return caja.Evaluacion(inf, pub)

    monkeypatch.setattr(caja, "precomprobar_apertura", lambda v, e: {})
    monkeypatch.setattr(caja, "huellas_apertura", lambda v, e, sal: estado["huellas"])
    monkeypatch.setitem(vault.EVALUADORES, "caja_v1", evaluador)
    entry = _request(ctx, evaluador="caja_v1")
    assert entry["datos"]["huellas"] == estado["huellas"]
    commit_all(ctx.repo, "solicitud")
    return SimpleNamespace(ctx=ctx, estado=estado, informes=informes, vistos=vistos)


def _tipos(ctx) -> list[str]:
    return [e["tipo"] for e in ctx.registry.vault_log.entries()]


def test_el_log_va_antes_que_el_disco(abierta):
    salida = abierta.informes / "caja" / "cand-v1"
    salida.mkdir(parents=True)
    (salida / "informe.json").write_text("viejo", encoding="utf-8")  # no bloquea nada
    out = vault.execute_opening(abierta.ctx, frase=FRASE, sin_ancla=True)
    assert abierta.vistos == [["apertura_solicitada", "apertura_iniciada", "apertura_resultado"]]
    informe = json.loads((salida / "informe.json").read_text(encoding="utf-8"))
    assert informe == out["datos"]["informe"]
    sha = hashlib.sha256((salida / "dias.parquet").read_bytes()).hexdigest()
    assert sha == out["datos"]["informe"]["dias_sha256"]
    assert not list(salida.glob(".*.tmp"))


def test_fallo_al_escribir_consume_y_se_recupera(abierta, monkeypatch):
    escribir = caja._escribir

    def falla(path, datos):
        raise OSError("disco lleno")

    monkeypatch.setattr(caja, "_escribir", falla)
    with pytest.raises(ProtocolError, match="CONSUMIDA") as e:
        vault.execute_opening(abierta.ctx, frase=FRASE, sin_ancla=True)
    assert "disco lleno" not in str(e.value)
    reg = abierta.ctx.registry
    assert reg.vault_openings() == 1
    assert _tipos(abierta.ctx)[-2:] == ["apertura_resultado", "publicacion_fallida"]
    salida = abierta.informes / "caja" / "cand-v1"
    assert not (salida / "dias.parquet").exists()

    monkeypatch.setattr(caja, "_escribir", escribir)
    with pytest.raises(ProtocolError, match="frase"):
        vault.recover_opening(abierta.ctx, informes=abierta.informes)
    r = vault.recover_opening(abierta.ctx, frase=FRASE, informes=abierta.informes)
    assert r["datos"]["modo"] == "reejecucion" and r["datos"]["coincide"]
    assert (salida / "dias.parquet").is_file() and (salida / "informe.json").is_file()

    (salida / "informe.json").unlink()  # restauración: no relee la caja ni pide frase
    r = vault.recover_opening(abierta.ctx, informes=abierta.informes)
    assert r["datos"]["modo"] == "restauracion"
    assert (salida / "informe.json").is_file()
    assert reg.vault_openings() == 1
    assert reg.verify_all() == {"experiments": [], "vault_log": [], "seals": []}


def test_recuperacion_que_no_reproduce_no_publica(abierta, monkeypatch):
    escribir, falla = caja._escribir, {"si": True}

    def quizas(path, datos):
        if falla["si"]:
            raise OSError
        escribir(path, datos)

    monkeypatch.setattr(caja, "_escribir", quizas)
    with pytest.raises(ProtocolError, match="CONSUMIDA"):
        vault.execute_opening(abierta.ctx, frase=FRASE, sin_ancla=True)
    falla["si"] = False
    abierta.estado["semilla"] = 4  # la re-ejecución daría otros costes
    with pytest.raises(ProtocolError, match="NO reproduce"):
        vault.recover_opening(abierta.ctx, frase=FRASE, informes=abierta.informes)
    assert not (abierta.informes / "caja" / "cand-v1" / "dias.parquet").exists()
    assert abierta.ctx.registry.vault_log.entries()[-1]["datos"]["coincide"] is False


def test_huellas_distintas_no_ejecutan_ni_consumen(abierta):
    fijadas = abierta.estado["huellas"]
    abierta.estado["huellas"] = {**fijadas, "entradas": {"sha256": "b"}}
    with pytest.raises(ProtocolError, match=r"han cambiado.*entradas"):
        vault.execute_opening(abierta.ctx, frase=FRASE, sin_ancla=True)
    assert "apertura_iniciada" not in _tipos(abierta.ctx)
    assert vault.pending_request(abierta.ctx.registry) is not None
    abierta.estado["huellas"] = fijadas
    out = vault.execute_opening(abierta.ctx, frase=FRASE, sin_ancla=True)
    assert out["tipo"] == "apertura_resultado"


def test_informe_no_finito_no_consume(ctx, monkeypatch):
    monkeypatch.setitem(vault.EVALUADORES, "prueba", lambda c: {"x": math.inf})
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    with pytest.raises(ProtocolError, match="ValueError") as e:
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    assert "inf" not in str(e.value).lower().replace("informe", "")
    assert ctx.registry.vault_openings() == 0
    assert vault.pending_request(ctx.registry) is not None


def test_json_canonico_sin_nan_ni_inf(ctx):
    obj = {"b": 1.5, "a": [1, "x"]}
    assert canonical(obj, finito=True) == canonical(obj) == '{"a":[1,"x"],"b":1.5}'
    for malo in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError):
            canonical({"x": malo}, finito=True)
        with pytest.raises(ValueError):  # el vault_log no admite no finitos
            ctx.registry.vault_log.append("nota", {"x": malo})
    assert ctx.registry.vault_log.entries() == []


def test_informe_rechaza_infinitos():
    dias = _dias()
    dias.loc[3, "C2"] = np.inf
    with pytest.raises(ProtocolError, match="no finitos"):
        caja.informe(dias)


def test_respaldo_solo_nan_de_valores_es_aviso():
    todos = [
        caja.FALLO_NAN,
        caja.FALLO_TIEMPOS_NULOS,
        "valores ±inf en columnas requeridas",
        "instantes fuera de la rejilla",
        "no disponible a tiempo en el horizonte 1",
    ]
    assert caja.bloqueantes(todos, respaldo=True) == todos[1:]
    assert caja.bloqueantes(todos, respaldo=False) == todos


def test_ensayo_dice_que_dia_se_sale():
    nuevo = _dias()
    viejo = nuevo.set_index("dia").copy()
    viejo.loc[viejo.index[40], "D"] += 0.5
    out = caja.comparar_ensayo(nuevo, viejo, date(2026, 2, 1))
    assert out["detalle_fuera_de_tolerancia"] == [
        {"dia": str(viejo.index[40]), "linea": "D", "dif_eur": -0.5}
    ]


# --- huellas reales sobre un almacén de prueba ------------------------------------------------


@pytest.fixture
def almacen(tmp_path, monkeypatch):
    root = tmp_path / "datos"
    _almacen(root, "omie_precio", "15min", "2026-12-14")
    (root / "perfiles").mkdir()
    (root / "perfiles" / "perfil_consumo.parquet").write_bytes(b"perfil")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.lock").write_text("pandas==2\n", encoding="utf-8")
    cand = SimpleNamespace(
        arbol="arbol",
        commit="c",
        config="E7.yaml",
        config_sha256="cfg",
        versiones_entrada_sha256="ent",
    )
    monkeypatch.setattr(caja, "candidato", lambda r, e: cand)
    monkeypatch.setattr(gitutil, "file_bytes_at", lambda *a: yaml.safe_dump(CFG).encode())
    monkeypatch.setenv(caja.SECRETO, "secreto-de-prueba")
    return SimpleNamespace(root=root, repo=repo)


def _huellas(a, sal="sal"):
    return caja.huellas(a.repo, "cand", root=a.root, sal=sal)


def test_huellas_fijas_y_sensibles(almacen, monkeypatch):
    h = _huellas(almacen)
    assert h == _huellas(almacen)
    assert h["config"] == {
        "ruta": "E7.yaml",
        "sha256": "cfg",
        "versiones_entrada_sha256": "ent",
    }
    assert h["entradas"]["archivos"] == 12
    assert "secreto-de-prueba" not in json.dumps(h)
    assert _huellas(almacen, sal="otra")["semilla"] != h["semilla"]

    # El vivo añade filas del puente al mes de diciembre: no cambia la huella.
    dic = almacen.root / "vault" / "omie_precio" / "2026-12.parquet"
    df = pd.read_parquet(dic)
    extra = pd.date_range(to_utc("2026-12-14 00:00+01:00"), periods=96, freq="15min")
    pd.concat([df, pd.DataFrame({"ts_utc": extra, "available_at": extra})]).to_parquet(
        dic, index=False
    )
    assert _huellas(almacen) == h

    # Cualquier cambio de la caja o del histórico sí.
    ene = almacen.root / "vault" / "omie_precio" / "2026-01.parquet"
    pd.read_parquet(ene).iloc[1:].to_parquet(ene, index=False)
    assert _huellas(almacen)["entradas"] != h["entradas"]

    monkeypatch.setenv(caja.SECRETO, "otro-secreto")
    assert _huellas(almacen)["semilla"] != h["semilla"]
    (almacen.repo / "requirements.lock").write_text("pandas==3\n", encoding="utf-8")
    assert _huellas(almacen)["requirements_lock_sha256"] != h["requirements_lock_sha256"]
    monkeypatch.delenv(caja.SECRETO)
    with pytest.raises(ProtocolError, match=caja.SECRETO):
        _huellas(almacen)


# --- resultado por tubería ---------------------------------------------------------------------


def test_empaquetar_ida_y_vuelta():
    dias = _dias(4)
    linea = caja_runner.empaquetar(dias, {"segundos": 1.0})
    parquet, resumen = caja_runner.desempaquetar(f"ruido\n{linea}\nmás ruido\n")
    assert resumen == {"segundos": 1.0}
    pd.testing.assert_frame_equal(pd.read_parquet(io.BytesIO(parquet)), dias)
    with pytest.raises(RuntimeError):
        caja_runner.desempaquetar("sin resultado\n")
    with pytest.raises(ValueError):
        caja_runner.empaquetar(dias, {"x": math.nan})


def _correr_runner(*args, cwd):
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    fuente = Path(caja_runner.__file__).read_text(encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-c", fuente, "--src", str(SRC), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )


def test_runner_en_apertura_solo_dice_tipo_y_ubicacion(tmp_path):
    cfg = tmp_path / "valor-secreto-123.yaml"
    proc = _correr_runner("--config", str(cfg), "--apertura", "abc", cwd=tmp_path)
    assert proc.returncode == 3
    assert proc.stdout == ""
    assert "FileNotFoundError en " in proc.stderr
    assert "valor-secreto-123" not in proc.stderr
    assert list(tmp_path.iterdir()) == []  # nada en disco


def test_runner_devuelve_por_la_salida_estandar(tmp_path):
    proc = _correr_runner(
        "--config", str(RAIZ / "experimentos" / "E7.yaml"), "--comprobar", cwd=tmp_path
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["config"] and out["parches"] == []
    assert list(tmp_path.iterdir()) == []


def test_huellas_cambian_si_cambia_la_config(almacen, monkeypatch):
    h = _huellas(almacen)
    otro = SimpleNamespace(
        arbol="arbol",
        commit="c",
        config="E7.yaml",
        config_sha256="otra",
        versiones_entrada_sha256="ent",
    )
    monkeypatch.setattr(caja, "candidato", lambda r, e: otro)
    assert _huellas(almacen)["config"] != h["config"]


def test_config_del_arbol_de_la_etiqueta_y_versiones_de_head(ctx):
    repo = ctx.repo
    (repo / "experimentos").mkdir(exist_ok=True)
    cfg = repo / "experimentos" / "X.yaml"
    cfg.write_text("nombre: X\n", encoding="utf-8")
    commit_all(repo, "config")
    git(repo, "tag", "cand-x")
    versiones = repo / "vivo" / "versiones.yaml"
    versiones.parent.mkdir(exist_ok=True)
    versiones.write_text(
        "versiones:\n  - {nombre: X, etiqueta: cand-x, config: experimentos/X.yaml}\n",
        encoding="utf-8",
    )
    with pytest.raises(ProtocolError, match="en HEAD"):  # sin commitear no cuenta
        caja.candidato(repo, "cand-x")
    commit_all(repo, "versiones")
    cfg.write_text("nombre: X-cambiada\n", encoding="utf-8")  # árbol de trabajo: no cuenta
    c = caja.candidato(repo, "cand-x")
    assert c.config == "experimentos/X.yaml"
    assert c.config_sha256 == hashlib.sha256(b"nombre: X\n").hexdigest()
    assert c.versiones_entrada_sha256


def test_entradas_cambiadas_durante_la_evaluacion(abierta, monkeypatch):
    original = vault.EVALUADORES["caja_v1"]
    fijadas = abierta.estado["huellas"]

    def cambia(c):
        out = original(c)
        abierta.estado["huellas"] = {**fijadas, "entradas": {"sha256": "ingesta"}}
        return out

    monkeypatch.setitem(vault.EVALUADORES, "caja_v1", cambia)
    with pytest.raises(ProtocolError, match="cambiaron durante") as e:
        vault.execute_opening(abierta.ctx, frase=FRASE, sin_ancla=True)
    assert "dias" not in str(e.value)
    ultima = abierta.ctx.registry.vault_log.entries()[-1]
    assert ultima["tipo"] == "apertura_fallida"
    assert ultima["datos"]["error_tipo"] == "entradas_cambiadas"
    assert abierta.ctx.registry.vault_openings() == 0
    assert vault.pending_request(abierta.ctx.registry) is not None
    assert not (abierta.informes / "caja").exists()
