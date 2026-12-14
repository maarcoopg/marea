"""Interfaz común de los previsores y reentrenamiento walk-forward con procedencia.

Un **componente** prevé UNA columna del planificador (``omie``, ``base_kw``, ``fv_kw`` o
``t_ext``) en los cuartos ``idx`` con lo que se sabía en ``tau``::

    prever(tau, idx) -> np.ndarray  # NaN = no sabe; el previsor combinado usa el respaldo

Reglas (PROTOCOLO §0.5, §0.10, §11):

- Solo se usan filas con ``available_at <= tau``. Las series se leen una vez por
  ``marea.data.loader`` (que bloquea la caja y el puente) y se filtran en memoria.
- Los componentes que aprenden (``Reentrenable``) se reajustan con una cadencia declarada
  (``Cadencia``: mensual o cada N días) usando SOLO etiquetas y variables disponibles en
  el instante del reajuste. Cada ajuste deja un artefacto con su manifiesto de procedencia
  (rango de datos, hash de la tabla de entrenamiento, commit y hash del código); si el
  rango tocase la caja, se lanza ``VaultLocked``.
"""

from __future__ import annotations

import hashlib
import inspect
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from marea.backtest.datos import FuenteDatos
from marea.banco import Banco
from marea.config import PROJECT_ROOT, TZ_LOCAL
from marea.data.loader import DataLoader
from marea.errors import ProtocolError, VaultLocked
from marea.protocol import provenance
from marea.protocol.zones import Zones
from marea.timeutils import iso_utc

HORA_DECISION = 14


class Componente(Protocol):
    nombre: str
    columna: str

    def prever(self, tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray: ...

    def artefactos(self) -> list[dict]: ...


# --- tiempo -------------------------------------------------------------------------


def decision(dia: date) -> pd.Timestamp:
    """14:00 (Madrid) de ``dia`` - 1, en UTC: instante de decisión del día ``dia``."""
    v = dia - timedelta(days=1)
    return pd.Timestamp(v.year, v.month, v.day, HORA_DECISION, tz=TZ_LOCAL).tz_convert("UTC")


def dia_local(ts: pd.Series | pd.DatetimeIndex) -> pd.Series:
    """Medianoche local (naive) del día de cada instante."""
    s = pd.Series(pd.DatetimeIndex(ts)).dt.tz_convert(TZ_LOCAL).dt.tz_localize(None)
    return s.dt.normalize()


def corte_horizonte(ts: pd.Series | pd.DatetimeIndex, horizonte: int) -> pd.Series:
    """Instante de decisión con el que se prevé ``ts`` a ``horizonte`` días.

    Horizonte 1 = el día D de la decisión (14:00 de D-1); 2 = D+1 (14:00 de D-2 respecto
    al día de ``ts``). Es la regla que usan las tablas de entrenamiento para reproducir lo
    que se sabía al decidir cada día pasado.
    """
    naive = dia_local(ts) - pd.Timedelta(days=horizonte) + pd.Timedelta(hours=HORA_DECISION)
    return naive.dt.tz_localize(TZ_LOCAL).dt.tz_convert("UTC")


def horizonte_de(tau: pd.Timestamp, idx: pd.DatetimeIndex) -> np.ndarray:
    """1 para cuartos del día siguiente a ``tau`` (o anteriores), 2 para el de después."""
    hoy = tau.tz_convert(TZ_LOCAL).tz_localize(None).normalize()
    dias = (dia_local(idx) - hoy).dt.days.to_numpy()
    return np.clip(dias, 1, 2)


def cuarto_del_dia(idx: pd.DatetimeIndex) -> np.ndarray:
    local = pd.DatetimeIndex(idx).tz_convert(TZ_LOCAL)
    return np.asarray(local.hour * 4 + local.minute // 15)


def a_cuartos(horario: pd.Series, idx: pd.DatetimeIndex) -> np.ndarray:
    """Valor de la hora (inicio UTC) de cada cuarto: intensivo, causal (sin interpolar)."""
    return horario.reindex(pd.DatetimeIndex(idx).floor("h")).to_numpy(dtype=float)


# --- cadencia y contexto -----------------------------------------------------------


@dataclass(frozen=True)
class Cadencia:
    """Cuándo se reentrena: ``mensual`` (primer tau de cada mes local) o cada ``dias``."""

    tipo: str = "mensual"
    dias: int = 30

    def __post_init__(self) -> None:
        if self.tipo not in ("mensual", "dias"):
            raise ValueError(f"Cadencia desconocida: {self.tipo!r}")

    def toca(self, ultimo: pd.Timestamp | None, tau: pd.Timestamp) -> bool:
        if ultimo is None:
            return True
        if tau < ultimo:
            raise ValueError(f"tau {tau} anterior al último ajuste {ultimo}")
        if self.tipo == "mensual":
            m = lambda t: t.tz_convert(TZ_LOCAL).strftime("%Y-%m")  # noqa: E731
            return m(tau) != m(ultimo)
        return tau - ultimo >= pd.Timedelta(days=self.dias)

    def como_dict(self) -> dict:
        return {"tipo": self.tipo, **({"dias": self.dias} if self.tipo == "dias" else {})}


@dataclass
class Contexto:
    """Lo que comparten los componentes: banco, fuente del backtest y series en bruto."""

    banco: Banco
    fuente: FuenteDatos
    loader: DataLoader
    zones: Zones
    artefactos_dir: Path | None = None
    repo: Path = PROJECT_ROOT
    _filas: dict = field(default_factory=dict, repr=False)

    @property
    def desde(self) -> pd.Timestamp:
        """Inicio del histórico utilizable (pre-entrenamiento)."""
        return self.zones.zonas["pre_entrenamiento"].start_utc

    @property
    def hasta(self) -> pd.Timestamp:
        return self.fuente.rango[1]

    def filas(self, serie: str) -> pd.DataFrame:
        """Todas las versiones de ``serie`` en [desde, hasta), ordenadas por disponibilidad."""
        if serie not in self._filas:
            df = self.loader.get(serie, self.desde, self.hasta)
            df = df.sort_values(["ts_utc", "available_at"], kind="stable").reset_index(drop=True)
            self._filas[serie] = (df, pd.DatetimeIndex(df["ts_utc"]))
        return self._filas[serie][0]

    def ultima(
        self, serie: str, tau: pd.Timestamp, inicio: pd.Timestamp, fin: pd.Timestamp
    ) -> pd.DataFrame:
        """Por ``ts_utc`` en [inicio, fin), la versión más reciente con ``available_at <= tau``."""
        df = self.filas(serie)
        ts = self._filas[serie][1]
        i0, i1 = ts.searchsorted(inicio), ts.searchsorted(fin)
        df = df.iloc[i0:i1]
        df = df[df["available_at"] <= tau]
        return df.drop_duplicates("ts_utc", keep="last")


def seleccion_horizonte(filas: pd.DataFrame, horizonte: int, corte: pd.Timestamp) -> pd.DataFrame:
    """Por ``ts_utc``, la versión más reciente disponible al decidir a ``horizonte`` días.

    Nunca usa filas con ``available_at > corte`` (el instante del reajuste).
    """
    df = filas[filas["available_at"] <= corte]
    lim = corte_horizonte(df["ts_utc"], horizonte)
    lim.index = df.index
    df = df[df["available_at"] <= lim]
    return df.drop_duplicates("ts_utc", keep="last")


# --- reentrenamiento ------------------------------------------------------------------


def hash_codigo(obj: object) -> str:
    """SHA-256 del archivo fuente donde está definida la clase de ``obj``."""
    path = Path(inspect.getfile(type(obj)))
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


class Reentrenable:
    """Mezcla walk-forward: ``asegurar(tau)`` reajusta si toca según la cadencia.

    La subclase define ``tabla(corte) -> DataFrame`` (columnas de variables, ``y``,
    ``ts_utc`` y ``disponible`` = cuándo estuvo disponible lo último que usa la fila) y
    ``ajustar(tabla) -> modelo``. Con menos de ``min_filas`` filas no hay modelo (el
    componente devuelve NaN y manda el respaldo).
    """

    nombre: str = "reentrenable"
    min_filas: int = 200

    def __init__(self, ctx: Contexto, cadencia: Cadencia) -> None:
        self.ctx = ctx
        self.cadencia = cadencia
        self.modelo = None
        self._t_ajuste: pd.Timestamp | None = None
        self._artefactos: list[dict] = []

    def tabla(self, corte: pd.Timestamp) -> pd.DataFrame:
        raise NotImplementedError

    def ajustar(self, tabla: pd.DataFrame):
        raise NotImplementedError

    def parametros(self) -> dict:
        return {}

    def artefactos(self) -> list[dict]:
        return list(self._artefactos)

    def asegurar(self, tau: pd.Timestamp) -> None:
        """Reajusta si toca. Un ``tau`` anterior al último ajuste se rechaza: el modelo
        vigente usó datos posteriores a ese instante (el walk-forward solo avanza)."""
        if self._t_ajuste is not None and tau < self._t_ajuste:
            raise ProtocolError(
                f"{self.nombre}: tau {iso_utc(tau)} anterior al último ajuste "
                f"{iso_utc(self._t_ajuste)} (el walk-forward no puede retroceder)"
            )
        if not self.cadencia.toca(self._t_ajuste, tau):
            return
        self._t_ajuste = tau
        tabla = self.tabla(tau)
        if len(tabla) and (tabla["disponible"] > tau).any():
            raise VaultLocked(
                f"{self.nombre}: la tabla de entrenamiento usa datos posteriores a tau"
            )
        if len(tabla) < self.min_filas:
            self.modelo = None
            self._artefactos.append(
                {
                    "componente": self.nombre,
                    "tau": iso_utc(tau),
                    "filas": len(tabla),
                    "modelo": None,
                }
            )
            return
        inicio = tabla["ts_utc"].min()
        fin = tabla["ts_utc"].max() + pd.Timedelta("1h")
        problemas = provenance.range_problems(
            inicio, fin, self.ctx.zones, entrenamiento_vivo=self.ctx.artefactos_dir is None
        )
        if problemas:
            raise VaultLocked(f"{self.nombre}: {'; '.join(problemas)}")
        self.modelo = self.ajustar(tabla)
        self._registrar(tau, tabla, inicio, fin)

    def _registrar(self, tau, tabla, inicio, fin) -> None:
        info = {
            "componente": self.nombre,
            "tau": iso_utc(tau),
            "filas": len(tabla),
            "rango_datos": [iso_utc(inicio), iso_utc(fin)],
            "hash_entradas": provenance.hash_frame(tabla.reset_index(drop=True)),
            "codigo_sha256": hash_codigo(self),
            "cadencia": self.cadencia.como_dict(),
            "parametros": self.parametros(),
        }
        d = self.ctx.artefactos_dir
        if d is not None and hasattr(self.modelo, "booster_"):
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{self.nombre}_{tau.strftime('%Y%m%dT%H%M')}.txt"
            self.modelo.booster_.save_model(str(path))
            provenance.write_manifest(
                path,
                inicio=inicio,
                fin=fin,
                hash_entradas=info["hash_entradas"],
                repo=self.ctx.repo,
                motivo=f"reentrenamiento walk-forward de {self.nombre}",
                zones=self.ctx.zones,
                extra={k: info[k] for k in ("tau", "filas", "codigo_sha256", "cadencia")},
            )
            info["artefacto"] = path.name
        self._artefactos.append(info)


# --- LightGBM ---------------------------------------------------------------------------

#: Hiperparámetros congelados en Pulso (tuning en su propio Desarrollo, 01/12/2026), NO
#: ajustados con datos de marea: modelo poco profundo y muy regularizado.
LGBM_PULSO: dict = {
    "n_estimators": 150,
    "learning_rate": 0.05,
    "num_leaves": 4,
    "min_child_samples": 300,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "reg_lambda": 30.0,
}


class ModeloLGBM:
    """LightGBM con la API nativa (sin scikit-learn); ``booster_`` se guarda como artefacto."""

    def __init__(self, params: dict, objetivo: str, semilla: int) -> None:
        p = dict(params)
        self.n_arboles = int(p.pop("n_estimators", 100))
        alias = {"subsample": "bagging_fraction", "subsample_freq": "bagging_freq"}
        alias |= {"colsample_bytree": "feature_fraction", "reg_lambda": "lambda_l2"}
        alias |= {"min_child_samples": "min_data_in_leaf"}
        self.params = {alias.get(k, k): v for k, v in p.items()} | {
            "objective": objetivo,
            "seed": semilla,
            "deterministic": True,
            "force_row_wise": True,
            "num_threads": 1,
            "verbose": -1,
        }
        self.booster_ = None
        self.columnas: list[str] = []

    def fit(self, x: pd.DataFrame, y) -> ModeloLGBM:
        import lightgbm

        self.columnas = list(x.columns)
        datos = lightgbm.Dataset(x.astype(float), label=np.asarray(y, dtype=float))
        self.booster_ = lightgbm.train(self.params, datos, num_boost_round=self.n_arboles)
        return self

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        return self.booster_.predict(x[self.columnas].astype(float))


def lgbm(params: dict, objetivo: str = "regression_l1", semilla: int = 20261214) -> ModeloLGBM:
    return ModeloLGBM(params, objetivo, semilla)
