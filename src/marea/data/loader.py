"""Única puerta de acceso a las series de datos.

Todo acceso pasa por ``DataLoader.get``. Reglas que impone:

- Cualquier rango que toque la caja fuerte lanza ``VaultLocked``, salvo dentro del
  contexto de evaluador aislado que habilita ``marea.protocol.vault`` en una apertura.
  La comprobación se hace en UTC tras convertir el rango (zonas horarias, cadenas,
  fechas) y se repite sobre las filas devueltas y antes de consultar la caché.
- ``as_of(t)`` devuelve una vista que nunca entrega filas con ``available_at > t``.

Formato de una serie: columnas ``ts_utc`` (instante del dato, UTC) y ``available_at``
(cuándo estuvo disponible de verdad, UTC), más las columnas de valores.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Protocol

import pandas as pd

from marea.errors import NaiveTimestampError, VaultLocked
from marea.protocol.zones import Zones, load_zones
from marea.timeutils import to_utc, utc_index

REQUIRED_COLUMNS = ("ts_utc", "available_at")

# --- Permiso de acceso a la caja ------------------------------------------------
# Solo ``marea.protocol.vault`` lo activa, dentro de una apertura registrada.
_VAULT_GRANT: ContextVar[str | None] = ContextVar("marea_vault_grant", default=None)


@contextmanager
def _isolated_vault_access(apertura_hash: str) -> Iterator[None]:
    """Uso interno de ``marea.protocol.vault``: habilita la caja en este contexto."""
    token = _VAULT_GRANT.set(apertura_hash)
    try:
        yield
    finally:
        _VAULT_GRANT.reset(token)


def vault_access_granted() -> bool:
    return _VAULT_GRANT.get() is not None


def check_range(zones: Zones, start: pd.Timestamp, end: pd.Timestamp) -> None:
    """Lanza ``VaultLocked`` si [start, end) toca la caja y no hay apertura activa."""
    if zones.overlaps_vault(start, end) and not vault_access_granted():
        vault = zones.vault
        raise VaultLocked(
            f"El rango [{start}, {end}) toca la caja fuerte ({vault.inicio} a {vault.fin}, "
            "hora de España). Solo se accede con `marea vault open`."
        )


def assert_outside_vault(obj: object, zones: Zones | None = None) -> None:
    """Comprueba que un índice/serie/tabla ya cargado no contiene instantes de la caja.

    Acepta ``DataFrame`` (usa ``ts_utc`` si existe, si no el índice), ``Series``
    (sus valores si son fechas, si no el índice) o cualquier colección de instantes.
    """
    zones = zones or load_zones()
    if isinstance(obj, pd.DataFrame):
        values = obj["ts_utc"] if "ts_utc" in obj.columns else obj.index
    elif isinstance(obj, pd.Series):
        values = obj if pd.api.types.is_datetime64_any_dtype(obj) else obj.index
    else:
        values = obj
    idx = utc_index(values)
    if len(idx) == 0:
        return
    vault = zones.vault
    end = vault.end_utc
    inside = idx >= vault.start_utc
    if end is not None:
        inside &= idx < end
    if inside.any() and not vault_access_granted():
        raise VaultLocked(f"{int(inside.sum())} instantes pertenecen a la caja fuerte")


# --- Backends ---------------------------------------------------------------------


class Backend(Protocol):
    def read(self, serie: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        """Filas de ``serie`` con ``start <= ts_utc < end`` (puede devolver de más)."""
        ...


def _normalise(df: pd.DataFrame, serie: str) -> pd.DataFrame:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Serie {serie}: faltan columnas {missing}")
    out = df.copy()
    for col in REQUIRED_COLUMNS:
        values = pd.to_datetime(out[col])
        if values.dt.tz is None:
            raise NaiveTimestampError(f"Serie {serie}: la columna {col} no tiene zona horaria")
        out[col] = values.dt.tz_convert("UTC")
    return out


class MemoryBackend:
    """Backend en memoria (pruebas y prototipos)."""

    def __init__(self, frames: dict[str, pd.DataFrame]) -> None:
        self._frames = {name: _normalise(df, name) for name, df in frames.items()}

    def read(self, serie: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        df = self._frames[serie]
        return df[(df["ts_utc"] >= start) & (df["ts_utc"] < end)].copy()


class ParquetBackend:
    """Una serie por archivo: ``<raiz>/<serie>.parquet``. Filtra al leer."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def read(self, serie: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        path = self.root / f"{serie}.parquet"
        filters = [("ts_utc", ">=", start), ("ts_utc", "<", end)]
        return pd.read_parquet(path, filters=filters)


# --- Cargador ---------------------------------------------------------------------


class DataLoader:
    def __init__(
        self,
        backend: Backend,
        zones: Zones | None = None,
        *,
        cache: bool = False,
        _as_of: pd.Timestamp | None = None,
        _cache_store: dict | None = None,
    ) -> None:
        self.backend = backend
        self.zones = zones or load_zones()
        self.cache = cache
        self._as_of = _as_of
        self._cache: dict = _cache_store if _cache_store is not None else {}

    def as_of(self, t: object) -> DataLoader:
        """Vista que solo ve lo disponible en el instante ``t`` (``available_at <= t``)."""
        cutoff = to_utc(t)
        if self._as_of is not None:
            cutoff = min(cutoff, self._as_of)
        return DataLoader(
            self.backend, self.zones, cache=self.cache, _as_of=cutoff, _cache_store=self._cache
        )

    def get(self, serie: str, start: object, end: object, *, latest: bool = False) -> pd.DataFrame:
        """Filas de ``serie`` en [start, end), en UTC.

        ``latest=True`` deja, para cada ``ts_utc``, solo la versión más reciente
        disponible (útil con previsiones de varias emisiones o datos revisados).
        """
        start_utc, end_utc = to_utc(start), to_utc(end)
        if end_utc <= start_utc:
            raise ValueError(f"Rango vacío o invertido: [{start_utc}, {end_utc})")
        # 1) Bloqueo antes de tocar backend o caché.
        check_range(self.zones, start_utc, end_utc)

        granted = vault_access_granted()
        key = (serie, start_utc, end_utc)
        if self.cache and not granted and key in self._cache:
            df = self._cache[key].copy()
        else:
            df = _normalise(self.backend.read(serie, start_utc, end_utc), serie)
            df = df[(df["ts_utc"] >= start_utc) & (df["ts_utc"] < end_utc)]
            # 2) Defensa en profundidad: el backend no puede colar filas de la caja.
            assert_outside_vault(df["ts_utc"], self.zones)
            if self.cache and not granted:  # los datos de la caja nunca se cachean
                self._cache[key] = df.copy()

        if self._as_of is not None:
            df = df[df["available_at"] <= self._as_of]
        df = df.sort_values(["ts_utc", "available_at"], kind="stable")
        if latest:
            df = df.drop_duplicates("ts_utc", keep="last")
        return df.reset_index(drop=True)
