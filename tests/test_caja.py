"""Evaluador caja_v1: cifras del informe, cobertura, precomprobación y ejecución sintética.

Nunca se usa la caja real: la ejecución corre sobre una caja SINTÉTICA (zonas de prueba en
2024 y datos en memoria) y la cobertura sobre un almacén temporal con archivos de prueba.
"""

from __future__ import annotations

import importlib.util
import inspect
import itertools
import re
import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from marea.data.loader import MemoryBackend, _isolated_vault_access
from marea.errors import ProtocolError
from marea.protocol import caja, caja_runner, provenance, stats, vault
from marea.protocol.zones import load_zones
from marea.timeutils import local_midnight_utc, to_utc
from tests import sintetico
from tests.conftest import commit_all
from tests.test_forecast import PUNTOS, meteo_prevista
from tests.test_vault_open import _request
from tests.test_vault_open import ctx as ctx

_GUARDA_VIGENTE = provenance.range_problems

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
    assert out["omie_precio"]["dias"] == 343  # Enmienda 1: hasta el 2026-12-09
    assert out["omie_precio"]["dias_incompletos"] == 1  # día de cambio de hora incluido
    assert out["omie_precio"]["primer_incompleto"] == "2026-03-29"
    assert out["meteo_real__zaragoza"]["dias_incompletos"] == 1
    assert out["meteo_real__zaragoza"]["ultimo_completo"] == "2026-12-08"


def test_el_examen_termina_el_9_de_diciembre_y_no_lee_mas():
    zones = load_zones()
    e = caja_runner.examen(zones)
    assert (e.inicio, e.fin) == (date(2026, 1, 1), date(2026, 12, 9))
    assert zones.vault.fin == date(2026, 12, 13)  # la zona bloqueada no cambia
    assert caja._dias_caja(zones) == 343
    zona, limite = caja_runner.limite_tramo(zones, e.inicio, e.fin)
    assert zona == "caja" and limite == to_utc("2026-12-10 00:00+01:00")
    with pytest.raises(ValueError):
        caja_runner.limite_tramo(zones, e.inicio, date(2026, 12, 10))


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
    monkeypatch.setattr(caja, "huellas_apertura", lambda v, e, sal: {"semilla": {"sal": "s"}})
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


def _guarda_etiquetas(tmp_path):
    """La guarda de las etiquetas, cargada desde un archivo (``inspect.getsource`` funciona)."""
    mod_path = tmp_path / "guarda_etiquetas.py"
    cabecera = "from marea.protocol.zones import Zones\nfrom marea.timeutils import to_utc\n\n\n"
    mod_path.write_text(cabecera + caja_runner.GUARDA_ETIQUETAS_FUENTE, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("guarda_etiquetas", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.range_problems


def test_hashes_fijos_de_la_guarda():
    assert caja_runner.sha_fuente(caja_runner.GUARDA_ETIQUETAS_FUENTE) == (
        caja_runner.GUARDA_ETIQUETAS_SHA256
    )
    assert caja_runner.sha_fuente(caja_runner.ADAPTADOR_FUENTE) == caja_runner.ADAPTADOR_SHA256
    vigente = inspect.getsource(provenance.range_problems)
    assert caja_runner.sha_fuente(vigente) == caja_runner.GUARDA_VIGENTE_SHA256
    raiz = Path(caja_runner.__file__).resolve().parents[3]
    proc = subprocess.run(
        ["git", "-C", str(raiz), "show", "vivo-E7:src/marea/protocol/provenance.py"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        pytest.skip("sin la etiqueta vivo-E7 en este clon")
    src = proc.stdout.replace("\r\n", "\n")
    fuente = src[src.index("def range_problems(") : src.index("\n\n\ndef write_manifest")] + "\n"
    assert caja_runner.sha_fuente(fuente) == caja_runner.GUARDA_ETIQUETAS_SHA256


def test_adaptador_solo_con_la_guarda_conocida(tmp_path, monkeypatch):
    monkeypatch.setattr(provenance, "range_problems", _guarda_etiquetas(tmp_path))
    parches = caja_runner.permitir_entrenamiento_en_apertura()
    assert parches == [
        {
            "objetivo": "marea.protocol.provenance.range_problems",
            "original_sha256": caja_runner.GUARDA_ETIQUETAS_SHA256,
            "adaptador_sha256": caja_runner.ADAPTADOR_SHA256,
        }
    ]
    assert caja_runner.permitir_entrenamiento_en_apertura() == parches  # idempotente
    zones = load_zones()
    v = zones.vault
    dentro = (v.start_utc - pd.Timedelta(days=30), v.start_utc + pd.Timedelta(days=30))
    fuera = (v.end_utc - pd.Timedelta(days=3), v.end_utc + pd.Timedelta(days=1))
    assert provenance.range_problems(*dentro, zones, entrenamiento_vivo=True)  # sin apertura
    with _isolated_vault_access("prueba"):
        assert provenance.range_problems(*dentro, zones, entrenamiento_vivo=True) == []
        assert provenance.range_problems(*dentro, zones)  # manifiesto escrito: nunca
        assert provenance.range_problems(*fuera, zones, entrenamiento_vivo=True)


def test_guarda_desconocida_es_error(monkeypatch):
    monkeypatch.setattr(provenance, "range_problems", lambda *a, **k: [])
    with pytest.raises(RuntimeError, match="desconocida"):
        caja_runner.permitir_entrenamiento_en_apertura()


def test_guarda_vigente_no_necesita_parche():
    assert caja_runner.permitir_entrenamiento_en_apertura() == []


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


def _caja_completa(sintetica, monkeypatch):
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-pruebas")
    with _isolated_vault_access("prueba"):
        return _tramo(sintetica, date(2024, 3, 25), date(2024, 4, 3), "caja")


def test_caja_sintetica_completa(sintetica, monkeypatch, tmp_path):
    """Toda la caja sintética con la semilla caja, la guarda de las etiquetas y DST incluido."""
    monkeypatch.setattr(provenance, "range_problems", _guarda_etiquetas(tmp_path))
    out = _caja_completa(sintetica, monkeypatch)
    dias, r = out["dias"], out["resumen"]
    assert len(dias) == 10 and list(dias.columns) == ["dia", *caja_runner.LINEAS]
    assert not dias.isna().any().any()
    assert r["zona"] == "caja" and r["rol_cliente"] == "caja"
    assert r["parches"][0]["original_sha256"] == caja_runner.GUARDA_ETIQUETAS_SHA256
    assert r["ajustes_modelo"] > 0  # hubo reentrenamientos con días de la caja
    assert set(r["coste_total_con_liquidacion_eur"]) == set(caja_runner.LINEAS)
    caja.informe(dias)  # las cifras se calculan sin error

    # Equivalencia: el adaptador solo cambia el permiso de rango. Mismos costes (y, por tanto,
    # mismas previsiones y planes) que con la guarda vigente y que SIN ninguna guarda.
    monkeypatch.setattr(provenance, "range_problems", inspect.unwrap(_GUARDA_VIGENTE))
    vigente = _caja_completa(sintetica, monkeypatch)
    assert vigente["resumen"]["parches"] == []
    monkeypatch.setattr(provenance, "range_problems", lambda *a, **k: [])
    monkeypatch.setattr(caja_runner, "permitir_entrenamiento_en_apertura", lambda: [])
    sin_guarda = _caja_completa(sintetica, monkeypatch)
    for otro in (vigente, sin_guarda):
        pd.testing.assert_frame_equal(otro["dias"], dias)
        assert otro["resumen"]["respaldos"] == r["respaldos"]
        assert otro["resumen"]["ajustes_modelo"] == r["ajustes_modelo"]


def test_examen_recortado_no_depende_de_los_dias_posteriores(sintetica, monkeypatch):
    """Enmienda 1: con el fin dentro de la zona, quitar TODOS los datos posteriores al corte
    no cambia ningún coste, tampoco el del último día ni la liquidación final."""
    zones, f, perfil = sintetica
    monkeypatch.setattr(caja_runner, "FIN_EXAMEN", date(2024, 4, 1))
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-pruebas")
    corte = local_midnight_utc(date(2024, 4, 2))
    sin_futuro = {s: d[pd.to_datetime(d["ts_utc"], utc=True) < corte] for s, d in f.items()}
    assert any(len(sin_futuro[s]) < len(f[s]) for s in f)
    with _isolated_vault_access("prueba"):
        a = _tramo(sintetica, date(2024, 3, 25), date(2024, 4, 1), "caja")
        b = _tramo((zones, sin_futuro, perfil), date(2024, 3, 25), date(2024, 4, 1), "caja")
    assert len(a["dias"]) == 8
    pd.testing.assert_frame_equal(a["dias"], b["dias"])
    total = "coste_total_con_liquidacion_eur"
    assert a["resumen"][total] == b["resumen"][total]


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


# --- auditoría de fuentes (pasa/falla, sin cifras) -------------------------------------------

INI, FIN = local_midnight_utc(date(2026, 3, 1)), local_midnight_utc(date(2026, 3, 11))


def _prevision_prueba(root, *, rompe: str | None = None) -> None:
    """Previsión de PRUEBA en el almacén temporal (marzo de 2026, plazos 1-3)."""
    h = pd.date_range(INI - pd.Timedelta(days=3), FIN, freq="1h", inclusive="left")
    partes = []
    for n in (1, 2, 3):
        df = pd.DataFrame({"ts_utc": h, "plazo_dias": n})
        for c in caja.COLUMNAS_PREVISION[:-1]:
            df[c] = 1.0
        emision = (h + pd.Timedelta("1h")).floor("6h") - pd.Timedelta(days=n)
        df["available_at"] = emision + pd.Timedelta(hours=14)
        partes.append(df)
    df = pd.concat(partes, ignore_index=True)
    if rompe == "nan":
        df.loc[500, "temperature_2m"] = np.nan
    elif rompe == "inf":
        df.loc[500, "temperature_2m"] = -np.inf
    elif rompe == "tiempo":
        df.loc[500, "available_at"] = pd.NaT
    elif rompe == "rejilla":
        df.loc[500, "ts_utc"] += pd.Timedelta("7min")
    elif rompe == "tarde":
        df.loc[df["ts_utc"] == INI + pd.Timedelta(days=4, hours=10), "available_at"] += (
            pd.Timedelta(days=5)
        )
    elif rompe == "columna":
        df = df.drop(columns="wind_speed_100m")
    carpeta = root / "vault" / "meteo_prev__ecmwf_ifs025__zaragoza"
    carpeta.mkdir(parents=True)
    mes = df["ts_utc"].dt.tz_convert("Europe/Madrid").dt.strftime("%Y-%m")
    for m, sub in df.groupby(mes):
        sub.to_parquet(carpeta / f"{m}.parquet", index=False)


@pytest.mark.parametrize(
    ("rompe", "esperado"),
    [
        (None, []),
        ("nan", ["nulos o NaN en columnas requeridas"]),
        ("inf", ["valores ±inf en columnas requeridas"]),
        ("tiempo", ["nulos en ts_utc o available_at"]),
        ("tsnulo", ["nulos en ts_utc o available_at"]),
        ("rejilla", ["instantes fuera de la rejilla"]),
        ("tarde", ["no disponible a tiempo en el horizonte 1"]),
        ("columna", ["columnas requeridas ausentes"]),
    ],
)
def test_auditoria_de_previsiones(tmp_path, rompe, esperado):
    _prevision_prueba(tmp_path, rompe=None if rompe == "tsnulo" else rompe)
    if rompe == "tsnulo":  # un ts_utc nulo nunca cae en el rango: se mira antes del filtro
        mes = INI.tz_convert("Europe/Madrid").strftime("%Y-%m")
        f = tmp_path / "vault" / "meteo_prev__ecmwf_ifs025__zaragoza" / f"{mes}.parquet"
        df = pd.read_parquet(f)
        df.loc[5, "ts_utc"] = pd.NaT
        df.to_parquet(f, index=False)
    fallos = caja.auditar_serie(
        "meteo_prev__ecmwf_ifs025__zaragoza",
        60,
        inicio=INI,
        fin=FIN,
        historia=INI - pd.Timedelta(days=3),
        root=tmp_path,
    )
    if rompe in ("tarde", "rejilla", "tsnulo"):  # el instante movido o tardío afecta también al h2
        assert esperado[0] in fallos
    else:
        assert fallos == esperado
    assert not any(ch.isdigit() for f in fallos for ch in re.sub(r"horizonte \d", "", f))


def test_auditoria_de_precio_exige_cuartos_y_publicacion(tmp_path):
    q = pd.date_range(INI, FIN, freq="15min", inclusive="left")
    dia = pd.DatetimeIndex(q).tz_convert("Europe/Madrid").normalize()
    publicado = (dia - pd.Timedelta(days=1) + pd.Timedelta(hours=13)).tz_convert("UTC")
    df = pd.DataFrame(
        {"ts_utc": q, "available_at": publicado, "precio_es": 50.0, "resolucion_min": 15}
    )
    carpeta = tmp_path / "vault" / "omie_precio"
    carpeta.mkdir(parents=True)
    df.to_parquet(carpeta / "2026-03.parquet", index=False)
    kw = {"inicio": INI, "fin": FIN, "historia": INI, "root": tmp_path}
    assert caja.auditar_serie("omie_precio", 15, **kw) == []
    df.loc[10, "resolucion_min"] = 60
    df.loc[20, "available_at"] += pd.Timedelta(days=2)
    df.to_parquet(carpeta / "2026-03.parquet", index=False)
    assert caja.auditar_serie("omie_precio", 15, **kw) == [
        "resolución distinta de 15 min",
        "no disponible a tiempo en el horizonte 1",
    ]


def test_validar_perfil(tmp_path, sintetica):
    _, _, perfil = sintetica
    path = tmp_path / "perfil.parquet"
    perfil.to_parquet(path)
    assert caja.validar_perfil(path) == []
    perfil.drop(index=5).to_parquet(path)
    assert caja.validar_perfil(path) == [
        "perfil sin la rejilla completa (tipo de día x mes x cuarto)"
    ]
    roto = perfil.copy()
    roto.loc[3, "pu"] = np.nan
    roto.to_parquet(path)
    assert caja.validar_perfil(path) == ["perfil con valores no válidos"]
    assert caja.validar_perfil(tmp_path / "no-existe.parquet") == ["falta el perfil de consumo"]


def test_series_respaldo_e7():
    assert caja.series_respaldo(CFG) == {"meteo_prev__icon_eu__zaragoza"}
