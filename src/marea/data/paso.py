"""Paso temporal único del análisis (``marea.config.PASO``, 15 min).

Conversión de series más gruesas (horarias) a ese paso:

- **Causal.** Cada subintervalo hereda SOLO el valor de su propio intervalo de origen y su
  ``available_at``; nunca se interpola hacia el intervalo siguiente (eso usaría un dato
  que aún no existía).
- **Conserva la energía.** Las magnitudes intensivas (precio €/MWh, potencia kW) se repiten
  constantes dentro del intervalo; las extensivas (energía kWh) se reparten a partes iguales.
  Así ``sum(precio_q * energia_q) == precio_h * energia_h`` para cualquier consumo
  constante en la hora, y la energía total no cambia.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from marea.config import PASO


def a_paso(
    df: pd.DataFrame,
    *,
    resolucion_min: int | str = "resolucion_min",
    intensivas: Sequence[str] = (),
    extensivas: Sequence[str] = (),
    paso: str = PASO,
) -> pd.DataFrame:
    """Expande cada fila (de ``resolucion_min`` minutos) a subintervalos de ``paso``.

    ``resolucion_min`` es una columna de ``df`` o un entero común. Las columnas no
    listadas se copian tal cual. Lanza ``ValueError`` si alguna resolución no es múltiplo
    del paso.
    """
    paso_min = int(pd.Timedelta(paso).total_seconds() // 60)
    if isinstance(resolucion_min, str):
        res = df[resolucion_min].to_numpy(dtype=np.int64)
    else:
        res = np.full(len(df), int(resolucion_min), dtype=np.int64)
    if (res % paso_min).any() or (res <= 0).any():
        raise ValueError(f"Resoluciones no múltiplo de {paso_min} min: {sorted(set(res))}")
    reps = res // paso_min
    out = df.iloc[np.repeat(np.arange(len(df)), reps)].reset_index(drop=True)
    # Posición del subintervalo dentro de su intervalo de origen: 0, 1, 2, 3...
    offset = np.arange(len(out)) - np.repeat(np.cumsum(reps) - reps, reps)
    out["ts_utc"] = out["ts_utc"] + pd.to_timedelta(offset * paso_min, unit="min")
    factor = np.repeat(reps, reps)
    for col in extensivas:
        out[col] = out[col] / factor
    for col in intensivas:
        if col not in out.columns:
            raise KeyError(col)
    if isinstance(resolucion_min, str):
        out[resolucion_min] = paso_min
    return out
