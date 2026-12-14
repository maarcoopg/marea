import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from marea.errors import ChainBroken, ProtocolError
from marea.protocol.cli import app
from marea.protocol.registry import GENESIS, Chain, Registry


def _chain(tmp_path, n=3):
    chain = Chain(tmp_path / "c.jsonl")
    for i in range(n):
        chain.append("evento", {"i": i})
    return chain


def test_cadena_valida_y_enlazada(tmp_path):
    chain = _chain(tmp_path)
    entries = chain.entries()
    assert chain.verify() == []
    assert entries[0]["prev"] == GENESIS
    assert entries[1]["prev"] == entries[0]["hash"]
    assert [e["n"] for e in entries] == [1, 2, 3]


def test_editar_una_linea_rompe_la_cadena(tmp_path):
    chain = _chain(tmp_path)
    lines = chain.path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[1])
    entry["datos"]["i"] = 99
    lines[1] = json.dumps(entry)
    chain.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert any("hash" in p for p in chain.verify())
    with pytest.raises(ChainBroken):
        chain.append("evento", {})


def test_editar_y_recalcular_hash_rompe_el_enlace(tmp_path):
    from marea.protocol.registry import canonical, entry_hash

    chain = _chain(tmp_path)
    lines = chain.path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[0])
    entry["datos"]["i"] = 99
    entry["hash"] = entry_hash(entry)
    lines[0] = canonical(entry)
    chain.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert any("enlaza" in p for p in chain.verify())


@pytest.mark.parametrize("accion", ["borrar", "reordenar", "truncar_json"])
def test_borrar_reordenar_o_corromper(tmp_path, accion):
    chain = _chain(tmp_path)
    lines = chain.path.read_text(encoding="utf-8").splitlines()
    if accion == "borrar":
        del lines[1]
    elif accion == "reordenar":
        lines[0], lines[1] = lines[1], lines[0]
    else:
        lines[2] = lines[2][:-5]
    chain.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert chain.verify()


def test_experimento_con_arbol_limpio_entra_en_ranking(repo):
    reg = Registry(repo / "registry", repo=repo)
    e1 = reg.new_experiment(
        "Persistencia semanal mejora a persistencia diaria",
        zones_path=repo / "config" / "zones.yaml",
    )
    assert e1["datos"]["estado"] == "ranking" and e1["datos"]["n_global"] == 1
    # Cambios pendientes del propio registro no ensucian el árbol...
    e2 = reg.new_experiment("Segunda hipótesis", zones_path=repo / "config" / "zones.yaml")
    assert e2["datos"]["estado"] == "ranking"
    # ...pero un cambio de código sí.
    (repo / "codigo.py").write_text("X = 2\n", encoding="utf-8")
    e3 = reg.new_experiment("Tercera", zones_path=repo / "config" / "zones.yaml")
    assert e3["datos"]["estado"] == "borrador" and e3["datos"]["id"] == "EXP-0003"
    assert reg.n_global() == 3
    board = (repo / "registry" / "LEADERBOARD.md").read_text(encoding="utf-8")
    assert "**3**" in board and "borrador" in board and "0/1" in board


def test_hipotesis_obligatoria(repo):
    reg = Registry(repo / "registry", repo=repo)
    with pytest.raises(ProtocolError):
        reg.new_experiment("   ")


def test_contador_n_no_se_reinicia_sin_romper_la_cadena(repo):
    reg = Registry(repo / "registry", repo=repo)
    zp = repo / "config" / "zones.yaml"
    for i in range(3):
        reg.new_experiment(f"h{i}", zones_path=zp)
    lines = reg.experiments.path.read_text(encoding="utf-8").splitlines()
    reg.experiments.path.write_text("\n".join(lines[1:]) + "\n", encoding="utf-8")
    with pytest.raises(ChainBroken):
        reg.new_experiment("h4", zones_path=zp)


def test_cli_exp_new_sobre_registro_temporal(repo):
    runner = CliRunner()
    args = ["--raiz", str(repo), "--zonas", str(repo / "config" / "zones.yaml")]
    res = runner.invoke(app, [*args, "exp", "new", "--hipotesis", "Prueba de la CLI"])
    assert res.exit_code == 0, res.output
    assert "EXP-0001" in res.output and "ranking" in res.output
    res = runner.invoke(app, [*args, "registry", "verify"])
    assert res.exit_code == 0 and "experiments: cadena válida" in res.output
    path = repo / "registry" / "experiments.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace("CLI", "cli"), encoding="utf-8")
    res = runner.invoke(app, [*args, "registry", "verify"])
    assert res.exit_code == 1


def _escritor(ruta: str, proceso: int, veces: int) -> None:
    chain = Chain(Path(ruta))
    for i in range(veces):
        chain.append("evento", {"proceso": proceso, "i": i})


def test_append_concurrente_entre_procesos_mantiene_la_cadena(tmp_path):
    """Varios procesos a la vez: cada uno lee el último y escribe bajo el bloqueo."""
    import multiprocessing as mp

    ruta = tmp_path / "c.jsonl"
    Chain(ruta).append("inicio", {})
    ctx = mp.get_context("spawn")
    procesos = [ctx.Process(target=_escritor, args=(str(ruta), p, 15)) for p in range(5)]
    for p in procesos:
        p.start()
    for p in procesos:
        p.join(timeout=120)
        assert p.exitcode == 0
    chain = Chain(ruta)
    assert chain.verify() == []
    entries = chain.entries()
    assert len(entries) == 1 + 5 * 15
    assert len({e["n"] for e in entries}) == len(entries)


def test_bloqueo_es_reentrante_y_excluye_a_otro_proceso(tmp_path):
    import subprocess
    import sys

    from marea.protocol.registry import bloqueo

    ruta = tmp_path / "c.jsonl"
    codigo = (
        "import sys\n"
        "from pathlib import Path\n"
        "from marea.errors import ProtocolError\n"
        "from marea.protocol.registry import bloqueo\n"
        "try:\n"
        "    with bloqueo(Path(sys.argv[1]), espera_s=0.3):\n"
        "        sys.exit(0)\n"
        "except ProtocolError:\n"
        "    sys.exit(3)\n"
    )
    with bloqueo(ruta), bloqueo(ruta):  # reentrante en el mismo proceso
        Chain(ruta).append("dentro", {})
        bloqueado = subprocess.run([sys.executable, "-c", codigo, str(ruta)], timeout=60)
    assert bloqueado.returncode == 3
    libre = subprocess.run([sys.executable, "-c", codigo, str(ruta)], timeout=60)
    assert libre.returncode == 0
