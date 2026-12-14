"""Escritura del almacén Parquet particionado por mes (solo la usa la ingesta).

Cada fila se guarda según su ``ts_utc``:

- zonas libres (pre-entrenamiento, desarrollo, vivo) → ``<datos>/series/<serie>/``;
- zonas restringidas (caja y puente) → ``<datos>/vault/<serie>/``.

Las particiones son meses locales de Madrid (``AAAA-MM.parquet``), así que los límites
de zona (días locales) nunca parten un archivo entre las dos carpetas por error: el
enrutado se hace fila a fila y cada carpeta tiene su propio archivo del mes.

La lectura NO está aquí: todo se lee con ``marea.data.loader`` (``almacen()`` y
``cobertura()``).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from marea.config import DATA_ROOT, TZ_LOCAL
from marea.data.loader import LIBRE_DIR, REQUIRED_COLUMNS, RESTRINGIDO_DIR
from marea.errors import NaiveTimestampError
from marea.protocol.zones import Zones, load_zones


def _validate(df: pd.DataFrame, serie: str) -> pd.DataFrame:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Serie {serie}: faltan columnas {missing}")
    out = df.copy()
    for col in REQUIRED_COLUMNS:
        values = pd.to_datetime(out[col])
        if values.dt.tz is None:
            raise NaiveTimestampError(f"Serie {serie}: {col} sin zona horaria")
        out[col] = values.dt.tz_convert("UTC").dt.as_unit("ns")
    if out[list(REQUIRED_COLUMNS)].isna().any().any():
        raise ValueError(f"Serie {serie}: ts_utc/available_at con vacíos")
    return out


def write_series(
    serie: str,
    df: pd.DataFrame,
    *,
    key: Sequence[str] = ("ts_utc",),
    root: Path | None = None,
    zones: Zones | None = None,
) -> dict[str, int]:
    """Inserta o actualiza filas (por ``key``; manda la nueva). Devuelve filas por carpeta."""
    if df.empty:
        return {LIBRE_DIR: 0, RESTRINGIDO_DIR: 0}
    root = Path(root) if root is not None else DATA_ROOT
    zones = zones or load_zones()
    df = _validate(df, serie)
    restricted = np.zeros(len(df), dtype=bool)
    for zone in zones.restricted:
        inside = (df["ts_utc"] >= zone.start_utc).to_numpy().copy()
        if zone.end_utc is not None:
            inside &= (df["ts_utc"] < zone.end_utc).to_numpy()
        restricted |= inside
    months = df["ts_utc"].dt.tz_convert(TZ_LOCAL).dt.strftime("%Y-%m")
    counts = {LIBRE_DIR: 0, RESTRINGIDO_DIR: 0}
    for sub, mask in ((LIBRE_DIR, ~restricted), (RESTRINGIDO_DIR, restricted)):
        part = df[mask]
        if part.empty:
            continue
        directory = root / sub / serie
        directory.mkdir(parents=True, exist_ok=True)
        for month, chunk in part.groupby(months[mask]):
            path = directory / f"{month}.parquet"
            if path.exists():
                chunk = pd.concat([pd.read_parquet(path), chunk], ignore_index=True)
            chunk = chunk.drop_duplicates(list(key), keep="last")
            chunk = chunk.sort_values([*key]).reset_index(drop=True)
            tmp = path.with_suffix(".tmp")
            chunk.to_parquet(tmp, index=False, compression="zstd")
            tmp.replace(path)
        counts[sub] += len(part)
    return counts
