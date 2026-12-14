"""Apertura de la caja: requisitos, presupuesto de una apertura y registro."""

import json

import pandas as pd
import pytest
from typer.testing import CliRunner

from marea.errors import ProtocolError, VaultBudgetExhausted
from marea.protocol import vault, zones
from marea.protocol.cli import app
from marea.protocol.registry import Registry
from tests.conftest import commit_all, git

FRASE = "frase-temporal-de-pruebas"


@pytest.fixture
def ctx(repo):
    zp = repo / "config" / "zones.yaml"
    zones.lock(zp)
    reg = Registry(repo / "registry", repo=repo)
    reg.init()
    vault.set_key(reg.root, FRASE)
    commit_all(repo, "zonas bloqueadas")
    git(repo, "tag", "cand-v1")
    return vault.VaultContext(repo, reg, zp)


def _request(ctx, **kw):
    args = {
        "candidato": "cand-v1",
        "motivo": "examen final",
        "evaluador": "prueba",
        "sin_ancla": True,
    }
    return vault.request_opening(ctx, **{**args, **kw})


def test_flujo_completo(ctx):
    _request(ctx)
    commit_all(ctx.repo, "solicitud de apertura")
    result = vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    assert result["tipo"] == "apertura_resultado"
    caja = zones.load_zones(ctx.zones_path).vault
    esperado = int((caja.end_utc - caja.start_utc) / pd.Timedelta("15min"))
    assert result["datos"]["informe"]["filas"] == esperado
    tipos = [e["tipo"] for e in ctx.registry.vault_log.entries()]
    assert tipos == ["apertura_solicitada", "apertura_iniciada", "apertura_resultado"]
    assert ctx.registry.verify_all() == {"experiments": [], "vault_log": [], "seals": []}
    assert "1/1" in (ctx.registry.root / "LEADERBOARD.md").read_text(encoding="utf-8")


def test_presupuesto_una_apertura(ctx):
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    commit_all(ctx.repo, "resultado")
    with pytest.raises(VaultBudgetExhausted):
        _request(ctx)
    with pytest.raises(VaultBudgetExhausted):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)


def test_fallo_tecnico_no_consume_y_se_reintenta(ctx, monkeypatch):
    """Solo apertura_resultado consume la apertura; un fallo sin informe se reintenta."""
    secreto = "valor-secreto-1234.5678"

    llamadas = {"n": 0}

    def falla_una_vez(c):  # el mismo evaluador en los dos intentos (misma huella)
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise RuntimeError(f"evaluador roto con {secreto}")
        return vault.evaluador_prueba(c)

    monkeypatch.setitem(vault.EVALUADORES, "prueba", falla_una_vez)
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    with pytest.raises(ProtocolError) as info:
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    # Nada del mensaje original se muestra ni se registra (podría llevar valores).
    assert secreto not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    fallo = ctx.registry.vault_log.entries()[-1]
    assert fallo["tipo"] == "apertura_fallida"
    assert set(fallo["datos"]) == {"solicitud", "intento", "error_tipo", "ubicacion"}
    assert fallo["datos"]["error_tipo"] == "RuntimeError"
    assert secreto not in json.dumps(fallo)
    assert ctx.registry.vault_openings() == 0
    with pytest.raises(VaultBudgetExhausted):  # la apertura sigue reservada a esta solicitud
        _request(ctx, candidato="cand-v1")
    commit_all(ctx.repo, "fallo")
    # Reintento de la MISMA solicitud con el mismo evaluador: produce el informe.
    out = vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    assert out["tipo"] == "apertura_resultado"
    tipos = [e["tipo"] for e in ctx.registry.vault_log.entries()]
    assert tipos == [
        "apertura_solicitada",
        "apertura_iniciada",
        "apertura_fallida",
        "apertura_iniciada",
        "apertura_resultado",
    ]
    iniciadas = [e for e in ctx.registry.vault_log.entries() if e["tipo"] == "apertura_iniciada"]
    assert [e["datos"]["intento"] for e in iniciadas] == [1, 2]
    assert ctx.registry.vault_openings() == 1
    commit_all(ctx.repo, "resultado")
    with pytest.raises(VaultBudgetExhausted):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    with pytest.raises(VaultBudgetExhausted):
        _request(ctx)


def test_evaluador_cambiado_no_se_ejecuta(ctx, monkeypatch):
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    monkeypatch.setattr(vault, "huella_evaluador", lambda nombre: "0" * 64)
    with pytest.raises(ProtocolError, match="evaluador ha cambiado"):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    assert "apertura_iniciada" not in [e["tipo"] for e in ctx.registry.vault_log.entries()]


def test_la_solicitud_ya_consume_presupuesto(ctx):
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    with pytest.raises(VaultBudgetExhausted):
        _request(ctx)


def test_frase_incorrecta_se_registra(ctx):
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    with pytest.raises(ProtocolError, match="Frase"):
        vault.execute_opening(ctx, frase="otra-frase-cualquiera", sin_ancla=True)
    assert ctx.registry.vault_log.entries()[-1]["tipo"] == "frase_incorrecta"


def test_exige_etiqueta_existente(ctx):
    with pytest.raises(ProtocolError, match="etiqueta"):
        _request(ctx, candidato="no-existe")
    assert ctx.registry.vault_openings() == 0


def test_exige_arbol_limpio(ctx):
    (ctx.repo / "codigo.py").write_text("X = 3\n", encoding="utf-8")
    with pytest.raises(ProtocolError, match="cambios"):
        _request(ctx)


def test_exige_solicitud_commiteada(ctx):
    _request(ctx)
    with pytest.raises(ProtocolError, match="commitea"):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    # Una solicitud nunca confirmada no ha dejado ver nada: deshacerla no abre la caja.
    git(ctx.repo, "stash", "-q")
    git(ctx.repo, "stash", "drop", "-q")
    assert ctx.registry.vault_openings() == 0


def test_exige_ancla_externa_por_defecto(ctx, monkeypatch):
    monkeypatch.setitem(vault.EVALUADORES, "real", vault.evaluador_prueba)
    _request(ctx, evaluador="real", sin_ancla=False)
    commit_all(ctx.repo, "solicitud")
    with pytest.raises(ProtocolError, match="ancla"):
        vault.execute_opening(ctx, frase=FRASE)
    with pytest.raises(ProtocolError, match="ancla"):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)


def test_evaluador_de_prueba_solo_sin_ancla(ctx):
    with pytest.raises(ProtocolError, match="solo para pruebas"):
        _request(ctx, sin_ancla=False)


def test_etiqueta_movida_se_detecta(ctx):
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    (ctx.repo / "codigo.py").write_text("X = 4\n", encoding="utf-8")
    commit_all(ctx.repo, "retoque")
    git(ctx.repo, "tag", "-f", "cand-v1")
    with pytest.raises(ProtocolError, match="cambiado"):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)


def test_exige_zonas_bloqueadas(repo):
    reg = Registry(repo / "registry", repo=repo)
    git(repo, "tag", "cand-v1")
    ctx = vault.VaultContext(repo, reg, repo / "config" / "zones.yaml")
    with pytest.raises(ProtocolError, match="bloqueadas"):
        _request(ctx)


def test_set_key_no_guarda_la_frase_ni_sobrescribe(ctx):
    texto = (ctx.registry.root / vault.KEY_FILE).read_text(encoding="utf-8")
    assert FRASE not in texto and "sal" in texto
    assert vault.check_key(ctx.registry.root, FRASE)
    assert not vault.check_key(ctx.registry.root, FRASE + "x")
    with pytest.raises(ProtocolError):
        vault.set_key(ctx.registry.root, "otra-frase-larga-de-sobra")


def test_set_key_frase_corta(tmp_path):
    with pytest.raises(ProtocolError):
        vault.set_key(tmp_path, "corta")


def test_cli_vault_open_dos_pasos(ctx):
    runner = CliRunner()
    base = ["--raiz", str(ctx.repo), "--zonas", str(ctx.zones_path), "vault", "open"]
    args = [
        *base,
        "--candidato",
        "cand-v1",
        "--motivo",
        "examen",
        "--evaluador",
        "prueba",
        "--sin-ancla",
    ]
    res = runner.invoke(app, args)
    assert res.exit_code == 0, res.output
    assert "solicitada" in res.output
    commit_all(ctx.repo, "solicitud")
    res = runner.invoke(app, args, input=FRASE + "\n")
    assert res.exit_code == 0, res.output
    assert "Apertura ejecutada" in res.output
    res = runner.invoke(app, args, input=FRASE + "\n")
    assert res.exit_code == 1


def test_cancelar_solicitud_con_intento_fallido(ctx, monkeypatch):
    """Cancelar una solicitud sin resultado no consume la apertura y deja todo en el log."""

    def falla(c):
        raise RuntimeError("roto")

    monkeypatch.setitem(vault.EVALUADORES, "prueba", falla)
    with pytest.raises(ProtocolError, match="ninguna solicitud pendiente"):
        vault.cancel_request(ctx, motivo="nada")
    sol = _request(ctx)
    commit_all(ctx.repo, "solicitud")
    with pytest.raises(ProtocolError):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    with pytest.raises(ProtocolError, match="motivo"):
        vault.cancel_request(ctx, motivo="  ")
    entry = vault.cancel_request(ctx, motivo="datos de ERA5 revisados")
    assert entry["tipo"] == "solicitud_cancelada"
    d = entry["datos"]
    assert d["solicitud"] == sol["hash"] and d["motivo"] == "datos de ERA5 revisados"
    assert [(i["intento"], i["error_tipo"]) for i in d["intentos"]] == [(1, "RuntimeError")]
    assert vault.pending_request(ctx.registry) is None
    assert ctx.registry.vault_openings() == 0
    with pytest.raises(VaultBudgetExhausted, match="pendiente"):
        vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    # La reserva queda libre: una nueva solicitud sigue siendo la apertura 1/1.
    commit_all(ctx.repo, "cancelada")
    monkeypatch.setitem(vault.EVALUADORES, "prueba", vault.evaluador_prueba)
    nueva = _request(ctx)
    assert nueva["datos"]["numero"] == 1
    commit_all(ctx.repo, "nueva solicitud")
    assert vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)["tipo"] == "apertura_resultado"
    with pytest.raises(ProtocolError, match="ninguna solicitud pendiente"):
        vault.cancel_request(ctx, motivo="tarde")
    assert ctx.registry.verify_all() == {"experiments": [], "vault_log": [], "seals": []}


def test_cli_vault_cancelar(ctx):
    runner = CliRunner()
    base = ["--raiz", str(ctx.repo), "--zonas", str(ctx.zones_path), "vault"]
    _request(ctx)
    assert runner.invoke(app, [*base, "cancelar"]).exit_code == 1  # sin motivo
    res = runner.invoke(app, [*base, "cancelar", "--motivo", "prueba"])
    assert res.exit_code == 0, res.output
    assert "cancelada (0 intentos previos)" in res.output
    assert vault.pending_request(ctx.registry) is None


def test_cancelar_espera_a_la_evaluacion_en_curso(ctx, monkeypatch):
    """open y cancelar no se cruzan: cancelar espera al cerrojo y revalida dentro."""
    import threading

    empezo, seguir = threading.Event(), threading.Event()

    def lento(c):
        empezo.set()
        assert seguir.wait(30)
        return vault.evaluador_prueba(c)

    monkeypatch.setitem(vault.EVALUADORES, "prueba", lento)
    _request(ctx)
    commit_all(ctx.repo, "solicitud")
    res = {}

    def abrir():
        res["open"] = vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)

    def cancelar():
        try:
            vault.cancel_request(ctx, motivo="carrera")
        except ProtocolError as exc:
            res["cancel"] = str(exc)

    t1 = threading.Thread(target=abrir)
    t1.start()
    assert empezo.wait(30)
    t2 = threading.Thread(target=cancelar)
    t2.start()
    t2.join(1.0)
    assert t2.is_alive()  # bloqueada mientras la evaluación corre
    seguir.set()
    t1.join(30)
    t2.join(30)
    assert res["open"]["tipo"] == "apertura_resultado"
    assert "ninguna solicitud pendiente" in res["cancel"]
    tipos = [e["tipo"] for e in ctx.registry.vault_log.entries()]
    assert "solicitud_cancelada" not in tipos


def _iniciada_huerfana(ctx, sol):
    ctx.registry.vault_log.append(
        "apertura_iniciada", {"solicitud": sol["hash"], "ancla_externa": False, "intento": 1}
    )


def test_cancelar_exige_cerrar_el_intento_interrumpido(ctx):
    sol = _request(ctx)
    _iniciada_huerfana(ctx, sol)  # proceso matado a mitad de la evaluación
    with pytest.raises(ProtocolError, match="sin terminar"):
        vault.cancel_request(ctx, motivo="parar")
    cerrado = vault.close_interrupted(ctx)
    assert cerrado["tipo"] == "apertura_fallida"
    assert cerrado["datos"]["error_tipo"] == "interrumpido" and cerrado["datos"]["intento"] == 1
    assert vault.close_interrupted(ctx) is None
    entry = vault.cancel_request(ctx, motivo="parar")
    assert [i["error_tipo"] for i in entry["datos"]["intentos"]] == ["interrumpido"]


def test_open_cierra_el_intento_interrumpido_y_reintenta(ctx):
    sol = _request(ctx)
    _iniciada_huerfana(ctx, sol)
    commit_all(ctx.repo, "solicitud")
    out = vault.execute_opening(ctx, frase=FRASE, sin_ancla=True)
    assert out["tipo"] == "apertura_resultado"
    entradas = ctx.registry.vault_log.entries()
    assert [e["tipo"] for e in entradas] == [
        "apertura_solicitada",
        "apertura_iniciada",
        "apertura_fallida",
        "apertura_iniciada",
        "apertura_resultado",
    ]
    assert entradas[2]["datos"]["error_tipo"] == "interrumpido"
    assert entradas[3]["datos"]["intento"] == 2
