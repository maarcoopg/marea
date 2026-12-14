"""Única puerta de acceso a las series de datos.

Todo acceso pasa por ``DataLoader.get``. Reglas que impone:

- Cualquier rango que toque la caja fuerte lanza ``VaultLocked``, salvo dentro del
  contexto de evaluador aislado que habilita ``marea.protocol.vault`` en una apertura.
- El puente (entre la caja y el vivo) se bloquea igual, salvo para el proceso en vivo.
  La comprobación se hace en UTC tras convertir el rango (zonas horarias, cadenas,
  fechas) y se repite sobre las filas devueltas y antes de consultar la caché.
- ``as_of(t)`` devuelve una vista que nunca entrega filas con ``available_at > t``.

- ``cobertura`` da metadatos (conteos y huecos) de cualquier zona, caja incluida, sin
  leer nunca una columna de valores: es lo único que la auditoría puede saber de la caja.

Formato de una serie: columnas ``ts_utc`` (instante del dato, UTC) y ``available_at``
(cuándo estuvo disponible de verdad, UTC), más las columnas de valores.

Almacén en disco (``StoreBackend``): ``<datos>/series/<serie>/<AAAA-MM>.parquet`` para las
zonas libres y ``<datos>/vault/<serie>/<AAAA-MM>.parquet`` para la caja y el puente (mes
local de Madrid). Lo escribe ``marea.data.almacen``; solo se lee desde aquí.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Protocol

import pandas as pd

from marea.config import DATA_ROOT, TZ_LOCAL
from marea.errors import NaiveTimestampError, ProtocolError, VaultLocked
from marea.protocol.zones import Zones, load_zones
from marea.timeutils import to_utc, utc_index

LIBRE_DIR = "series"
RESTRINGIDO_DIR = "vault"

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


# Permiso del proceso en vivo para leer el puente (solo entrenamiento del vivo).
_LIVE_GRANT: ContextVar[str | None] = ContextVar("marea_live_grant", default=None)


@contextmanager
def _live_process_access(etiqueta: str) -> Iterator[None]:
    """Uso interno del proceso diario en vivo: habilita el puente en este contexto."""
    token = _LIVE_GRANT.set(etiqueta)
    try:
        yield
    finally:
        _LIVE_GRANT.reset(token)


def live_access_granted() -> bool:
    return _LIVE_GRANT.get() is not None


# Permiso ``vivo_entrenamiento`` (cambio de protocolo aprobado por Marco el 15/12/2026): el
# proceso en vivo puede LEER la caja (y el puente) solo para entrenar y alimentar previsores
# (historia de consumo, retardos de precio, ventanas de 365 días). Nunca para puntuar ni
# producir métricas de fechas de la caja. Solo se activa DENTRO del permiso del vivo.
_LIVE_TRAINING: ContextVar[str | None] = ContextVar("marea_live_training", default=None)


@contextmanager
def _live_training_access(etiqueta: str) -> Iterator[None]:
    """Uso interno del vivo: habilita la caja para entrenar previsores en este contexto."""
    if not live_access_granted():
        raise ProtocolError("vivo_entrenamiento solo se concede dentro del proceso en vivo")
    token = _LIVE_TRAINING.set(etiqueta)
    try:
        yield
    finally:
        _LIVE_TRAINING.reset(token)


def live_training_granted() -> bool:
    return _LIVE_TRAINING.get() is not None and live_access_granted()


def exigir_sin_entrenamiento_vivo(que: str) -> None:
    """Puntuación, experimentos, análisis y métricas nunca corren con ``vivo_entrenamiento``."""
    if _LIVE_TRAINING.get() is not None:
        raise ProtocolError(
            f"{que}: prohibido con el permiso vivo_entrenamiento (la caja solo sirve para "
            "entrenar previsores del vivo, nunca para puntuar ni medir)"
        )


def _caja_permitida() -> bool:
    return vault_access_granted() or live_training_granted()


def _zone_granted(acceso: str) -> bool:
    return _caja_permitida() if acceso == "bloqueada" else live_access_granted()


def check_range(zones: Zones, start: pd.Timestamp, end: pd.Timestamp) -> None:
    """Lanza ``VaultLocked`` si [start, end) toca la caja o el puente sin permiso."""
    if zones.overlaps_vault(start, end) and not _caja_permitida():
        vault = zones.vault
        raise VaultLocked(
            f"El rango [{start}, {end}) toca la caja fuerte ({vault.inicio} a {vault.fin}, "
            "hora de España). Solo se accede con `marea vault open`."
        )
    for zone in zones.restricted:
        if (
            zone.acceso != "bloqueada"
            and zone.overlaps(start, end)
            and not _zone_granted(zone.acceso)
        ):
            raise VaultLocked(
                f"El rango [{start}, {end}) toca la zona {zone.nombre} ({zone.inicio} a "
                f"{zone.fin}): solo la usa el proceso en vivo."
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
    for zone in zones.restricted:
        end = zone.end_utc
        inside = idx >= zone.start_utc
        if end is not None:
            inside &= idx < end
        if inside.any() and not _zone_granted(zone.acceso):
            nombre = "la caja fuerte" if zone.acceso == "bloqueada" else f"la zona {zone.nombre}"
            raise VaultLocked(f"{int(inside.sum())} instantes pertenecen a {nombre}")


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


def _local_month(ts: pd.Timestamp) -> str:
    return ts.tz_convert(TZ_LOCAL).strftime("%Y-%m")


def _partitions(directory: Path, start: pd.Timestamp, end: pd.Timestamp) -> list[Path]:
    """Particiones mensuales (mes local) que pueden contener [start, end)."""
    if not directory.is_dir():
        return []
    first = _local_month(start)
    last = _local_month(end - pd.Timedelta(microseconds=1))
    return sorted(p for p in directory.glob("*.parquet") if first <= p.stem <= last)


class StoreBackend:
    """Almacén particionado por mes. Lee la parte restringida solo con permiso.

    Aunque el cargador ya bloquea los rangos, este backend ni siquiera abre los
    archivos de ``vault/`` sin una apertura (caja) o el proceso en vivo (puente).
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else DATA_ROOT

    def _dirs(self, serie: str) -> list[Path]:
        dirs = [self.root / LIBRE_DIR / serie]
        if vault_access_granted() or live_access_granted():
            dirs.append(self.root / RESTRINGIDO_DIR / serie)
        return dirs

    def read(self, serie: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        files = [f for d in self._dirs(serie) for f in _partitions(d, start, end)]
        if not files:
            if not any((d).is_dir() for d in self._dirs(serie)):
                raise KeyError(f"La serie {serie!r} no existe en {self.root}")
            return pd.DataFrame(columns=list(REQUIRED_COLUMNS)).astype(
                {c: "datetime64[ns, UTC]" for c in REQUIRED_COLUMNS}
            )
        filters = [("ts_utc", ">=", start), ("ts_utc", "<", end)]
        frames = [pd.read_parquet(f, filters=filters) for f in files]
        return pd.concat(frames, ignore_index=True)


def series_disponibles(root: Path | None = None) -> list[str]:
    """Nombres de las series del almacén (libres o restringidas)."""
    root = Path(root) if root is not None else DATA_ROOT
    nombres: set[str] = set()
    for sub in (LIBRE_DIR, RESTRINGIDO_DIR):
        if (root / sub).is_dir():
            nombres.update(p.name for p in (root / sub).iterdir() if p.is_dir())
    return sorted(nombres)


def cobertura(
    serie: str,
    start: object,
    end: object,
    *,
    root: Path | None = None,
    zones: Zones | None = None,
) -> pd.DataFrame:
    """Metadatos de cobertura por día local, también de la caja, SIN leer valores.

    Solo se lee la columna ``ts_utc`` de cada partición. Devuelve, por día local de
    Madrid en [start, end): ``zona``, ``filas`` (filas guardadas), ``instantes``
    (``ts_utc`` distintos), ``esperados_15min`` (cuartos del día: 92/96/100) y
    ``resolucion_min`` (paso mínimo observado entre instantes distintos).
    """
    zones = zones or load_zones()
    root = Path(root) if root is not None else DATA_ROOT
    start_utc, end_utc = to_utc(start), to_utc(end)
    files = [
        f
        for sub in (LIBRE_DIR, RESTRINGIDO_DIR)
        for f in _partitions(root / sub / serie, start_utc, end_utc)
    ]
    ts = (
        pd.concat([pd.read_parquet(f, columns=["ts_utc"])["ts_utc"] for f in files])
        if files
        else pd.Series([], dtype="datetime64[ns, UTC]")
    )
    ts = pd.to_datetime(ts, utc=True)
    ts = ts[(ts >= start_utc) & (ts < end_utc)]
    dias = pd.date_range(
        start_utc.tz_convert(TZ_LOCAL).normalize(),
        (end_utc - pd.Timedelta(microseconds=1)).tz_convert(TZ_LOCAL).normalize(),
        freq="D",
    )
    out = pd.DataFrame({"dia": dias.date})
    local_day = ts.dt.tz_convert(TZ_LOCAL).dt.date
    out["filas"] = out["dia"].map(local_day.value_counts()).fillna(0).astype(int)
    distinct = pd.Series(ts.unique())
    dday = pd.to_datetime(distinct, utc=True).dt.tz_convert(TZ_LOCAL).dt.date
    out["instantes"] = out["dia"].map(dday.value_counts()).fillna(0).astype(int)

    orden = pd.DataFrame({"ts": pd.to_datetime(distinct, utc=True), "dia": dday})
    orden = orden.sort_values("ts")
    orden["paso"] = orden.groupby("dia")["ts"].diff().dt.total_seconds() / 60
    pasos = orden.groupby("dia")["paso"].min()
    out["resolucion_min"] = out["dia"].map(pasos.to_dict()).astype(float)
    bounds = [
        (pd.Timestamp(d, tz=TZ_LOCAL), pd.Timestamp(d, tz=TZ_LOCAL) + pd.DateOffset(days=1))
        for d in out["dia"]
    ]
    out["esperados_15min"] = [int((b - a).total_seconds() // 900) for a, b in bounds]
    out["zona"] = [zones.zone_of(a.tz_convert("UTC")) for a, _ in bounds]
    return out[["dia", "zona", "filas", "instantes", "esperados_15min", "resolucion_min"]]


def almacen(
    root: Path | None = None, zones: Zones | None = None, *, cache: bool = False
) -> DataLoader:
    """Cargador sobre el almacén en disco (la forma normal de leer datos)."""
    return DataLoader(StoreBackend(root), zones, cache=cache)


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

        granted = _caja_permitida()  # lo leído con permiso de caja nunca se cachea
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
