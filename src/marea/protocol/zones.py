"""Zonas de datos del protocolo y su bloqueo por hash.

``zones.yaml`` define las zonas en días locales (Europe/Madrid). Aquí se convierten
a intervalos semiabiertos en UTC. ``lock`` escribe ``zones.lock`` con el hash del
YAML; a partir de ahí ``verify_lock`` (y la CI) rechazan cualquier cambio.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

from marea.config import TZ_LOCAL_NAME
from marea.errors import ProtocolError, ZonesLockMismatch
from marea.timeutils import iso_utc, local_midnight_utc, now_utc

ZONES_PATH: Path = Path(__file__).with_name("zones.yaml")
ACCESOS = ("libre", "bloqueada", "solo_vivo", "vivo")
# Zonas vedadas al desarrollo: la caja (solo apertura registrada) y el puente (solo el
# proceso en vivo). Sus datos se guardan aparte y el cargador los bloquea.
ACCESOS_RESTRINGIDOS = ("bloqueada", "solo_vivo")


@dataclass(frozen=True)
class Zone:
    nombre: str
    inicio: date
    fin: date | None  # incluido; None = abierta hacia el futuro
    acceso: str
    padre: str | None = None

    @property
    def start_utc(self) -> pd.Timestamp:
        return local_midnight_utc(self.inicio)

    @property
    def end_utc(self) -> pd.Timestamp | None:
        """Fin excluido: medianoche local del día siguiente a ``fin``."""
        if self.fin is None:
            return None
        return local_midnight_utc(date.fromordinal(self.fin.toordinal() + 1))

    def overlaps(self, start: pd.Timestamp, end: pd.Timestamp) -> bool:
        """¿Toca el intervalo semiabierto [start, end) a esta zona?"""
        zone_end = self.end_utc
        return end > self.start_utc and (zone_end is None or start < zone_end)

    def contains(self, ts: pd.Timestamp) -> bool:
        zone_end = self.end_utc
        return ts >= self.start_utc and (zone_end is None or ts < zone_end)


@dataclass(frozen=True)
class Zones:
    version: str
    zonas: dict[str, Zone]
    subzonas: dict[str, Zone] = field(default_factory=dict)

    @property
    def vault(self) -> Zone:
        return next(z for z in self.zonas.values() if z.acceso == "bloqueada")

    def overlaps_vault(self, start: pd.Timestamp, end: pd.Timestamp) -> bool:
        return self.vault.overlaps(start, end)

    @property
    def restricted(self) -> list[Zone]:
        """Zonas vedadas al desarrollo (caja y puente)."""
        return [z for z in self.zonas.values() if z.acceso in ACCESOS_RESTRINGIDOS]

    def is_restricted(self, ts: pd.Timestamp) -> bool:
        return any(z.contains(ts) for z in self.restricted)

    def zone_of(self, ts: pd.Timestamp) -> str | None:
        for zone in self.zonas.values():
            if zone.contains(ts):
                return zone.nombre
        return None


def _as_date(value: object, where: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ProtocolError(f"Fecha no válida en {where}: {value!r}")


def _parse_zone(nombre: str, raw: dict, padre: Zone | None) -> Zone:
    inicio = _as_date(raw.get("inicio"), nombre)
    fin_raw = raw.get("fin")
    fin = None if fin_raw is None else _as_date(fin_raw, nombre)
    acceso = raw.get("acceso", padre.acceso if padre else None)
    if acceso not in ACCESOS:
        raise ProtocolError(f"Zona {nombre}: acceso {acceso!r} no válido ({ACCESOS})")
    if fin is not None and fin < inicio:
        raise ProtocolError(f"Zona {nombre}: fin anterior al inicio")
    return Zone(nombre, inicio, fin, acceso, padre.nombre if padre else None)


def load_zones(path: Path | None = None) -> Zones:
    """Lee y valida el archivo de zonas."""
    path = path or ZONES_PATH
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw.get("zona_horaria") != TZ_LOCAL_NAME:
        raise ProtocolError(f"Las zonas deben definirse en {TZ_LOCAL_NAME}")
    zonas: dict[str, Zone] = {}
    subzonas: dict[str, Zone] = {}
    for nombre, cuerpo in raw["zonas"].items():
        zone = _parse_zone(nombre, cuerpo, None)
        zonas[nombre] = zone
        for sub_nombre, sub_cuerpo in (cuerpo.get("subzonas") or {}).items():
            sub = _parse_zone(sub_nombre, sub_cuerpo, zone)
            if sub.inicio < zone.inicio or (
                zone.fin is not None and (sub.fin is None or sub.fin > zone.fin)
            ):
                raise ProtocolError(f"Subzona {sub_nombre} fuera de {nombre}")
            subzonas[sub_nombre] = sub
    ordered = sorted(zonas.values(), key=lambda z: z.inicio)
    for prev, nxt in itertools.pairwise(ordered):
        if prev.fin is None or prev.fin >= nxt.inicio:
            raise ProtocolError(f"Zonas solapadas: {prev.nombre} y {nxt.nombre}")
    if sum(z.acceso == "bloqueada" for z in zonas.values()) != 1:
        raise ProtocolError("Debe haber exactamente una zona bloqueada (la caja)")
    return Zones(str(raw.get("version", "")), zonas, subzonas)


# --- Bloqueo por hash ---------------------------------------------------------


def lock_path_for(zones_path: Path) -> Path:
    return zones_path.with_suffix(".lock")


def file_hash(path: Path) -> str:
    """SHA-256 del archivo con finales de línea normalizados (estable entre SO)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def lock(zones_path: Path | None = None, *, now: pd.Timestamp | None = None) -> dict:
    """Escribe ``zones.lock`` con el hash del YAML. No sobrescribe un bloqueo existente."""
    zones_path = zones_path or ZONES_PATH
    zones = load_zones(zones_path)  # no se bloquea un archivo inválido
    target = lock_path_for(zones_path)
    if target.exists():
        raise ProtocolError(
            f"Las zonas ya están bloqueadas ({target.name}). Cambiarlas exige una entrada "
            "explícita en el registro y deja obsoletas las comparaciones anteriores."
        )
    data = {
        "archivo": zones_path.name,
        "version": zones.version,
        "sha256": file_hash(zones_path),
        "bloqueado_utc": iso_utc(now if now is not None else now_utc()),
    }
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def verify_lock(zones_path: Path | None = None) -> str | None:
    """Devuelve el hash bloqueado si coincide, ``None`` si aún no hay bloqueo.

    Lanza ``ZonesLockMismatch`` si el YAML ha cambiado desde el bloqueo.
    """
    zones_path = zones_path or ZONES_PATH
    target = lock_path_for(zones_path)
    if not target.exists():
        return None
    locked = json.loads(target.read_text(encoding="utf-8"))["sha256"]
    actual = file_hash(zones_path)
    if actual != locked:
        raise ZonesLockMismatch(
            f"{zones_path.name} ha cambiado desde el bloqueo (esperado {locked[:12]}, "
            f"actual {actual[:12]})"
        )
    return locked
