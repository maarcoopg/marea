"""Calendario del proceso en vivo (PROTOCOLO §0.9, §0.11).

- Decisión del día D: 14:00 de D-1, hora de España (``tau``). Es el corte de información
  FIJO: un reintento a las 18:00 ve exactamente lo mismo que a las 14:00 (vistas ``as_of``).
- Corte de sellado: 23:00 de D-1. Un plan sellado después es tardío: no se usa y se aplica
  el plan de respaldo (regla C). Los días nunca se excluyen.
- GitHub Actions programa en UTC: se lanzan varias ejecuciones (cubren CET y CEST) y el
  proceso decide si le toca con la hora local, así el cambio de hora no rompe nada.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from marea.config import TZ_LOCAL

HORA_DECISION = 14
HORA_CORTE_SELLADO = 23


def _local(dia: date, hora: int) -> pd.Timestamp:
    return pd.Timestamp(dia.year, dia.month, dia.day, hora, tz=TZ_LOCAL).tz_convert("UTC")


def tau(dia: date) -> pd.Timestamp:
    """Instante de decisión (corte de información) del día ``dia``: 14:00 de D-1, en UTC."""
    return _local(dia - timedelta(days=1), HORA_DECISION)


def corte_sellado(dia: date) -> pd.Timestamp:
    """Último instante válido para sellar el plan de ``dia``: 23:00 de D-1, en UTC."""
    return _local(dia - timedelta(days=1), HORA_CORTE_SELLADO)


def hoy_local(ahora: pd.Timestamp) -> date:
    return ahora.tz_convert(TZ_LOCAL).date()


def dia_objetivo(ahora: pd.Timestamp) -> date | None:
    """Día D que toca planificar en ``ahora`` (mañana local) o None si aún no son las 14:00."""
    local = ahora.tz_convert(TZ_LOCAL)
    if local.hour < HORA_DECISION:
        return None
    return local.date() + timedelta(days=1)


def a_tiempo(dia: date, instante: pd.Timestamp) -> bool:
    """El sello de ``dia`` hecho en ``instante`` llega antes del corte de sellado."""
    return tau(dia) <= instante <= corte_sellado(dia)
