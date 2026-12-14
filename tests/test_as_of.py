import pandas as pd

from marea.data.loader import DataLoader, MemoryBackend


def _forecasts():
    """Dos emisiones para las mismas horas: D-2 a las 10:00 y D-1 a las 12:00 UTC."""
    target = pd.date_range("2025-06-10", periods=24, freq="h", tz="UTC")
    early = pd.DataFrame(
        {"ts_utc": target, "available_at": pd.Timestamp("2025-06-08 10:00", tz="UTC"), "valor": 1.0}
    )
    late = pd.DataFrame(
        {"ts_utc": target, "available_at": pd.Timestamp("2025-06-09 12:00", tz="UTC"), "valor": 2.0}
    )
    return pd.concat([early, late], ignore_index=True)


def test_as_of_nunca_devuelve_futuro(zones):
    loader = DataLoader(MemoryBackend({"meteo": _forecasts()}), zones)
    corte = pd.Timestamp("2025-06-09 12:00", tz="Europe/Madrid")  # 10:00 UTC
    df = loader.as_of(corte).get("meteo", "2025-06-10", "2025-06-11")
    assert (df["available_at"] <= corte).all()
    assert set(df["valor"]) == {1.0}


def test_as_of_incluye_el_instante_exacto_y_latest(zones):
    loader = DataLoader(MemoryBackend({"meteo": _forecasts()}), zones)
    view = loader.as_of("2025-06-09T12:00Z")
    todas = view.get("meteo", "2025-06-10", "2025-06-11")
    assert len(todas) == 2 * 22  # 22 horas UTC caen en el 10/06 local
    ultima = view.get("meteo", "2025-06-10", "2025-06-11", latest=True)
    assert len(ultima) == 22 and set(ultima["valor"]) == {2.0}


def test_as_of_encadenado_usa_el_corte_mas_restrictivo(zones):
    loader = DataLoader(MemoryBackend({"meteo": _forecasts()}), zones)
    view = loader.as_of("2025-06-08T11:00Z").as_of("2025-06-30T00:00Z")
    assert set(view.get("meteo", "2025-06-10", "2025-06-11")["valor"]) == {1.0}


def test_borrar_el_futuro_no_cambia_lo_visible(zones):
    full = _forecasts()
    corte = pd.Timestamp("2025-06-08 12:00", tz="UTC")
    a = (
        DataLoader(MemoryBackend({"m": full}), zones)
        .as_of(corte)
        .get("m", "2025-06-10", "2025-06-11")
    )
    sin_futuro = full[full["available_at"] <= corte]
    b = (
        DataLoader(MemoryBackend({"m": sin_futuro}), zones)
        .as_of(corte)
        .get("m", "2025-06-10", "2025-06-11")
    )
    pd.testing.assert_frame_equal(a, b)
