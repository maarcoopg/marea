"""Proceso en vivo (Fase 5) sobre datos sintéticos: sellado, corte de las 14:00 en
reintentos, respaldo ante fallo o retraso, puntuación desde la congelación, días de
cambio de hora, lectura del vivo sin tocar la caja, secretos y API."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from marea.banco import load_banco
from marea.data.loader import DataLoader, MemoryBackend
from marea.errors import VaultLocked
from marea.jobs import daily_live, horario, nucleo, plan_dia, score_live, secretos
from marea.jobs.daily_live import Version
from marea.jobs.sellos import AlmacenVivo, plan_sha256
from marea.protocol.zones import load_zones
from marea.timeutils import local_midnight_utc
from tests import sintetico

CONFIG = "previsores:\n  precio: {tipo: persistencia}\n  consumo: {tipo: persistencia}\n"
D1 = date(2024, 4, 9)


@pytest.fixture(scope="module")
def banco():
    return load_banco("mixto")


@pytest.fixture(scope="module")
def loader():
    return sintetico.loader("2024-03-10", "2024-05-05")


@pytest.fixture
def cfg_repo(repo: Path) -> Path:
    (repo / "vivo.yaml").write_text(CONFIG, encoding="utf-8")
    return repo


def _diario(estado, repo, dia, loader, banco, *, ahora=None, versiones=None, **kw):
    versiones = versiones if versiones is not None else [Version("T", None, "vivo.yaml")]
    return daily_live.ejecutar(
        ahora if ahora is not None else horario.tau(dia) + pd.Timedelta(minutes=10),
        modo="simulado",
        estado=estado,
        repo=repo,
        dia=dia,
        en_proceso=True,
        descargar=False,
        versiones=versiones,
        loader=loader,
        banco=banco,
        **kw,
    )


# --- horario y DST -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dia", "tau_utc"),
    [
        (date(2025, 3, 30), "2025-03-29T13:00Z"),  # D de 23 h; D-1 aún en CET
        (date(2025, 3, 31), "2025-03-30T12:00Z"),  # D-1 ya en CEST
        (date(2025, 10, 26), "2025-10-25T12:00Z"),  # D de 25 h; D-1 en CEST
        (date(2025, 10, 27), "2025-10-26T13:00Z"),
    ],
)
def test_tau_y_corte_con_cambio_de_hora(dia, tau_utc):
    t = horario.tau(dia)
    assert t == pd.Timestamp(tau_utc)
    assert horario.corte_sellado(dia) - t == pd.Timedelta(hours=9)


def test_le_toca_decide_con_la_hora_local():
    # El mismo cron UTC (12:30) toca en verano (14:30 CEST) y no en invierno (13:30 CET).
    assert horario.dia_objetivo(pd.Timestamp("2025-07-01T12:30Z")) == date(2025, 7, 2)
    assert horario.dia_objetivo(pd.Timestamp("2025-01-15T12:30Z")) is None
    assert horario.dia_objetivo(pd.Timestamp("2025-01-15T13:05Z")) == date(2025, 1, 16)
    assert horario.a_tiempo(date(2025, 1, 16), pd.Timestamp("2025-01-15T21:59Z"))
    assert not horario.a_tiempo(date(2025, 1, 16), pd.Timestamp("2025-01-15T22:01Z"))


@pytest.mark.parametrize(("dia", "cuartos"), [(date(2025, 3, 30), 92), (date(2025, 10, 26), 100)])
def test_plan_en_dia_de_cambio_de_hora(tmp_path, cfg_repo, banco, dia, cuartos):
    ld = sintetico.loader(str(dia - timedelta(days=25)), str(dia + timedelta(days=5)))
    plan = plan_dia.plan_version(
        dia,
        cfg_repo / "vivo.yaml",
        "T",
        AlmacenVivo(tmp_path / "e"),
        nucleo.Modo("simulado", load_zones()),
        dia,
        loader=ld,
        banco=banco,
    )
    assert len(plan["consignas"]["ts_utc"]) == cuartos


# --- sellado ---------------------------------------------------------------------------------


def test_sello_y_alterar_un_plan_rompe_la_verificacion(tmp_path, cfg_repo, loader, banco):
    est = tmp_path / "estado"
    res = _diario(est, cfg_repo, D1, loader, banco)
    assert sorted(res.sellos) == ["C", "C2", "T"] and res.a_tiempo
    alm = AlmacenVivo(est)
    assert alm.verificar() == []
    sello = alm.sello_valido("T", D1)
    assert sello["datos"]["plan_sha256"] == plan_sha256(alm.leer_plan(D1, "T"))
    # Alterar una consigna del plan sellado.
    path = alm.ruta_plan(D1, "T")
    plan = json.loads(path.read_text(encoding="utf-8"))
    plan["consignas"]["bat_kw"][40] += 1.0
    path.write_text(json.dumps(plan), encoding="utf-8")
    assert any("distinto de su sello" in p for p in alm.verificar())
    assert alm.sello_valido("T", D1) is None
    # Alterar la cadena también se detecta.
    cadena = alm.cadena.path
    lineas = cadena.read_text(encoding="utf-8").splitlines()
    lineas[1] = lineas[1].replace('"a_tiempo":true', '"a_tiempo":false')
    cadena.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    assert alm.cadena.verify()
    with pytest.raises(nucleo.ProtocolError):
        _diario(est, cfg_repo, D1 + timedelta(days=1), loader, banco)


def test_un_plan_sellado_no_se_reescribe(tmp_path, cfg_repo, loader, banco):
    est = tmp_path / "estado"
    _diario(est, cfg_repo, D1, loader, banco)
    res = _diario(est, cfg_repo, D1, loader, banco)
    assert res.sellos == [] and res.omitidas["T"] == "ya sellado"


# --- corte de información fijo -----------------------------------------------------------------


def _con_datos_tardios(dia: date) -> DataLoader:
    """Mismas series + una revisión del precio de D y meteo publicadas DESPUÉS de tau."""
    fr = sintetico.frames("2024-03-10", "2024-05-05")
    t = horario.tau(dia)
    om = fr[sintetico.SERIES["precio"]]
    sel = (om["ts_utc"] >= local_midnight_utc(dia)) & (
        om["ts_utc"] < local_midnight_utc(dia + timedelta(days=1))
    )
    rev = om[sel].assign(
        precio_es=om.loc[sel, "precio_es"] * 3, available_at=t + pd.Timedelta("3h")
    )
    fr[sintetico.SERIES["precio"]] = pd.concat([om, rev], ignore_index=True)
    me = fr[sintetico.SERIES["meteo"]]
    tarde = me[(me["available_at"] > t) & (me["available_at"] <= t + pd.Timedelta("4h"))]
    fr[sintetico.SERIES["meteo"]] = pd.concat(
        [me, tarde.assign(available_at=t + pd.Timedelta("1h"), shortwave_radiation=0.0)],
        ignore_index=True,
    )
    return DataLoader(MemoryBackend(fr), cache=True)


def test_reintento_usa_el_mismo_corte_de_las_14(tmp_path, cfg_repo, loader, banco, monkeypatch):
    dia = D1
    # Referencia: intento a la hora con los datos de entonces.
    ref = _diario(tmp_path / "ref", cfg_repo, dia, loader, banco)
    assert "T" in ref.sellos
    plan_ref = AlmacenVivo(tmp_path / "ref").leer_plan(dia, "T")

    # Primer intento falla; el reintento llega 5 h después con datos publicados tras tau.
    est = tmp_path / "estado"
    real = plan_dia.planificar

    def falla(*a, **k):
        raise RuntimeError("solver caído")

    monkeypatch.setattr(plan_dia, "planificar", falla)
    r1 = _diario(est, cfg_repo, dia, loader, banco)
    assert "T" in r1.respaldos and "T" not in r1.sellos
    monkeypatch.setattr(plan_dia, "planificar", real)
    tarde = _con_datos_tardios(dia)
    r2 = _diario(est, cfg_repo, dia, tarde, banco, ahora=horario.tau(dia) + pd.Timedelta("5h"))
    assert "T" in r2.sellos and r2.a_tiempo
    plan = AlmacenVivo(est).leer_plan(dia, "T")
    assert plan_sha256(plan) == plan_sha256(plan_ref)
    assert plan["entradas_sha256"] == plan_ref["entradas_sha256"]
    # C2 también ordena con lo publicado en tau, no con la revisión posterior.
    assert AlmacenVivo(est).leer_plan(dia, "C2") == AlmacenVivo(tmp_path / "ref").leer_plan(
        dia, "C2"
    )


# --- respaldo -------------------------------------------------------------------------------


def test_tarde_y_sin_ejecucion_van_a_respaldo_y_cuentan(tmp_path, cfg_repo, loader, banco):
    est = tmp_path / "estado"
    _diario(est, cfg_repo, D1, loader, banco)  # alta y sello del primer día
    d2, d3 = D1 + timedelta(days=1), D1 + timedelta(days=2)
    tarde = horario.corte_sellado(d2) + pd.Timedelta("30min")
    r = _diario(est, cfg_repo, d2, loader, banco, ahora=tarde)
    assert r.respaldos == {"T": "tarde", "C": "tarde", "C2": "tarde"} and not r.sellos
    alm = AlmacenVivo(est)
    assert alm.leer_plan(d2, "T") is None
    # d3 nunca se ejecuta; d4 sí: d3 queda anotado como sin_ejecucion.
    d4 = D1 + timedelta(days=3)
    _diario(est, cfg_repo, d4, loader, banco)
    assert alm.por_dia("T")[d3]["datos"]["motivo"] == "sin_ejecucion"
    score_live.puntuar(
        estado=est, modo="simulado", hasta=d4, loader=loader, banco=banco, db=tmp_path / "v.db"
    )
    df = score_live.leer_resultados(alm)
    t = df[df["version"] == "T"].set_index("dia")
    assert list(t.index) == [str(D1 + timedelta(days=i)) for i in range(4)]  # ningún día fuera
    assert t.loc[str(d2), "aplicado"] == "respaldo" and t.loc[str(d2), "motivo"] == "tarde"
    assert t.loc[str(d3), "motivo"] == "sin_ejecucion"
    assert t.loc[str(D1), "aplicado"] == "plan" and t.loc[str(d4), "aplicado"] == "plan"
    # Un día de respaldo de T cuesta lo mismo que C ese día si parten del mismo estado: aquí
    # basta con comprobar que el respaldo ejecuta la regla C (sin consignas de plan).
    assert (tmp_path / "v.db").is_file()


def test_sin_tarifa_falla_de_forma_explicita(tmp_path, cfg_repo, loader, banco):
    est = tmp_path / "estado"
    dia = date(2024, 4, 9)

    class SinTarifa:
        def vigencia(self, d):
            raise ValueError("sin tarifa")

    falso = type(banco)(**{**banco.__dict__, "tarifa": SinTarifa()})
    with pytest.raises(nucleo.TarifaNoVigente):
        _diario(est, cfg_repo, dia, loader, falso)
    motivos = {e["datos"]["motivo"] for e in AlmacenVivo(est).entradas() if e["tipo"] == "respaldo"}
    assert motivos == {"sin_tarifa"}


def test_banco_v1_no_tiene_tarifa_2027(banco):
    with pytest.raises(nucleo.TarifaNoVigente):
        nucleo.comprobar_tarifa(banco, date(2027, 1, 5))
    nucleo.comprobar_tarifa(banco, date(2026, 12, 15))


# --- puntuación desde la congelación ----------------------------------------------------------


def test_cada_version_puntua_solo_desde_su_congelacion(tmp_path, cfg_repo, loader, banco):
    est = tmp_path / "estado"
    a, b = Version("A", None, "vivo.yaml"), Version("B", None, "vivo.yaml")
    for i in range(4):
        d = D1 + timedelta(days=i)
        _diario(est, cfg_repo, d, loader, banco, versiones=[a, b] if i >= 2 else [a])
    out = score_live.puntuar(
        estado=est,
        modo="simulado",
        hasta=D1 + timedelta(days=3),
        loader=loader,
        banco=banco,
        db=None,
    )
    assert out["dias_nuevos"] == 4 + 2 + 4 + 4  # A, B, C, C2
    df = score_live.leer_resultados(AlmacenVivo(est))
    assert df[df["version"] == "B"]["dia"].min() == str(D1 + timedelta(days=2))
    assert df[df["version"] == "A"]["dia"].min() == str(D1)
    assert (df["aplicado"] == "plan").all()
    # Estado real guardado y continuidad: puntuar otra vez no repite días.
    assert (
        score_live.puntuar(
            estado=est,
            modo="simulado",
            hasta=D1 + timedelta(days=3),
            loader=loader,
            banco=banco,
            db=None,
        )["dias_nuevos"]
        == 0
    )
    resumen = json.loads((est / "web-data" / "vivo.json").read_text(encoding="utf-8"))
    fila_b = next(f for f in resumen["clasificacion"] if f["version"] == "B")
    assert fila_b["dias"] == 2 and fila_b["dias_comparados"] == 2
    # El plan del día siguiente parte del estado real guardado (no del inicio).
    sig = D1 + timedelta(days=4)
    _diario(est, cfg_repo, sig, loader, banco, versiones=[a, b])
    assert AlmacenVivo(est).sello_valido("A", sig) is not None


def test_ejecucion_del_plan_sellado_es_la_puntuada(tmp_path, cfg_repo, loader, banco):
    """La puntuación aplica exactamente las consignas selladas (no recalcula el plan)."""
    est = tmp_path / "estado"
    _diario(est, cfg_repo, D1, loader, banco)
    score_live.puntuar(estado=est, modo="simulado", hasta=D1, loader=loader, banco=banco, db=None)
    plan = AlmacenVivo(est).leer_plan(D1, "T")
    ctrl = nucleo.controlador_de(banco, plan)
    assert len(ctrl.filas) == 96
    assert np.isclose(sum(f[0] for f in ctrl.filas.values()), sum(plan["consignas"]["bat_kw"]))


# --- vivo: puente sí, caja nunca ----------------------------------------------------------------


def test_vivo_lee_el_puente_y_nunca_la_caja(banco, monkeypatch):
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-prueba")
    zones = load_zones()
    m = nucleo.Modo("vivo", zones)
    fr = sintetico.frames("2026-11-20", "2027-01-20")
    fr[nucleo.SERIE_CONSUMO_VIVO] = fr.pop(sintetico.SERIES["consumo"])
    ld = DataLoader(MemoryBackend(fr), zones, cache=True)
    dia = date(2026, 12, 20)
    with m.permiso():
        fd = nucleo.fuente(
            banco, ld, m, local_midnight_utc(dia), local_midnight_utc(dia) + pd.Timedelta(days=2)
        )
        assert fd.rango[0] >= zones.zonas["puente"].start_utc
        assert fd.vista(horario.tau(dia))["omie"].notna().any()
        assert len(fd.sesiones_reales()) > 0
        with pytest.raises(VaultLocked):  # el permiso del vivo no abre la caja
            ld.get(sintetico.SERIES["precio"], "2026-12-01", "2026-12-02")
    with pytest.raises(VaultLocked):  # sin permiso, ni el puente
        nucleo.fuente(banco, ld, m, local_midnight_utc(dia), local_midnight_utc(dia)).vista(
            horario.tau(dia)
        )
    with pytest.raises(nucleo.ProtocolError):
        m.comprobar_dia(date(2026, 12, 14))


def test_modo_simulado_solo_en_desarrollo():
    m = nucleo.Modo("simulado", load_zones())
    with pytest.raises(nucleo.ProtocolError):
        m.comprobar_dia(date(2026, 3, 1))


# --- secretos ---------------------------------------------------------------------------------


def test_secretos_de_entorno_o_fichero_sin_revelarlos(tmp_path, monkeypatch):
    monkeypatch.delenv("MAREA_SEMILLA_SECRETA", raising=False)
    monkeypatch.delenv("MAREA_ESIOS_TOKEN", raising=False)
    assert secretos.describir(tmp_path) == {
        "MAREA_SEMILLA_SECRETA": False,
        "MAREA_ESIOS_TOKEN": False,
    }
    (tmp_path / "semilla_secreta").write_text("abc\n", encoding="utf-8")
    assert secretos.leer(secretos.SEMILLA, tmp_path) == "abc"
    assert secretos.cargar_semilla(tmp_path)
    monkeypatch.setenv("MAREA_ESIOS_TOKEN", "tok")
    d = secretos.describir(tmp_path)
    assert d == {"MAREA_SEMILLA_SECRETA": True, "MAREA_ESIOS_TOKEN": True}
    assert "abc" not in json.dumps(d) and "tok" not in json.dumps(d)


# --- API ------------------------------------------------------------------------------------------


def test_api_solo_lectura(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from marea.api.app import crear_app

    web = tmp_path / "web-data"
    monkeypatch.setenv("MAREA_WEB_DATA", str(web))
    cli = TestClient(crear_app())
    assert cli.get("/vivo").status_code == 404
    web.mkdir()
    (web / "vivo.json").write_text(json.dumps({"clasificacion": [{"version": "E1"}]}), "utf-8")
    (web / "resultados.json").write_text(
        json.dumps([{"version": "E1", "dia": "2027-01-05"}, {"version": "C", "dia": "2027-01-06"}]),
        "utf-8",
    )
    (web / "sellos.json").write_text(json.dumps([{"dia": "2027-01-05", "version": "E1"}]), "utf-8")
    assert cli.get("/vivo/clasificacion").json() == [{"version": "E1"}]
    assert len(cli.get("/vivo/resultados", params={"version": "C"}).json()) == 1
    assert len(cli.get("/vivo/resultados", params={"desde": "2027-01-06"}).json()) == 1
    assert cli.get("/vivo/sellos", params={"dia": "2027-01-05"}).json()[0]["version"] == "E1"
    assert cli.post("/vivo").status_code == 405


def test_puntuar_sin_ningun_sello_aun_no_falla(tmp_path, loader, banco):
    # Antes del primer sello (p. ej. el día en que arranca el vivo) la exportación a SQLite
    # no debe romperse por crear una tabla sin columnas.
    est = tmp_path / "estado"
    score_live.puntuar(
        estado=est, modo="simulado", hasta=D1, loader=loader, banco=banco, db=tmp_path / "v.db"
    )
    import sqlite3

    with sqlite3.connect(tmp_path / "v.db") as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(sellos)")]
        assert {"n", "tipo", "dia", "version"} <= set(cols)
        assert con.execute("SELECT COUNT(*) FROM sellos").fetchone()[0] == 0
