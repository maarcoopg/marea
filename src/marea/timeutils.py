"""Conversión estricta de instantes a UTC y utilidades de días locales.

Reglas:
- Un ``datetime``/``Timestamp`` sin zona horaria se rechaza (``NaiveTimestampError``).
- Un ``date`` o una cadena ``AAAA-MM-DD`` es un día local: se interpreta como la
  medianoche de ese día en Europe/Madrid.
- Una cadena con hora debe llevar desfase o zona (``...Z``, ``...+01:00``).
"""

from __future__ import annotations

import re
from datetime import date, datetime

import numpy as np
import pandas as pd

from marea.config import TZ_LOCAL
from marea.errors import NaiveTimestampError

_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def local_midnight_utc(d: date) -> pd.Timestamp:
    """Medianoche local (Europe/Madrid) del día ``d``, expresada en UTC."""
    # La medianoche siempre existe en Madrid (los cambios de hora son a las 2-3 h).
    return pd.Timestamp(datetime(d.year, d.month, d.day, tzinfo=TZ_LOCAL)).tz_convert("UTC")


def to_utc(value: object) -> pd.Timestamp:
    """Convierte ``value`` a ``pd.Timestamp`` en UTC sin ambigüedades."""
    if isinstance(value, str):
        text = value.strip()
        if _DATE_ONLY.fullmatch(text):
            return local_midnight_utc(date.fromisoformat(text))
        try:
            ts = pd.Timestamp(text)
        except ValueError as exc:
            raise ValueError(f"Instante no reconocido: {value!r}") from exc
        return _aware_to_utc(ts, value)
    if isinstance(value, np.datetime64):
        raise NaiveTimestampError(f"numpy.datetime64 no lleva zona horaria: {value!r}")
    if isinstance(value, datetime):  # incluye pd.Timestamp
        return _aware_to_utc(pd.Timestamp(value), value)
    if isinstance(value, date):
        return local_midnight_utc(value)
    raise TypeError(f"Tipo de instante no admitido: {type(value).__name__}")


def _aware_to_utc(ts: pd.Timestamp, original: object) -> pd.Timestamp:
    if ts is pd.NaT or pd.isna(ts):
        raise ValueError("Instante vacío (NaT)")
    if ts.tzinfo is None:
        raise NaiveTimestampError(
            f"Instante sin zona horaria: {original!r}. Usa UTC explícito o Europe/Madrid."
        )
    return ts.tz_convert("UTC")


def day_bounds_utc(d: date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Inicio (incluido) y fin (excluido) en UTC del día local ``d``."""
    return local_midnight_utc(d), local_midnight_utc(date.fromordinal(d.toordinal() + 1))


def quarter_hours_utc(d: date) -> pd.DatetimeIndex:
    """Inicios de los cuartos de hora del día local ``d`` (92, 96 o 100), en UTC."""
    start, end = day_bounds_utc(d)
    return pd.date_range(start, end, freq="15min", inclusive="left")


def utc_index(values: object) -> pd.DatetimeIndex:
    """Convierte una colección de instantes a ``DatetimeIndex`` UTC; rechaza los ingenuos."""
    idx = pd.DatetimeIndex(values)
    if idx.tz is None:
        raise NaiveTimestampError("Índice temporal sin zona horaria: no se puede ubicar en UTC")
    return idx.tz_convert("UTC")


def iso_utc(ts: pd.Timestamp | datetime) -> str:
    """Instante en ISO 8601 UTC con sufijo ``Z``."""
    return pd.Timestamp(ts).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def now_utc() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")
