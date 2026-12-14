"""Precios marginales del mercado diario de OMIE (``marginalpdbc``), adaptado de pulso-pvpc.

Formato del fichero (texto ``;``, latin-1)::

    MARGINALPDBC;
    2026;11;25;1;128.03;128.03;      año;mes;día;periodo;precio_PT;precio_ES;
    *

- Hasta el 30/09/2025 un periodo por hora (23/24/25 según el cambio de hora); desde el
  01/10/2025 un periodo por cuarto de hora (92/96/100).
- Un día corregido se republica como ``.2``, ``.3``... y desaparece la ``.1``.
- Un día no publicado devuelve HTML (con HTTP 200 o 404): se detecta por contenido.
- Los años antiguos están como zip anual; los recientes, solo como ficheros diarios.

El periodo ``p`` empieza en ``medianoche_local_en_UTC + (p - 1) * resolución``: los días
de 23/25 h salen bien sin casos especiales.

**Disponibilidad (``available_at``).** La casación del mercado diario se publica hacia
las 12:45-13:00 de D-1 (hora de Madrid). Regla: ``available_at`` = 13:00 Europe/Madrid
del día anterior a la entrega. Es una estimación (OMIE no da la hora histórica exacta de
cada publicación); la decisión se toma a las 14:00, con una hora de margen. Si un día
hubo retraso o desacoplamiento (resultados más tarde), esta regla lo ignora: es un
riesgo declarado.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from pathlib import Path

import pandas as pd

from marea.config import RAW_ROOT, TZ_LOCAL
from marea.data.ingest import http
from marea.timeutils import day_bounds_utc, now_utc

log = logging.getLogger(__name__)

SERIE = "omie_precio"
DOWNLOAD_URL = "https://www.omie.es/es/file-download"
QUARTER_HOUR_START = date(2025, 10, 1)
PUBLICACION_LOCAL = time(13, 0)
HEADER = "MARGINALPDBC"
VALID_RESOLUTIONS_MIN = (60, 15)
MAX_FILE_VERSION = 4
COLUMNS = [
    "ts_utc",
    "available_at",
    "precio_es",
    "precio_pt",
    "resolucion_min",
    "periodo",
    "dia_entrega",
    "version",
    "descargado_utc",
]

_MEMBER_RE = re.compile(r"marginalpdbc_(\d{8})\.(\d+)$", re.IGNORECASE)


class OmieError(Exception):
    """Error de la ingesta de OMIE."""


class OmieNotPublishedError(OmieError):
    """OMIE devuelve HTML en vez del fichero: el día no está (aún) publicado."""


class OmieFormatError(OmieError):
    """El fichero no tiene el formato esperado."""


def raw_dir() -> Path:
    return RAW_ROOT / "omie"


# --- parseo -----------------------------------------------------------------------


def looks_like_html(content: bytes | str) -> bool:
    head = content[:512].decode("latin-1") if isinstance(content, bytes) else content[:512]
    head = head.lstrip().lower()
    return head.startswith(("<!doctype", "<html", "<?xml")) or "<html" in head


def infer_resolution_min(day: date, n_periods: int) -> int:
    """Resolución (60 o 15 min) a partir de la duración real del día local."""
    start, end = day_bounds_utc(day)
    minutes = int((end - start).total_seconds() // 60)
    if n_periods <= 0 or minutes % n_periods:
        raise OmieFormatError(f"{day}: {n_periods} periodos no encajan en {minutes} min")
    resolution = minutes // n_periods
    if resolution not in VALID_RESOLUTIONS_MIN:
        raise OmieFormatError(f"{day}: resolución inesperada de {resolution} min")
    return resolution


def publication_utc(dia_entrega: pd.Series) -> pd.Series:
    """13:00 Europe/Madrid del día anterior a cada ``dia_entrega`` (en UTC)."""
    days = pd.to_datetime(pd.Series(dia_entrega).astype(str))
    naive = days - pd.Timedelta(days=1) + pd.Timedelta(hours=PUBLICACION_LOCAL.hour)
    return naive.dt.tz_localize(TZ_LOCAL).dt.tz_convert("UTC")


def parse_marginalpdbc(
    text: str, expected_day: date | None = None, version: int = 1
) -> pd.DataFrame:
    """Texto de un ``marginalpdbc`` → filas de la serie (sin ``descargado_utc``)."""
    if looks_like_html(text):
        raise OmieNotPublishedError("respuesta HTML en lugar de fichero de precios")
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    if not lines or not lines[0].upper().startswith(HEADER):
        raise OmieFormatError("falta la cabecera MARGINALPDBC")
    rows: list[tuple[date, int, float, float]] = []
    for ln in lines[1:]:
        if ln.startswith("*"):
            break
        parts = [p.strip() for p in ln.split(";")]
        if len(parts) < 6:
            raise OmieFormatError(f"línea con columnas insuficientes: {ln!r}")
        try:
            day = date(int(parts[0]), int(parts[1]), int(parts[2]))
            rows.append((day, int(parts[3]), float(parts[5]), float(parts[4])))
        except ValueError as exc:
            raise OmieFormatError(f"línea no numérica: {ln!r}") from exc
    if not rows:
        raise OmieFormatError("fichero sin datos")
    days = {r[0] for r in rows}
    if len(days) != 1:
        raise OmieFormatError(f"el fichero mezcla varios días: {sorted(days)}")
    day = rows[0][0]
    if expected_day is not None and day != expected_day:
        raise OmieFormatError(f"se esperaba {expected_day} y el fichero es de {day}")
    periods = [r[1] for r in rows]
    n = len(periods)
    if sorted(periods) != list(range(1, n + 1)):
        raise OmieFormatError(f"{day}: periodos no consecutivos o duplicados")
    resolution = infer_resolution_min(day, n)
    day_start, _ = day_bounds_utc(day)
    df = pd.DataFrame(rows, columns=["dia_entrega", "periodo", "precio_es", "precio_pt"])
    df["resolucion_min"] = resolution
    df["ts_utc"] = day_start + pd.to_timedelta((df["periodo"] - 1) * resolution, unit="min")
    df["available_at"] = publication_utc(df["dia_entrega"])
    df["version"] = version
    df["dia_entrega"] = df["dia_entrega"].astype(str)
    df = df.astype({"periodo": "int16", "resolucion_min": "int16", "version": "int8"})
    return df.sort_values("periodo").reset_index(drop=True)


def parse_year_archive(content: bytes) -> pd.DataFrame:
    """Zip anual. Si un día tiene varias versiones (.1, .2...), usa la última."""
    latest: dict[str, tuple[int, str]] = {}
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        for name in zf.namelist():
            m = _MEMBER_RE.search(name)
            if m and int(m.group(2)) >= latest.get(m.group(1), (0, ""))[0]:
                latest[m.group(1)] = (int(m.group(2)), name)
        frames = [
            parse_marginalpdbc(zf.read(member).decode("latin-1"), version=v)
            for v, member in sorted(latest.values(), key=lambda v: v[1])
        ]
    if not frames:
        raise OmieFormatError("zip anual sin ficheros marginalpdbc")
    return pd.concat(frames, ignore_index=True)


# --- descarga (con caché de crudos en data/raw/omie) ------------------------------


def _download(filename: str) -> bytes:
    cached = raw_dir() / filename
    if cached.exists():
        return cached.read_bytes()
    resp = http.get(DOWNLOAD_URL, params={"parents": "marginalpdbc", "filename": filename})
    if resp.status_code == 404 or looks_like_html(resp.content):
        raise OmieNotPublishedError(f"{filename}: no publicado (HTTP {resp.status_code})")
    resp.raise_for_status()
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(resp.content)
    return resp.content


def fetch_day(day: date) -> pd.DataFrame:
    """Fichero diario de ``day``; prueba versiones .1 a .4 (correcciones de OMIE)."""
    for version in range(1, MAX_FILE_VERSION + 1):
        try:
            content = _download(f"marginalpdbc_{day:%Y%m%d}.{version}")
        except OmieNotPublishedError:
            continue
        return parse_marginalpdbc(content.decode("latin-1"), expected_day=day, version=version)
    raise OmieNotPublishedError(f"{day}: ninguna versión publicada (1..{MAX_FILE_VERSION})")


def fetch_year_archive(year: int) -> pd.DataFrame | None:
    try:
        content = _download(f"marginalpdbc_{year}.zip")
    except OmieNotPublishedError:
        return None
    return parse_year_archive(content)


@dataclass
class DownloadResult:
    data: pd.DataFrame
    missing_days: list[date] = field(default_factory=list)


def _daterange(start: date, end: date) -> Iterable[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def download_range(start: date, end: date, *, workers: int = 4) -> DownloadResult:
    """Días ``start..end`` (incluidos). Años cerrados: zip anual si existe; si no, diarios."""
    today = now_utc().tz_convert(TZ_LOCAL).date()
    frames: list[pd.DataFrame] = []
    pending: list[date] = []
    for year in range(start.year, end.year + 1):
        y_start, y_end = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
        archive = fetch_year_archive(year) if year < today.year else None
        if archive is not None:
            dias = pd.to_datetime(archive["dia_entrega"]).dt.date
            mask = (dias >= y_start) & (dias <= y_end)
            frames.append(archive[mask])
            have = set(dias[mask])
            pending.extend(d for d in _daterange(y_start, y_end) if d not in have)
            log.info("OMIE %d: zip anual con %d días", year, len(have))
        else:
            pending.extend(_daterange(y_start, y_end))
    missing: list[date] = []

    def _one(day: date) -> pd.DataFrame | None:
        try:
            return fetch_day(day)
        except OmieNotPublishedError:
            missing.append(day)
            return None

    if pending:
        log.info("OMIE: %d ficheros diarios (%s..%s)", len(pending), pending[0], pending[-1])
        with ThreadPoolExecutor(max_workers=workers) as pool:
            frames.extend(f for f in pool.map(_one, pending) if f is not None)
    if not frames:
        return DownloadResult(pd.DataFrame(columns=COLUMNS), sorted(missing))
    data = pd.concat(frames, ignore_index=True).sort_values("ts_utc").reset_index(drop=True)
    data["descargado_utc"] = now_utc().floor("s")
    return DownloadResult(data[COLUMNS], sorted(missing))
