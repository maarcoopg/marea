"""Manifiestos de procedencia de artefactos ajustados.

Todo artefacto ajustado (modelo, escalador, umbral...) lleva al lado un
``<artefacto>.manifest.json`` con el rango de datos usado [inicio, fin) en UTC, el
hash de las entradas, el hash del propio artefacto y el commit del código.
``check_tree`` (y la CI) rechaza cualquier manifiesto cuyo rango toque la caja.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from marea.errors import VaultLocked
from marea.protocol import gitutil
from marea.protocol.zones import Zones, load_zones
from marea.timeutils import iso_utc, now_utc, to_utc

SUFFIX = ".manifest.json"
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "_interno"}


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_inputs(paths: Iterable[Path]) -> str:
    """Hash conjunto de varios archivos de entrada (independiente del orden)."""
    h = hashlib.sha256()
    for path in sorted(Path(p) for p in paths):
        h.update(f"{path.name}:{file_sha256(path)}\n".encode())
    return h.hexdigest()


def hash_frame(df: pd.DataFrame) -> str:
    """Hash estable del contenido de una tabla (valores, índice y columnas)."""
    h = hashlib.sha256()
    h.update("|".join(map(str, df.columns)).encode("utf-8"))
    h.update(pd.util.hash_pandas_object(df, index=True).to_numpy().tobytes())
    return h.hexdigest()


def manifest_path(artefacto: Path) -> Path:
    artefacto = Path(artefacto)
    return artefacto.with_name(artefacto.name + SUFFIX)


def range_problems(
    inicio: object, fin: object, zones: Zones, *, entrenamiento_vivo: bool = False
) -> list[str]:
    """Problemas del rango de un artefacto. ``entrenamiento_vivo``: un modelo ajustado EN
    MEMORIA por el proceso en vivo puede usar la caja si el permiso ``vivo_entrenamiento``
    está activo (nunca un manifiesto escrito: ``write_manifest`` sigue siendo estricto).

    Igual dentro de una apertura registrada de la caja (evaluador ``caja_v1``): el walk-forward
    entrena en memoria con días de la caja anteriores a tau, nunca más allá del fin de la caja.
    """
    from marea.data.loader import live_training_granted, vault_access_granted

    try:
        start, end = to_utc(inicio), to_utc(fin)
    except Exception as exc:
        return [f"rango no válido: {exc}"]
    if end <= start:
        return [f"rango vacío o invertido: [{start}, {end})"]
    if not zones.overlaps_vault(start, end) or (entrenamiento_vivo and live_training_granted()):
        return []
    if entrenamiento_vivo and vault_access_granted():
        if end > zones.vault.end_utc:
            return [f"el rango [{start}, {end}) pasa del fin de la caja"]
        return []
    return [f"el rango [{start}, {end}) toca la caja fuerte"]


def write_manifest(
    artefacto: Path,
    *,
    inicio: object,
    fin: object,
    hash_entradas: str,
    repo: Path,
    motivo: str = "",
    zones: Zones | None = None,
    extra: dict | None = None,
) -> Path:
    """Escribe el manifiesto de ``artefacto``. Se niega si el rango toca la caja."""
    zones = zones or load_zones()
    problems = range_problems(inicio, fin, zones)
    if problems:
        raise VaultLocked(f"{Path(artefacto).name}: {'; '.join(problems)}")
    commit = gitutil.head_commit(repo) if gitutil.is_repo(repo) else None
    data = {
        "artefacto": Path(artefacto).name,
        "artefacto_sha256": file_sha256(artefacto),
        "rango_datos": {"inicio_utc": iso_utc(to_utc(inicio)), "fin_utc": iso_utc(to_utc(fin))},
        "hash_entradas": hash_entradas,
        "commit": commit,
        "arbol_limpio": commit is not None and gitutil.is_clean(repo),
        "zonas_version": zones.version,
        "motivo": motivo,
        "creado_utc": iso_utc(now_utc()),
        **({"extra": extra} if extra else {}),
    }
    path = manifest_path(artefacto)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def check_manifest(path: Path, zones: Zones | None = None) -> list[str]:
    zones = zones or load_zones()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rango = data["rango_datos"]
    except (OSError, ValueError, KeyError) as exc:
        return [f"manifiesto ilegible: {exc}"]
    problems = range_problems(rango.get("inicio_utc"), rango.get("fin_utc"), zones)
    for key in ("hash_entradas", "artefacto_sha256"):
        if not data.get(key):
            problems.append(f"falta {key}")
    artefacto = Path(path).with_name(data.get("artefacto", ""))
    if artefacto.is_file() and file_sha256(artefacto) != data.get("artefacto_sha256"):
        problems.append("el artefacto no coincide con su hash")
    return problems


def find_manifests(root: Path) -> list[Path]:
    out = []
    for path in Path(root).rglob(f"*{SUFFIX}"):
        if not _SKIP_DIRS.intersection(path.relative_to(root).parts):
            out.append(path)
    return sorted(out)


def check_tree(root: Path, zones: Zones | None = None) -> dict[Path, list[str]]:
    """Problemas por manifiesto bajo ``root`` (solo los que tienen alguno)."""
    zones = zones or load_zones()
    report = {p: check_manifest(p, zones) for p in find_manifests(root)}
    return {p: probs for p, probs in report.items() if probs}
