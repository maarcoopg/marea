"""Fuente de datos del backtest: SOLO a través de ``marea.data.loader`` (nunca la caja).

Lee las series una vez para un rango fijo (la caché del cargador se reutiliza en cada
vista) y las pasa a cuartos de hora:

- precio OMIE (EUR/MWh -> EUR/kWh), repetido en sus cuartos si es horario (``a_paso``);
- FV (kW AC) con pvlib a partir de la meteo observada (``meteo_real``) y la planta del banco;
  conserva el ``available_at`` real de ERA5 (~6 días de retraso), igual en Desarrollo y vivo;
- temperatura exterior (la misma meteo);
- carga base = ``consumo_pu`` x media del banco.

``reales`` es la verdad para el simulador (todas las filas, última versión de cada dato).
``vista(tau)`` usa ``loader.as_of(tau)``: deja en NaN lo que aún no estaba disponible. Solo
cubre la ventana [tau - ``margen_vista_dias``, tau + 3 días) (lo que miran los previsores y
las reglas), para que un backtest de todo Desarrollo no recalcule el rango entero en cada
decisión; se recuerdan las últimas ``MEMO_VISTAS`` vistas.
El rango se recorta a ``limite`` (fin de Desarrollo) para no tocar nunca la caja.
"""

from __future__ import annotations

import hashlib
from datetime import date

import numpy as np
import pandas as pd

from marea.banco import Banco
from marea.data.loader import DataLoader
from marea.data.paso import a_paso
from marea.fv import potencia_fv
from marea.sim.flota import Sesion, generar_sesiones

SERIES = {
    "precio": "omie_precio",
    "meteo": "meteo_real__zaragoza",
    "consumo": "consumo_base_dev",
}
COLUMNAS = ("omie", "base_kw", "fv_kw", "t_ext")
MEMO_VISTAS = 8


class FuenteDatos:
    def __init__(
        self,
        banco: Banco,
        loader: DataLoader,
        *,
        inicio: pd.Timestamp,
        fin: pd.Timestamp,
        limite: pd.Timestamp | None = None,
        series: dict | None = None,
        semilla: str = "dev",
        margen_dias: int = 16,
        margen_vista_dias: int = 20,
    ) -> None:
        self.banco = banco
        self.loader = loader
        self.series = {**SERIES, **(series or {})}
        self.semilla = semilla
        r0 = inicio - pd.Timedelta(days=margen_dias)
        r1 = fin + pd.Timedelta(days=3)
        if limite is not None:
            r1 = min(r1, limite)
        self.rango = (r0, r1)
        self.limite = limite
        self.margen_vista = pd.Timedelta(days=margen_vista_dias)
        self.indice = pd.date_range(r0, r1, freq="15min", inclusive="left", tz="UTC")
        self._memo: dict = {}
        self._sesiones: list[Sesion] | None = None

    # --- lectura -------------------------------------------------------------------

    def _ventana(self, tau: pd.Timestamp | None) -> tuple[pd.Timestamp, pd.Timestamp]:
        if tau is None:
            return self.rango
        r0, r1 = self.rango
        return max(r0, tau - self.margen_vista), min(r1, tau + pd.Timedelta(days=3))

    def _get(self, clave: str, tau: pd.Timestamp | None) -> pd.DataFrame:
        # Se lee siempre el rango completo (caché del cargador) y se recorta después.
        loader = self.loader if tau is None else self.loader.as_of(tau)
        df = loader.get(self.series[clave], *self.rango, latest=True)
        if tau is None:
            return df
        v0, v1 = self._ventana(tau)
        return df[(df["ts_utc"] >= v0) & (df["ts_utc"] < v1)].reset_index(drop=True)

    def _a_cuartos(
        self, df: pd.DataFrame, col: str, resolucion: int | str, indice: pd.DatetimeIndex
    ) -> pd.Series:
        if df.empty:
            return pd.Series(np.nan, index=indice)
        q = a_paso(
            df[["ts_utc", col, *([resolucion] if isinstance(resolucion, str) else [])]],
            resolucion_min=resolucion,
            intensivas=[col],
        )
        s = q.drop_duplicates("ts_utc", keep="last").set_index("ts_utc")[col]
        return s.reindex(indice)

    def _cuartos(self, tau: pd.Timestamp | None) -> pd.DataFrame:
        if tau in self._memo:
            return self._memo[tau]
        v0, v1 = self._ventana(tau)
        indice = self.indice[(self.indice >= v0) & (self.indice < v1)]
        precio = self._get("precio", tau)
        precio = precio.assign(omie=precio["precio_es"] / 1000.0)
        meteo = self._get("meteo", tau)
        consumo = self._get("consumo", tau)
        out = pd.DataFrame(index=indice)
        out["omie"] = self._a_cuartos(precio, "omie", "resolucion_min", indice)
        out["base_kw"] = (
            consumo.drop_duplicates("ts_utc", keep="last")
            .set_index("ts_utc")["consumo_pu"]
            .reindex(indice)
            * self.banco.cliente.carga_base_media_kw
        )
        if meteo.empty:
            out["fv_kw"] = np.nan
            out["t_ext"] = np.nan
        else:
            meteo = meteo.sort_values("ts_utc").reset_index(drop=True)
            fv = potencia_fv(meteo, self.banco.cliente.planta, intervalo="1h")
            meteo = meteo.assign(fv_kw=fv["potencia_kw"].to_numpy())
            out["fv_kw"] = self._a_cuartos(meteo, "fv_kw", 60, indice)
            out["t_ext"] = self._a_cuartos(meteo, "temperature_2m", 60, indice)
        if tau is not None and len(self._memo) >= MEMO_VISTAS:
            self._memo.pop(next(k for k in self._memo if k is not None))
        self._memo[tau] = out
        return out

    def huella_datos(self) -> dict:
        """Hash del contenido de cada serie que usa la fuente en su rango (sin ``as_of``)."""
        from marea.protocol.provenance import hash_frame

        out = {}
        for serie in sorted(self.series.values()):
            df = self.loader.get(serie, *self.rango)
            out[serie] = {"filas": len(df), "sha256": hash_frame(df)}
        h = hashlib.sha256("|".join(f"{k}:{v['sha256']}" for k, v in out.items()).encode())
        return {"sha256": h.hexdigest(), "series": out}

    def reales(self, inicio: pd.Timestamp, fin: pd.Timestamp) -> pd.DataFrame:
        """Verdad para el simulador en [inicio, fin). Error si falta algún dato."""
        df = self._cuartos(None).loc[inicio : fin - pd.Timedelta("1ns")]
        faltan = df[list(COLUMNAS)].isna().sum()
        if faltan.any() or len(df) == 0:
            raise ValueError(f"Datos reales incompletos en [{inicio}, {fin}): {faltan.to_dict()}")
        return df

    def vista(self, tau: pd.Timestamp) -> pd.DataFrame:
        """Ventana alrededor de ``tau`` tal y como se veía entonces (NaN = no disponible)."""
        return self._cuartos(tau)

    def sesiones_reales(self) -> list[Sesion]:
        if self._sesiones is None:
            r0, r1 = self.rango
            self._sesiones = generar_sesiones(
                self.banco,
                _dia(r0),
                _dia(r1),
                semilla=self.semilla,
            )
        return self._sesiones


def _dia(ts: pd.Timestamp) -> date:
    return ts.tz_convert("Europe/Madrid").date()
