"""Fase 1: almacén, conversión a 15 min, OMIE, meteo, FV, consumo y auditoría."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from marea import consumo
from marea.data import almacen, auditoria, paso
from marea.data import loader as L
from marea.data.ingest import omie
from marea.data.ingest import openmeteo as om
from marea.errors import ProtocolError, VaultLocked
from marea.fv import PlantaFV, potencia_fv
from tests.conftest import make_series

# --- almacén y zonas restringidas ------------------------------------------------------


@pytest.fixture
def store(tmp_path, zones):
    """Serie sintética que cruza Desarrollo, caja y puente."""
    root = tmp_path / "datos"
    almacen.write_series(
        "x", make_series("2025-12-29", "2026-12-16", freq="1h"), root=root, zones=zones
    )
    return root


def test_enrutado_por_zona(store):
    libres = sorted(p.stem for p in (store / "series" / "x").glob("*.parquet"))
    restringidos = sorted(p.stem for p in (store / "vault" / "x").glob("*.parquet"))
    assert libres == ["2025-12"]
    assert restringidos[0] == "2026-01" and restringidos[-1] == "2026-12"
    # Diciembre de 2026 contiene caja (hasta el 13) y puente (14-15): todo restringido.
    assert "2026-12" not in libres


def test_cargador_bloquea_caja_y_puente(store, zones):
    loader = L.almacen(store, zones)
    assert len(loader.get("x", "2025-12-30", "2026-01-01")) == 48
    with pytest.raises(VaultLocked):
        loader.get("x", "2026-03-01", "2026-03-02")
    with pytest.raises(VaultLocked, match="puente"):
        loader.get("x", "2026-12-14", "2026-12-15")
    with L._live_process_access("prueba"):
        assert len(loader.get("x", "2026-12-14", "2026-12-15")) == 24
        with pytest.raises(VaultLocked):  # el permiso del vivo no abre la caja
            loader.get("x", "2026-12-13", "2026-12-14")
    with L._isolated_vault_access("hash"):
        assert len(loader.get("x", "2026-03-01", "2026-03-02")) == 24


def test_backend_no_abre_la_caja_sin_permiso(store, monkeypatch):
    leidos = []
    original = pd.read_parquet

    def espia(path, *args, **kwargs):
        leidos.append(str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", espia)
    backend = L.StoreBackend(store)
    backend.read("x", pd.Timestamp("2025-12-01", tz="UTC"), pd.Timestamp("2027-01-01", tz="UTC"))
    assert leidos and not any("vault" in p for p in leidos)


def test_cobertura_de_la_caja_solo_lee_ts(store, zones, monkeypatch):
    columnas = []
    original = pd.read_parquet

    def espia(path, *args, **kwargs):
        columnas.append(kwargs.get("columns"))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", espia)
    cob = L.cobertura("x", "2026-03-28", "2026-04-01", root=store, zones=zones)
    assert all(c == ["ts_utc"] for c in columnas)
    assert cob["zona"].tolist() == ["caja"] * 4
    # 2026-03-29: día de 23 h.
    assert cob.set_index("dia").loc[date(2026, 3, 29), "instantes"] == 23
    assert cob.set_index("dia").loc[date(2026, 3, 29), "esperados_15min"] == 92


def test_upsert_manda_la_fila_nueva(tmp_path, zones):
    df = make_series("2024-05-01", "2024-05-02", freq="1h")
    almacen.write_series("y", df, root=tmp_path, zones=zones)
    df2 = df.assign(valor=df["valor"] + 100)
    almacen.write_series("y", df2.iloc[:5], root=tmp_path, zones=zones)
    out = L.almacen(tmp_path, zones).get("y", "2024-05-01T00:00Z", "2024-05-02T00:00Z")
    assert len(out) == 24
    assert out["valor"].iloc[0] == 100 and out["valor"].iloc[10] == 10


# --- conversión a 15 min -----------------------------------------------------------------


def test_a_paso_causal_y_conserva_energia():
    idx = pd.date_range("2024-03-30 23:00", periods=23, freq="1h", tz="UTC")  # 31/03: 23 h
    df = pd.DataFrame(
        {
            "ts_utc": idx,
            "available_at": idx - pd.Timedelta(hours=11),
            "precio": np.arange(23.0),
            "energia_kwh": np.full(23, 8.0),
            "resolucion_min": 60,
        }
    )
    q = paso.a_paso(df, intensivas=["precio"], extensivas=["energia_kwh"])
    assert len(q) == 92
    assert (q["ts_utc"].diff().dropna() == pd.Timedelta("15min")).all()
    assert q["energia_kwh"].sum() == pytest.approx(df["energia_kwh"].sum())
    # Cada cuarto hereda el precio y la disponibilidad de SU hora (nada de la siguiente).
    hora = q["ts_utc"].dt.floor("h")
    origen = df.set_index("ts_utc")
    assert (q["precio"].to_numpy() == origen.loc[hora, "precio"].to_numpy()).all()
    assert (q["available_at"].to_numpy() == origen.loc[hora, "available_at"].to_numpy()).all()
    coste_h = (df["precio"] * df["energia_kwh"]).sum()
    assert (q["precio"] * q["energia_kwh"]).sum() == pytest.approx(coste_h)
    assert (q["resolucion_min"] == 15).all()


def test_a_paso_deja_igual_lo_que_ya_es_de_15_min():
    df = make_series("2025-10-01", "2025-10-02").assign(resolucion_min=15)
    assert len(paso.a_paso(df)) == len(df)


# --- OMIE ----------------------------------------------------------------------------------


def _fichero(dia: date, n: int) -> str:
    filas = [f"{dia.year};{dia.month:02d};{dia.day:02d};{p};{p}.5;{p}.0;" for p in range(1, n + 1)]
    return "MARGINALPDBC;\n" + "\n".join(filas) + "\n*\n"


@pytest.mark.parametrize(
    ("dia", "n", "res"),
    [
        (date(2024, 3, 31), 23, 60),
        (date(2024, 10, 27), 25, 60),
        (date(2025, 6, 1), 24, 60),
        (date(2025, 10, 26), 100, 15),
        (date(2026, 3, 29), 92, 15),
    ],
)
def test_omie_dias_de_23_25_h(dia, n, res):
    df = omie.parse_marginalpdbc(_fichero(dia, n), expected_day=dia)
    assert len(df) == n and (df["resolucion_min"] == res).all()
    ini, fin = L.to_utc(dia), L.to_utc(date.fromordinal(dia.toordinal() + 1))
    assert df["ts_utc"].iloc[0] == ini
    assert df["ts_utc"].iloc[-1] + pd.Timedelta(minutes=res) == fin


def test_omie_disponible_a_las_13_de_d_menos_1():
    verano = omie.parse_marginalpdbc(_fichero(date(2025, 6, 1), 24))
    invierno = omie.parse_marginalpdbc(_fichero(date(2025, 1, 15), 24))
    assert (verano["available_at"] == pd.Timestamp("2025-05-31 11:00", tz="UTC")).all()
    assert (invierno["available_at"] == pd.Timestamp("2025-01-14 12:00", tz="UTC")).all()
    # Precio de España en la 6.ª columna, Portugal en la 5.ª.
    assert verano["precio_es"].iloc[0] == 1.0 and verano["precio_pt"].iloc[0] == 1.5


def test_omie_html_no_es_un_dia():
    with pytest.raises(omie.OmieNotPublishedError):
        omie.parse_marginalpdbc("<!DOCTYPE html><html>no</html>")


# --- meteo -----------------------------------------------------------------------------------


def _payload_prev(inicio: str, horas: int) -> dict:
    labels = pd.date_range(inicio, periods=horas, freq="1h", tz="UTC")
    hourly = {"time": [t.strftime("%Y-%m-%dT%H:%M") for t in labels]}
    for var in om.VARIABLES:
        for n in om.PLAZOS:
            hourly[f"{var}_previous_day{n}"] = [float(100 * n + i) for i in range(horas)]
    return {"hourly": hourly}


def test_previous_runs_emision_y_disponibilidad():
    df = om.parse_previous_runs(
        _payload_prev("2025-06-10 00:00", 48),
        "m",
        descargado_utc=pd.Timestamp("2030-01-01", tz="UTC"),
    )
    fila = df[
        (df["etiqueta_utc"] == pd.Timestamp("2025-06-10 13:00", tz="UTC")) & (df["plazo_dias"] == 2)
    ].iloc[0]
    assert fila["ts_utc"] == pd.Timestamp("2025-06-10 12:00", tz="UTC")
    assert fila["emision_utc"] == pd.Timestamp("2025-06-08 12:00", tz="UTC")
    assert fila["available_at"] == pd.Timestamp("2025-06-09 02:00", tz="UTC")


def test_meteo_en_el_corte_usa_plazo_2_salvo_la_primera_hora(tmp_path, zones):
    df = om.parse_previous_runs(
        _payload_prev("2025-06-09 00:00", 96),
        "m",
        descargado_utc=pd.Timestamp("2030-01-01", tz="UTC"),
    )
    almacen.write_series("p", df, key=("ts_utc", "plazo_dias"), root=tmp_path, zones=zones)
    dia = date(2025, 6, 11)
    corte = auditoria.corte_decision(dia)
    assert corte == pd.Timestamp("2025-06-10 12:00", tz="UTC")
    vista = L.almacen(tmp_path, zones).as_of(corte).get("p", dia, date(2025, 6, 12), latest=True)
    assert len(vista) == 24
    assert (vista["available_at"] <= corte).all()
    assert vista["plazo_dias"].iloc[0] == 1  # 00:00 local = 22:00 UTC de D-1
    assert set(vista["plazo_dias"].iloc[1:]) == {2}


# --- no fuga: recortar el futuro no cambia lo que se ve con as_of ------------------------


def _vista(root, zones, serie, corte, ini, fin, **kw):
    return L.almacen(root, zones).as_of(corte).get(serie, ini, fin, **kw)


def test_recortar_el_futuro_no_cambia_as_of(tmp_path, zones):
    corte = pd.Timestamp("2025-06-10 12:00", tz="UTC")  # 14:00 de Madrid
    ini, fin = date(2025, 6, 8), date(2025, 6, 14)
    lejos = pd.Timestamp("2030-01-01", tz="UTC")

    # OMIE nativo → 15 min.
    dias = [date(2025, 6, d) for d in range(8, 14)]
    precios = pd.concat([omie.parse_marginalpdbc(_fichero(d, 24)) for d in dias])
    # Meteo: la descarga completa frente a la que se habría hecho en el corte.
    payload = _payload_prev("2025-06-07 00:00", 24 * 7)
    pv = PlantaFV(lat=41.65, lon=-0.88, kwp=90, inversor_kw=80)

    def construir(root, hasta):
        p = precios[precios["available_at"] <= hasta]
        q = paso.a_paso(p, intensivas=["precio_es", "precio_pt"])
        almacen.write_series("precio15", q, root=root, zones=zones)
        m = om.parse_previous_runs(payload, "m", descargado_utc=min(hasta, lejos))
        almacen.write_series("prev", m, key=("ts_utc", "plazo_dias"), root=root, zones=zones)
        f = potencia_fv(m[m["plazo_dias"] == 2], pv)
        almacen.write_series("fv", f, root=root, zones=zones)
        c = consumo.generar_consumo(ini, fin, perfil=_perfil_plano())
        almacen.write_series("cons", c[c["available_at"] <= hasta], root=root, zones=zones)

    completo, recortado = tmp_path / "completo", tmp_path / "recortado"
    construir(completo, lejos)
    construir(recortado, corte)
    for serie, kw in (("precio15", {}), ("prev", {"latest": True}), ("fv", {}), ("cons", {})):
        a = _vista(completo, zones, serie, corte, ini, fin, **kw)
        b = _vista(recortado, zones, serie, corte, ini, fin, **kw)
        assert len(a) > 0, serie
        pd.testing.assert_frame_equal(
            a.drop(columns=["descargado_utc"], errors="ignore"),
            b.drop(columns=["descargado_utc"], errors="ignore"),
            check_dtype=False,
        )


# --- FV ----------------------------------------------------------------------------------------


def test_fv_noche_cero_mediodia_y_recorte():
    ts = pd.to_datetime(["2025-06-21 00:00", "2025-06-21 11:00"], utc=True)
    met = pd.DataFrame(
        {
            "ts_utc": ts,
            "shortwave_radiation": [0.0, 1000.0],
            "direct_normal_irradiance": [0.0, 900.0],
            "diffuse_radiation": [0.0, 100.0],
            "temperature_2m": [20.0, 25.0],
            "wind_speed_10m": [5.0, 5.0],
        }
    )
    libre = potencia_fv(met, PlantaFV(lat=41.65, lon=-0.88, kwp=90))
    assert libre["potencia_kw"].iloc[0] == 0.0
    assert 60 < libre["potencia_kw"].iloc[1] < 90
    recortada = potencia_fv(met, PlantaFV(lat=41.65, lon=-0.88, kwp=90, inversor_kw=50))
    assert recortada["potencia_kw"].iloc[1] == 50


# --- consumo -------------------------------------------------------------------------------------


def _perfil_plano() -> pd.DataFrame:
    idx = pd.MultiIndex.from_product(
        [consumo.TIPOS_DIA, range(1, 13), range(96)], names=["tipo_dia", "mes", "cuarto"]
    )
    pu = np.where(idx.get_level_values("tipo_dia") == "laborable", 1.2, 0.6)
    return pd.DataFrame({"pu": pu}, index=idx).reset_index()


def test_consumo_determinista_por_dia_y_dias_de_23_25_h():
    perfil = _perfil_plano()
    largo = consumo.generar_consumo("2025-10-20", "2025-11-03", perfil=perfil)
    corto = consumo.generar_consumo("2025-10-25", "2025-10-28", perfil=perfil)
    m = corto.merge(largo, on="ts_utc", suffixes=("_c", "_l"))
    assert len(m) == len(corto)
    np.testing.assert_allclose(m["consumo_pu_c"], m["consumo_pu_l"])
    dia = largo["ts_utc"].dt.tz_convert("Europe/Madrid").dt.date
    assert (dia == date(2025, 10, 26)).sum() == 100
    assert (largo["available_at"] == largo["ts_utc"] + pd.Timedelta("15min")).all()
    # Calendario español: domingo y festivo (1 de noviembre de 2025, sábado) con menos carga.
    media = largo.groupby(dia)["consumo_pu"].mean()
    assert media[date(2025, 10, 26)] < media[date(2025, 10, 27)]


def test_semillas_de_caja_y_vivo_vedadas_en_desarrollo(monkeypatch):
    perfil = _perfil_plano()
    for rol in ("caja", "vivo"):
        with pytest.raises(ProtocolError):
            consumo.generar_consumo("2026-02-01", "2026-02-02", semilla=rol, perfil=perfil)
    monkeypatch.delenv("MAREA_SEMILLA_SECRETA", raising=False)
    with L._isolated_vault_access("h"), pytest.raises(ProtocolError, match="SECRETA"):
        consumo.generar_consumo("2026-02-01", "2026-02-02", semilla="caja", perfil=perfil)
    monkeypatch.setenv("MAREA_SEMILLA_SECRETA", "secreto-de-prueba")
    with L._isolated_vault_access("h"):
        caja = consumo.generar_consumo("2026-02-01", "2026-02-02", semilla="caja", perfil=perfil)
    dev = consumo.generar_consumo("2026-02-01", "2026-02-02", semilla="dev", perfil=perfil)
    assert not np.allclose(caja["consumo_pu"], dev["consumo_pu"])


# --- auditoría ----------------------------------------------------------------------------------


def test_la_auditoria_no_lee_valores_de_la_caja(tmp_path, zones, monkeypatch):
    root = tmp_path / "datos"
    dias = [date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 1), date(2026, 6, 1)]
    precios = pd.concat([omie.parse_marginalpdbc(_fichero(d, 24)) for d in dias])
    almacen.write_series(omie.SERIE, precios, root=root, zones=zones)
    prev = om.parse_previous_runs(
        _payload_prev("2025-12-28 00:00", 24 * 10),
        om.MODELO_PRINCIPAL,
        descargado_utc=pd.Timestamp("2030-01-01", tz="UTC"),
    )
    almacen.write_series(
        om.serie_prev(om.MODELO_PRINCIPAL, "zaragoza"),
        prev,
        key=("ts_utc", "plazo_dias"),
        root=root,
        zones=zones,
    )
    assert any((root / "vault").rglob("*.parquet"))

    lecturas = []
    original = pd.read_parquet

    def espia(path, *args, **kwargs):
        lecturas.append((str(path), kwargs.get("columns")))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", espia)
    destino = auditoria.escribir_informe(
        root, zones, tmp_path / "informe.md", contrastar_corridas=False
    )
    en_caja = [(p, c) for p, c in lecturas if "vault" in p]
    assert en_caja, "la auditoría debe dar cobertura de la caja"
    assert all(c == ["ts_utc"] for _, c in en_caja)
    texto = destino.read_text(encoding="utf-8")
    assert "| omie_precio | caja |" in texto
