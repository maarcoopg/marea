import json

import pandas as pd
import pytest

from marea.errors import ProtocolError, ZonesLockMismatch
from marea.protocol import zones as zmod


def test_zonas_del_protocolo_v2(zones):
    assert set(zones.zonas) == {"pre_entrenamiento", "desarrollo", "caja", "puente", "vivo"}
    assert set(zones.subzonas) == {"dev_a", "dev_b"}
    caja = zones.vault
    assert caja.nombre == "caja"
    # 2026-01-01 00:00 Madrid (UTC+1) = 2025-12-31 23:00 UTC; fin excluido 2026-12-14 local.
    assert caja.start_utc == pd.Timestamp("2025-12-31 23:00", tz="UTC")
    assert caja.end_utc == pd.Timestamp("2026-12-13 23:00", tz="UTC")
    puente = zones.zonas["puente"]
    assert puente.acceso == "solo_vivo"
    assert puente.start_utc == caja.end_utc
    assert [z.nombre for z in zones.restricted] == ["caja", "puente"]
    assert zones.zonas["vivo"].end_utc is None
    assert zones.zonas["vivo"].start_utc == pd.Timestamp("2027-01-03 23:00", tz="UTC")


def test_zone_of(zones):
    assert zones.zone_of(pd.Timestamp("2025-12-31 22:59", tz="UTC")) == "desarrollo"
    assert zones.zone_of(pd.Timestamp("2025-12-31 23:00", tz="UTC")) == "caja"
    assert zones.zone_of(pd.Timestamp("2026-12-13 23:00", tz="UTC")) == "puente"
    assert zones.zone_of(pd.Timestamp("2027-01-03 22:59", tz="UTC")) == "puente"
    assert zones.zone_of(pd.Timestamp("2030-01-01", tz="UTC")) == "vivo"


def test_lock_y_verify(repo):
    path = repo / "config" / "zones.yaml"
    assert zmod.verify_lock(path) is None
    data = zmod.lock(path)
    assert zmod.verify_lock(path) == data["sha256"]
    lock = json.loads((repo / "config" / "zones.lock").read_text(encoding="utf-8"))
    assert lock["sha256"] == data["sha256"]
    with pytest.raises(ProtocolError):  # no se re-bloquea
        zmod.lock(path)
    path.write_text(path.read_text(encoding="utf-8").replace("2026-12-13", "2026-12-12"))
    with pytest.raises(ZonesLockMismatch):
        zmod.verify_lock(path)


def test_hash_estable_con_finales_crlf(tmp_path, repo):
    path = repo / "config" / "zones.yaml"
    crlf = tmp_path / "zones.yaml"
    crlf.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert zmod.file_hash(crlf) == zmod.file_hash(path)


def test_validacion_zonas_solapadas(repo):
    path = repo / "config" / "zones.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("fin: 2023-12-31", "fin: 2024-02-01"),
        encoding="utf-8",
    )
    with pytest.raises(ProtocolError):
        zmod.load_zones(path)
