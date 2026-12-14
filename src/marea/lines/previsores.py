"""Previsores para el planificador. Interfaz ``Previsor``; los buenos llegan en la Fase 3.

- ``PrevisorPersistencia`` (trivial, causal): con lo disponible en ``tau`` (vista
  ``as_of``) -> precio publicado si existe, si no el del último día completo (D+1 = D);
  carga base = mismo cuarto de 7 días antes (14 si no está); FV y temperatura = perfil del
  último día completo disponible; flota = sesiones medias; furgonetas conectadas con salida
  esperada (no la real).
- ``PrevisorPerfecto``: la verdad (oráculo E).

Disponibilidad de la FV y la meteo observadas (decisión de P.A.D.Y., 14/12/2026): se usa el
retraso REAL de ERA5 (~6 días) tanto en Desarrollo como en el vivo, para que ambos sean
coherentes; no se inventa una serie "medida" con +15 min. Por eso la persistencia de FV
cae en ~D-8 y es deliberadamente floja: la previsión de FV debe apoyarse en la meteo
PREVISTA (series ``meteo_prev``), que llega en la Fase 3.
- ``PrevisorCompuesto``: toma algunas columnas de otro previsor (oráculos parciales).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Protocol

import numpy as np
import pandas as pd

from marea.backtest.datos import COLUMNAS, FuenteDatos
from marea.config import TZ_LOCAL
from marea.sim.fisica import Estado
from marea.sim.flota import Sesion, _instante, sesiones_esperadas, siguiente_laborable


class Previsor(Protocol):
    nombre: str

    def series(self, tau: pd.Timestamp, inicio: pd.Timestamp, fin: pd.Timestamp) -> pd.DataFrame:
        """Columnas omie, base_kw, fv_kw, t_ext en [inicio, fin), sin huecos."""
        ...

    def sesiones(self, tau: pd.Timestamp, inicio: pd.Timestamp, fin: pd.Timestamp) -> list:
        """Sesiones de flota previstas con llegada en [inicio, fin) y posterior a ``tau``."""
        ...

    def estado_observado(self, tau: pd.Timestamp, foto: Estado) -> Estado:
        """Lo que el planificador sabe del estado real en ``tau``."""
        ...


class PrevisorPerfecto:
    nombre = "perfecto"

    def __init__(self, fuente: FuenteDatos) -> None:
        self.fuente = fuente

    def series(self, tau, inicio, fin) -> pd.DataFrame:
        return self.fuente.reales(inicio, fin)[list(COLUMNAS)]

    def sesiones(self, tau, inicio, fin) -> list:
        return [s for s in self.fuente.sesiones_reales() if inicio <= s.llegada < fin]

    def estado_observado(self, tau, foto: Estado) -> Estado:
        return foto.copia()


def _cuarto_del_dia(idx: pd.DatetimeIndex) -> np.ndarray:
    local = idx.tz_convert(TZ_LOCAL)
    return np.asarray(local.hour * 4 + local.minute // 15)


def _perfil(s: pd.Series, dia) -> np.ndarray | None:
    """Valores del día local ``dia`` por cuarto del día (0..95); None si está incompleto."""
    local = s.index.tz_convert(TZ_LOCAL)
    d = s[np.asarray(local.date) == dia]
    if len(d) == 0 or d.isna().any():
        return None
    q = _cuarto_del_dia(d.index)
    out = pd.Series(d.to_numpy()).groupby(q).mean().reindex(range(96))
    return out.ffill().bfill().to_numpy()


class PrevisorPersistencia:
    nombre = "persistencia"

    def __init__(self, fuente: FuenteDatos, *, dias_atras: int = 15) -> None:
        self.fuente = fuente
        self.banco = fuente.banco
        self.dias_atras = dias_atras

    def _ultimo_completo(self, s: pd.Series, tau: pd.Timestamp) -> np.ndarray:
        hoy = tau.tz_convert(TZ_LOCAL).date()
        for i in range(0, self.dias_atras + 1):
            p = _perfil(s, hoy - timedelta(days=i))
            if p is not None:
                return p
        raise ValueError(f"Sin un día completo de {s.name} disponible antes de {tau}")

    def series(self, tau, inicio, fin) -> pd.DataFrame:
        vista = self.fuente.vista(tau)
        idx = pd.date_range(inicio, fin, freq="15min", inclusive="left")
        q = _cuarto_del_dia(idx)
        out = pd.DataFrame(index=idx)
        # Precio: publicado si ya lo estaba; si no, el último día completo publicado.
        precio = vista["omie"].reindex(idx)
        if precio.isna().any():
            perfil = self._ultimo_completo(vista["omie"].rename("precio"), fin)
            precio = precio.fillna(pd.Series(perfil[q], index=idx))
        out["omie"] = precio
        # Carga base: mismo cuarto una semana antes (dos si aún no está).
        base = vista["base_kw"]
        b7 = base.reindex(idx - pd.Timedelta(days=7)).to_numpy()
        b14 = base.reindex(idx - pd.Timedelta(days=14)).to_numpy()
        out["base_kw"] = np.where(np.isnan(b7), b14, b7)
        # FV y temperatura: perfil del último día completo disponible.
        for col in ("fv_kw", "t_ext"):
            out[col] = self._ultimo_completo(vista[col].rename(col), tau)[q]
        if out.isna().any().any():
            raise ValueError(f"Previsión incompleta en [{inicio}, {fin}) con tau={tau}")
        return out

    def sesiones(self, tau, inicio, fin) -> list:
        d0 = inicio.tz_convert(TZ_LOCAL).date() - timedelta(days=1)
        d1 = fin.tz_convert(TZ_LOCAL).date()
        return [
            s
            for s in sesiones_esperadas(self.banco, d0, d1)
            if inicio <= s.llegada < fin and s.llegada >= tau
        ]

    def estado_observado(self, tau, foto: Estado) -> Estado:
        est = foto.copia()
        fl = self.banco.cliente.flota
        if fl is None:
            return est
        # La hora de salida real no se conoce: se usa la esperada (siguiente laborable).
        hoy = tau.tz_convert(TZ_LOCAL).date()
        sale = siguiente_laborable(self.banco, hoy - timedelta(days=1))
        if _instante(sale, fl.salida_h["media"], arriba=False) <= tau:
            sale = siguiente_laborable(self.banco, sale)
        salida = _instante(sale, fl.salida_h["media"], arriba=False)
        for ev in est.ve.values():
            ev.salida = salida
        return est


class PrevisorCompuesto:
    """Como ``base`` salvo las columnas tomadas de ``otro`` (p. ej. FV o precio perfectos)."""

    def __init__(self, nombre: str, base, otro, columnas: tuple[str, ...]) -> None:
        self.nombre = nombre
        self.base, self.otro, self.columnas = base, otro, columnas

    def series(self, tau, inicio, fin) -> pd.DataFrame:
        out = self.base.series(tau, inicio, fin).copy()
        alt = self.otro.series(tau, inicio, fin)
        for c in self.columnas:
            out[c] = alt[c].to_numpy()
        return out

    def sesiones(self, tau, inicio, fin) -> list[Sesion]:
        return self.base.sesiones(tau, inicio, fin)

    def estado_observado(self, tau, foto: Estado) -> Estado:
        return self.base.estado_observado(tau, foto)
