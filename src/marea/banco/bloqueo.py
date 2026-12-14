"""Hash y bloqueo del banco congelado (PROTOCOLO §0.3).

El hash cubre todos los ``*.yaml`` del directorio de la versión (nombre + contenido con
finales de línea normalizados, en orden alfabético). ``lock`` escribe ``banco.lock`` y ya
no se sobrescribe: cambiar el banco = nueva versión con su entrada en el registro.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from marea.errors import BancoLockMismatch, ProtocolError
from marea.timeutils import iso_utc, now_utc

BANCO_DIR = Path(__file__).resolve().parent / "v1"
LOCK_NAME = "banco.lock"


def archivos(directorio: Path | None = None) -> list[Path]:
    directorio = Path(directorio) if directorio is not None else BANCO_DIR
    return sorted(directorio.glob("*.yaml"))


def _contenido(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def hash_banco(directorio: Path | None = None) -> str:
    """SHA-256 del banco: nombre y contenido de cada YAML, en orden alfabético."""
    h = hashlib.sha256()
    for path in archivos(directorio):
        h.update(path.name.encode() + b"\0" + _contenido(path) + b"\0")
    return h.hexdigest()


def lock(directorio: Path | None = None, *, version: str, now=None) -> dict:
    directorio = Path(directorio) if directorio is not None else BANCO_DIR
    target = directorio / LOCK_NAME
    if target.exists():
        raise ProtocolError(
            f"El banco ya está bloqueado ({target}). Cambiarlo exige una versión nueva "
            "con su entrada en el registro y deja obsoletas las comparaciones anteriores."
        )
    data = {
        "version": version,
        "sha256": hash_banco(directorio),
        "archivos": {
            p.name: hashlib.sha256(_contenido(p)).hexdigest() for p in archivos(directorio)
        },
        "bloqueado_utc": iso_utc(now if now is not None else now_utc()),
    }
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def verify_lock(directorio: Path | None = None) -> str | None:
    """Hash bloqueado si coincide; ``None`` si aún no hay bloqueo; error si ha cambiado."""
    directorio = Path(directorio) if directorio is not None else BANCO_DIR
    target = directorio / LOCK_NAME
    if not target.exists():
        return None
    data = json.loads(target.read_text(encoding="utf-8"))
    actual = hash_banco(directorio)
    if actual != data["sha256"]:
        cambiados = [
            p.name
            for p in archivos(directorio)
            if data["archivos"].get(p.name) != hashlib.sha256(_contenido(p)).hexdigest()
        ]
        raise BancoLockMismatch(
            f"El banco ha cambiado desde el bloqueo (esperado {data['sha256'][:12]}, actual "
            f"{actual[:12]}; archivos: {cambiados or 'añadidos/eliminados'})"
        )
    return data["sha256"]
