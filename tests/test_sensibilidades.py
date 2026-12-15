"""Restauración de artefactos con `exp verify --restaurar` y sensibilidades del banco."""

from __future__ import annotations

import shutil
from datetime import timedelta

import pytest

from marea import web_export
from marea.backtest.datos import FuenteDatos
from marea.banco import load_banco
from marea.errors import ProtocolError
from marea.protocol import provenance
from marea.protocol.experimentos import (
    _ejecutar,
    correr_experimento,
    entradas,
    lineas_fijas,
    promover,
    verificar_experimento,
)
from marea.protocol.registry import Registry
from marea.protocol.sensibilidades import TIPO, correr_sensibilidades, puntos
from marea.timeutils import local_midnight_utc
from tests import sintetico
from tests.test_experimentos import DESDE, HASTA, _cfg, loader  # noqa: F401 (fixture)

CFG = {"fv": {"tipo": "meteo_pvlib"}, "t_ext": {"tipo": "meteo"}}


def _kw(tmp_path, loader, zones):  # noqa: F811
    return {
        "registry": Registry(tmp_path / "registry", repo=tmp_path),
        "zones": zones,
        "loader": loader,
        "banco": load_banco("mixto"),
        "desde": DESDE,
        "hasta": HASTA,
        "informes": tmp_path / "reports",
        "comprobar_git": False,
        "series": sintetico.SERIES,
    }


def test_verify_restaura_artefactos_perdidos(tmp_path, loader, zones):  # noqa: F811
    kw = _kw(tmp_path, loader, zones)
    reg = kw["registry"]
    cfg = _cfg(tmp_path, "E1", CFG)
    e = reg.new_experiment("E1: FV meteo")["datos"]["id"]
    r = correr_experimento(e, cfg, **kw)["resumen"]
    carpeta = tmp_path / r["informe"]
    shutil.rmtree(carpeta)
    with pytest.raises(ProtocolError, match="restaurar"):
        verificar_experimento(e, cfg, raiz=tmp_path, **kw)
    v = verificar_experimento(e, cfg, raiz=tmp_path, restaurar=True, **kw)["verificacion"]
    assert v["coincide"] and v["dias_sha256_coincide"] and v["restaurado"]
    assert provenance.file_sha256(carpeta / "dias.parquet") == r["dias_sha256"]
    assert (carpeta / "resumen.json").is_file()
    # Restaurado, el experimento vuelve a poder promoverse y verificarse normalmente.
    assert promover(e, registry=reg, raiz=tmp_path, zones=zones)["aceptada"]
    assert verificar_experimento(e, cfg, raiz=tmp_path, **kw)["verificacion"]["coincide"]
    assert reg.n_global() == 1


def test_puntos_predefinidos_y_base():
    pts = {p.id: p for p in puntos()}
    assert pts["comunes.bateria.rte[1]"].base and not pts["comunes.bateria.rte[0]"].base
    assert pts["precios.margen_mas_ajustes_eur_kwh[1]"].base  # 0,010 + 0,012
    assert pts["comunes.bateria.ventana_soc[1]"].base
    assert pts["cliente[0]"].base and pts["cliente[2]"].cliente == "solo_flota"
    assert pts["escenario[1]"].escenario == "rd1063" and not pts["escenario[1]"].cambios
    assert not pts["optimista"].base and pts["optimista"].grupo == "combinadas"
    assert sum(not p.base for p in pts.values()) == 20


def test_cache_de_fijas_distingue_las_sensibilidades(tmp_path, loader):  # noqa: F811
    ini, fin = local_midnight_utc(DESDE), local_midnight_utc(HASTA + timedelta(days=1))
    kw = {"carpeta": tmp_path, "zonas_sha": "z"}
    costes = []
    for banco in (
        load_banco("mixto"),
        load_banco("mixto", cambios={"comunes.bateria.rte": 0.84}),
        load_banco("mixto", escenario="rd1063"),
    ):
        f = FuenteDatos(banco, loader, inicio=ini, fin=fin, series=sintetico.SERIES)
        costes.append(lineas_fijas(banco, f, DESDE, HASTA, **kw)[0].drop(columns="dia"))
    assert len(list(tmp_path.iterdir())) == 3
    assert not costes[0].equals(costes[1]) and not costes[0].equals(costes[2])


def test_sensibilidades_registradas_y_exportadas(tmp_path, loader, zones):  # noqa: F811
    kw = _kw(tmp_path, loader, zones)
    reg = kw["registry"]
    cfg = _cfg(tmp_path, "E1", CFG)
    e = reg.new_experiment("E1: FV meteo")["datos"]["id"]
    correr_experimento(e, cfg, **kw)
    promover(e, registry=reg, raiz=tmp_path, zones=zones)

    def calcular(p, config, zones_path, informes, repo, nombre):
        banco = load_banco(p.cliente, cambios=p.cambios or None, escenario=p.escenario)
        salida = informes / "sensibilidades" / nombre / p.carpeta
        args = {k: kw[k] for k in ("zones", "loader", "desde", "hasta", "informes", "series")}
        out = _ejecutar(
            {"nombre": "E1", "previsores": CFG},
            "E1",
            zones_path=zones_path,
            banco=banco,
            salida=salida,
            repo=repo,
            **args,
        )
        return out["resumen"]

    with pytest.raises(ProtocolError, match="no es la configuración"):
        correr_sensibilidades(_cfg(tmp_path, "otra", {}), registry=reg, comprobar_git=False)
    solo = ["comunes.bateria.rte[0]", "escenario[1]", "comunes.bateria.rte[1]"]
    hechos = correr_sensibilidades(
        cfg,
        registry=reg,
        informes=tmp_path / "reports",
        solo=solo,
        comprobar_git=False,
        calcular=calcular,
    )
    assert [h["datos"]["punto"] for h in hechos] == solo[:2]  # el punto base no se calcula
    assert reg.n_global() == 1 and len(entradas(reg, TIPO)) == 2
    assert reg.verify_all()["experiments"] == []
    assert "## Sensibilidades del banco" in (tmp_path / "registry" / "LEADERBOARD.md").read_text(
        encoding="utf-8"
    )

    esc = {
        "campeon": e,
        "periodos": {
            "total": {
                "ahorro_D_eur_dia": 1.0,
                "fraccion_D_sobre_E": 0.5,
                "coste_eur_dia": {"A": 1.0},
                "dias": 6,
            }
        },
    }
    reg_json = reg.experiments.entries()
    s = web_export.sensibilidades(esc, reg_json)
    assert s["estado"] == "parcial"
    rte = next(x for x in s["una_a_una"] if x["clave"] == "comunes.bateria.rte")
    assert set(rte["resultados"][0]) == {
        "ahorro_D_eur_dia",
        "fraccion_D_sobre_E",
        "coste_eur_dia",
        "dias",
    }
    assert set(rte["resultados"][0]["coste_eur_dia"]) == {"A", "B", "C", "C2", "D", "E"}
    assert rte["resultados"][1]["ahorro_D_eur_dia"] == 1.0  # base = campeón
    assert rte["resultados"][2] is None
    assert web_export.laboratorio(reg_json)["sensibilidades_registradas"] == 2
    assert all(ev["tipo"] != TIPO for ev in web_export.laboratorio(reg_json)["eventos"])


def test_export_marca_la_base_con_el_cliente_del_campeon():
    """Con un campeón de ``solo_frio``, el punto base de ``cliente`` es solo_frio, no mixto."""
    total = {
        "dias": 2,
        "ahorro_D_eur_dia": 0.5,
        "fraccion_D_sobre_E": 0.4,
        "coste_eur": {"C": 4.0, "D": 3.0},
    }
    reg = [
        {
            "tipo": TIPO,
            "datos": {
                "campeon": "EXP-0009",
                "punto": p,
                "grupo": "una_a_una",
                "clave": p.split("[")[0],
                "cliente": cli,
                "nivel2": {"total": total},
            },
        }
        for p, cli in (("comunes.bateria.rte[0]", "solo_frio"), ("cliente[0]", "mixto"))
    ]
    base = {"ahorro_D_eur_dia": 9.0, "fraccion_D_sobre_E": 0.9, "coste_eur_dia": {}, "dias": 2}
    esc = {"campeon": "EXP-0009", "periodos": {"total": base}}
    s = web_export.sensibilidades(esc, reg)
    cli = next(x for x in s["una_a_una"] if x["clave"] == "cliente")
    assert cli["valores"][1] == "solo_frio"
    assert cli["resultados"][1]["ahorro_D_eur_dia"] == 9.0  # base = campeón (solo_frio)
    assert cli["resultados"][0]["ahorro_D_eur_dia"] == 0.5  # mixto: punto calculado
    assert web_export._cliente_campeon("EXP-0009", reg) == "solo_frio"
    assert web_export._cliente_campeon("EXP-0001", []) == "mixto"


def test_examen_sale_del_registro_y_solo_con_resultado(tmp_path):
    log = tmp_path / "vault_log.jsonl"
    assert web_export.examen(log) is None
    log.write_text('{"tipo":"apertura_solicitada","datos":{}}\n', encoding="utf-8")
    assert web_export.examen(log) is None
    ex = web_export.examen()
    assert ex["candidato"] == "vivo-E7" and ex["dias_evaluados"] == 343
    assert ex["ic_supera_cero_ambos_bloques"] is True
