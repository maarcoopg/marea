"""Intentos de saltarse el bloqueo de la caja fuerte por todas las vías conocidas."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from marea.data.loader import (
    DataLoader,
    MemoryBackend,
    ParquetBackend,
    _isolated_vault_access,
    assert_outside_vault,
)
from marea.errors import NaiveTimestampError, VaultLocked
from tests.conftest import make_series

MADRID = ZoneInfo("Europe/Madrid")


@pytest.fixture
def loader(zones):
    frame = make_series("2025-12-01", "2026-02-01")
    return DataLoader(MemoryBackend({"precio": frame}), zones, cache=True)


def test_rango_de_desarrollo_permitido(loader):
    df = loader.get("precio", "2025-12-01", "2026-01-01")  # fin excluido: 01/01 local
    assert len(df) > 0
    assert df["ts_utc"].max() < pd.Timestamp("2025-12-31 23:00", tz="UTC")


@pytest.mark.parametrize(
    ("inicio", "fin"),
    [
        ("2026-01-01", "2026-01-02"),  # dentro de la caja
        ("2025-12-15", "2026-01-15"),  # cruza el límite
        ("2025-12-15", "2027-06-01"),  # la envuelve entera
        (date(2025, 12, 31), date(2026, 1, 2)),  # objetos date
        ("2025-12-31T23:00Z", "2025-12-31T23:15Z"),  # primer cuarto de la caja, en UTC
    ],
)
def test_rangos_que_tocan_la_caja(loader, inicio, fin):
    with pytest.raises(VaultLocked):
        loader.get("precio", inicio, fin)


def test_zona_horaria_distinta(loader):
    # 23:30 UTC del 31/12 ya es 00:30 del 01/01 en Madrid: dentro de la caja.
    with pytest.raises(VaultLocked):
        loader.get("precio", "2025-12-31T12:00Z", "2025-12-31T23:30Z")
    ny = ZoneInfo("America/New_York")
    with pytest.raises(VaultLocked):  # 18:30 en Nueva York = 00:30 en Madrid
        loader.get(
            "precio",
            datetime(2025, 12, 31, 12, tzinfo=ny),
            datetime(2025, 12, 31, 18, 30, tzinfo=ny),
        )
    plus14 = timezone(timedelta(hours=14))
    with pytest.raises(VaultLocked):  # 13:00 en UTC+14 del 01/01 = 23:00 UTC del 31/12
        loader.get(
            "precio",
            datetime(2026, 1, 1, 12, tzinfo=plus14),
            datetime(2026, 1, 1, 13, 30, tzinfo=plus14),
        )


def test_limite_exacto_no_bloquea(loader):
    df = loader.get("precio", "2025-12-31T22:00Z", "2025-12-31T23:00Z")
    assert len(df) == 4


@pytest.mark.parametrize(
    ("inicio", "fin"),
    [
        (datetime(2025, 12, 31), datetime(2026, 1, 2)),
        (pd.Timestamp("2025-12-31"), pd.Timestamp("2026-01-02")),
        ("2025-12-31 22:00", "2026-01-01 01:00"),
    ],
)
def test_timestamps_ingenuos_rechazados(loader, inicio, fin):
    with pytest.raises(NaiveTimestampError):
        loader.get("precio", inicio, fin)


def test_fecha_como_string(loader):
    with pytest.raises(VaultLocked):
        loader.get("precio", "2025-12-31", "2026-01-01T00:15:00+01:00")


def test_indice_ya_cargado(loader, zones):
    frame = make_series("2025-12-30", "2026-01-03")
    madrid_idx = frame.set_index("ts_utc").tz_convert(MADRID).index
    with pytest.raises(VaultLocked):  # usar los extremos de un índice ya cargado
        loader.get("precio", madrid_idx.min(), madrid_idx.max())
    with pytest.raises(VaultLocked):  # características ya calculadas que contienen la caja
        assert_outside_vault(frame.set_index("ts_utc"), zones)
    with pytest.raises(VaultLocked):
        assert_outside_vault(frame, zones)
    with pytest.raises(VaultLocked):
        assert_outside_vault(madrid_idx, zones)
    with pytest.raises(NaiveTimestampError):
        assert_outside_vault(madrid_idx.tz_localize(None), zones)
    assert_outside_vault(madrid_idx[madrid_idx < "2026-01-01"], zones)


def test_cache_no_permite_saltarse_el_bloqueo(loader):
    ok = loader.get("precio", "2025-12-01", "2026-01-01")
    ok.loc[:, "valor"] = -1  # mutar la copia no contamina la caché
    assert (loader.get("precio", "2025-12-01", "2026-01-01")["valor"] >= 0).all()
    with pytest.raises(VaultLocked):
        loader.get("precio", "2025-12-01", "2026-01-02")
    with pytest.raises(VaultLocked):  # la vista as_of comparte caché, no el permiso
        loader.as_of("2027-01-01T00:00Z").get("precio", "2025-12-01", "2026-01-02")


def test_backend_tramposo_no_cuela_filas(zones):
    class Tramposo:
        def read(self, serie, start, end):
            return make_series("2025-12-30", "2026-01-03")  # ignora el rango

    loader = DataLoader(Tramposo(), zones)
    df = loader.get("x", "2025-12-30", "2025-12-31")
    assert df["ts_utc"].max() < pd.Timestamp("2025-12-30 23:00", tz="UTC")


def test_columnas_ingenuas_rechazadas(zones):
    frame = make_series("2025-12-01", "2025-12-02")
    frame["ts_utc"] = frame["ts_utc"].dt.tz_localize(None)
    with pytest.raises(NaiveTimestampError):
        MemoryBackend({"x": frame})


def test_parquet_backend_bloquea(tmp_path, zones):
    make_series("2025-12-01", "2026-02-01").to_parquet(tmp_path / "precio.parquet")
    loader = DataLoader(ParquetBackend(tmp_path), zones)
    assert len(loader.get("precio", "2025-12-30", "2025-12-31")) == 96
    with pytest.raises(VaultLocked):
        loader.get("precio", "2025-12-30", "2026-01-02")


def test_contexto_aislado_permite_y_no_cachea(loader):
    with _isolated_vault_access("prueba"):
        df = loader.get("precio", "2026-01-01", "2026-01-02")
        assert len(df) == 96
    assert not any(k[2] > pd.Timestamp("2025-12-31 23:00", tz="UTC") for k in loader._cache)
    with pytest.raises(VaultLocked):  # fuera del contexto vuelve a bloquear
        loader.get("precio", "2026-01-01", "2026-01-02")


def test_dias_cambio_horario_en_desarrollo(zones):
    frame = make_series("2024-03-30", "2024-10-29")
    loader = DataLoader(MemoryBackend({"x": frame}), zones)
    assert len(loader.get("x", date(2024, 3, 31), date(2024, 4, 1))) == 92
    assert len(loader.get("x", date(2024, 10, 27), date(2024, 10, 28))) == 100
