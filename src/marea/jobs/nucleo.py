"""Piezas comunes del vivo: modo de datos, controlador por días, estado y planes.

Dos modos:

- ``vivo``: cliente simulado con la semilla SECRETA (rol ``vivo``) y series del puente y del
  vivo. Todo se lee dentro del permiso del proceso en vivo (``_live_process_access``), que
  abre el puente. La caja solo se abre con ``Modo.para_entrenar()`` (permiso
  ``vivo_entrenamiento``, aprobado por Marco el 15/12/2026): para entrenar y alimentar
  previsores al planificar, nunca para puntuar ni medir (``score_live`` lo prohíbe).
- ``simulado``: ensayo sobre un día de Desarrollo con la semilla ``dev`` (sin secretos).

El planificador nunca conoce el estado real del cliente en ``tau``: ERA5 (FV real) llega
con ~6 días de retraso. Lo estima así (generaliza el paso 1 del backtest, PROTOCOLO §0.7):
parte del último estado REAL que calculó la puntuación (instante R), simula de R a ``tau``
con lo observado entonces (precio, consumo, llegadas de furgonetas; la FV y la temperatura
aún sin ERA5 las rellena el previsor) aplicando los planes sellados (o la regla C en los
días de respaldo), y de ``tau`` a las 00:00 de D con previsiones. Sin estado real todavía,
R = 00:00 del primer día de la versión con el estado inicial del banco (igual que puntúa).
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta

import numpy as np
import pandas as pd

from marea.backtest.datos import COLUMNAS, FuenteDatos
from marea.banco import Banco
from marea.config import TZ_LOCAL
from marea.data.loader import DataLoader, _live_process_access, _live_training_access
from marea.errors import ProtocolError
from marea.forecast.base import Contexto
from marea.jobs import horario
from marea.lines.controladores import ControladorPlan, ReglaC, ReglaC2
from marea.lines.lineas import _entradas, estado_inicial_estimado, saldo_mensual
from marea.protocol.zones import Zones
from marea.sim.fisica import Estado, EstadoVE, Simulador, estado_inicial
from marea.timeutils import iso_utc, local_midnight_utc

SERIE_CONSUMO_VIVO = "consumo_base_vivo"
MARGEN_DIAS = 16
MAX_HUECO_ESTADO_DIAS = 18  # más días sin estado real: el plan falla y manda el respaldo
DECIMALES = 6


class TarifaNoVigente(ProtocolError):
    """No hay tarifa 3.0TD en el banco para el día pedido (p. ej. 2027 antes de banco-v2)."""


@dataclass(frozen=True)
class Modo:
    nombre: str  # vivo | simulado
    zones: Zones
    # Permiso vivo_entrenamiento (aprobado por Marco, 15/12/2026): leer caja y puente SOLO
    # para entrenar y alimentar previsores. Nunca en la puntuación ni en métricas.
    entrenamiento: bool = False

    def __post_init__(self) -> None:
        if self.nombre not in ("vivo", "simulado"):
            raise ValueError(f"Modo desconocido {self.nombre!r}")
        if self.entrenamiento and self.nombre != "vivo":
            raise ValueError("vivo_entrenamiento solo existe en modo vivo")

    def para_entrenar(self) -> Modo:
        """El mismo modo con el permiso de entrenamiento (en simulado no cambia nada)."""
        return replace(self, entrenamiento=True) if self.nombre == "vivo" else self

    @property
    def semilla(self) -> str:
        return "vivo" if self.nombre == "vivo" else "dev"

    @property
    def series(self) -> dict | None:
        return {"consumo": SERIE_CONSUMO_VIVO} if self.nombre == "vivo" else None

    @property
    def inicio(self) -> pd.Timestamp:
        """Primer instante que el modo puede leer (con entrenamiento: toda la historia)."""
        z = "puente" if self.nombre == "vivo" and not self.entrenamiento else "pre_entrenamiento"
        return self.zones.zonas[z].start_utc

    @property
    def limite(self) -> pd.Timestamp | None:
        return None if self.nombre == "vivo" else self.zones.zonas["desarrollo"].end_utc

    @contextmanager
    def permiso(self):
        if self.nombre != "vivo":
            yield
            return
        with _live_process_access("vivo"):
            if self.entrenamiento:
                with _live_training_access("vivo_entrenamiento"):
                    yield
            else:
                yield

    def comprobar_dia(self, dia: date) -> None:
        m0 = local_midnight_utc(dia)
        if self.nombre == "simulado":
            dev = self.zones.zonas["desarrollo"]
            if not (dev.inicio < dia <= dev.fin - timedelta(days=1)):
                raise ProtocolError(f"El modo simulado solo planifica días de Desarrollo: {dia}")
        elif m0 <= self.zones.zonas["puente"].start_utc:
            raise ProtocolError(f"El vivo no planifica días anteriores al puente: {dia}")

    def zona(self, dia: date) -> str:
        return self.zones.zone_of(local_midnight_utc(dia))


class ContextoVivo(Contexto):
    """Contexto de los previsores con el histórico recortado al inicio del modo."""

    inicio_modo: pd.Timestamp | None = None

    @property
    def desde(self) -> pd.Timestamp:
        base = super().desde
        return base if self.inicio_modo is None else max(base, self.inicio_modo)


def comprobar_tarifa(banco: Banco, dia: date) -> None:
    try:
        banco.tarifa.vigencia(dia)
        banco.tarifa.vigencia(dia + timedelta(days=1))  # la ventana del plan es D, D+1
    except ValueError as exc:
        raise TarifaNoVigente(
            f"No hay tarifa vigente en el banco {banco.version} para {dia} o {dia + timedelta(1)}:"
            " hace falta una versión nueva del banco (peajes del BOE)."
        ) from exc


def fuente(
    banco: Banco, loader: DataLoader, modo: Modo, desde: pd.Timestamp, fin: pd.Timestamp
) -> FuenteDatos:
    """FuenteDatos que nunca pide nada anterior al inicio del modo (puente en vivo)."""
    margen = int(min(MARGEN_DIAS, max((desde - modo.inicio) / pd.Timedelta(days=1), 0)))
    return FuenteDatos(
        banco,
        loader,
        inicio=desde,
        fin=fin,
        limite=modo.limite,
        series=modo.series,
        semilla=modo.semilla,
        margen_dias=margen,
    )


# --- controlador por días ---------------------------------------------------------------


class ControladorDias:
    """Aplica el plan sellado de cada día local; sin plan (respaldo), la regla C."""

    def __init__(self, banco: Banco, planes: dict[date, dict | None]) -> None:
        self.banco = banco
        self.ctrl = {d: controlador_de(banco, p) for d, p in planes.items()}
        self.respaldo = ReglaC(banco)

    def _c(self, k, ent):
        return self.ctrl.get(ent.ts[k].tz_convert(TZ_LOCAL).date(), self.respaldo)

    def cargas(self, k, ent, estado):
        return self._c(k, ent).cargas(k, ent, estado)

    def bateria(self, k, ent, estado, neto_kw):
        return self._c(k, ent).bateria(k, ent, estado, neto_kw)

    def limite_fv(self, k, ent, estado):
        f = getattr(self._c(k, ent), "limite_fv", None)
        return None if f is None else f(k, ent, estado)


class ReglaC2Sellada(ReglaC2):
    """C2 con los cuartos de carga y descarga ya decididos y sellados."""

    def __init__(self, banco: Banco, carga: list[str], descarga: list[str]) -> None:
        super().__init__(banco, precios=lambda dia: pd.Series(dtype=float))
        self.fijos = ({pd.Timestamp(t) for t in carga}, {pd.Timestamp(t) for t in descarga})

    def _conjuntos(self, k, ent):
        return self.fijos


def consignas(plan: dict) -> pd.DataFrame:
    c = plan["consignas"]
    idx = pd.DatetimeIndex(pd.to_datetime(c["ts_utc"], utc=True))
    return pd.DataFrame({k: v for k, v in c.items() if k != "ts_utc"}, index=idx)


def controlador_de(banco: Banco, plan: dict | None):
    if plan is None or plan["tipo"] == "regla_C":
        return ReglaC(banco)
    if plan["tipo"] == "regla_C2":
        return ReglaC2Sellada(banco, plan["carga"], plan["descarga"])
    return ControladorPlan(consignas(plan))


# --- estado ---------------------------------------------------------------------------------


def estado_a_dict(est: Estado) -> dict:
    return {
        "e_bat": est.e_bat,
        "t_frio": est.t_frio,
        "ve": {str(v): [iso_utc(e.salida), e.restante_kwh] for v, e in sorted(est.ve.items())},
    }


def estado_de_dict(d: dict) -> Estado:
    ve = {
        int(v): EstadoVE(pd.Timestamp(s).tz_convert("UTC"), float(r))
        for v, (s, r) in d["ve"].items()
    }
    return Estado(float(d["e_bat"]), None if d["t_frio"] is None else float(d["t_frio"]), ve)


def _redondear(a) -> list:
    return [round(float(x), DECIMALES) for x in np.asarray(a, dtype=float)]


def hash_entradas(vista: pd.DataFrame, extra: dict) -> str:
    """Hash de lo que vio el planificador en ``tau`` (vista ``as_of``) y de su configuración."""
    df = vista[list(COLUMNAS)].round(DECIMALES)
    h = hashlib.sha256()
    h.update(pd.util.hash_pandas_object(df, index=True).to_numpy().tobytes())
    h.update(json.dumps(extra, sort_keys=True, default=str).encode("utf-8"))
    return h.hexdigest()


# --- planes de las líneas de reglas ----------------------------------------------------------


def plan_regla(linea: str, banco: Banco, fd: FuenteDatos, dia: date) -> dict:
    """Plan sellable de C (la regla fija del banco) o C2 (cuartos elegidos con precios de D)."""
    t = horario.tau(dia)
    vista = fd.vista(t)
    base = {
        "formato": 1,
        "dia": dia.isoformat(),
        "version": linea,
        "tau_utc": iso_utc(t),
        "banco_sha256": banco.sha256,
        "entradas_sha256": hash_entradas(vista, {"linea": linea}),
    }
    if linea == "C":
        return {**base, "tipo": "regla_C", "regla": banco.reglas["regla_C"]}
    if linea != "C2":
        raise KeyError(linea)
    m0, m1 = local_midnight_utc(dia), local_midnight_utc(dia + timedelta(days=1))
    omie = vista["omie"].loc[m0 : m1 - pd.Timedelta("1ns")]
    if omie.isna().any() or len(omie) == 0:
        raise ProtocolError(f"Precios de {dia} no publicados en tau ({iso_utc(t)})")
    idx = pd.DatetimeIndex(omie.index)
    precios = pd.Series(
        banco.precios.energia(omie.to_numpy())
        + banco.tarifa.energia(idx, banco.calendario.periodo(idx)),
        index=idx,
    )
    regla = ReglaC2(banco, precios=lambda _d: precios)
    ent = _entradas(banco, pd.DataFrame({c: np.zeros(len(idx)) for c in COLUMNAS}, index=idx))
    carga, descarga = regla._conjuntos(0, ent)
    return {
        **base,
        "tipo": "regla_C2",
        "carga": sorted(iso_utc(x) for x in carga),
        "descarga": sorted(iso_utc(x) for x in descarga),
    }


# --- plan del optimizador --------------------------------------------------------------------


@dataclass
class EstadoReal:
    """Último estado real simulado por la puntuación (instante R) y saldos del mes."""

    instante: pd.Timestamp
    estado: Estado
    saldos_mes: dict[str, tuple[float, float]]

    @classmethod
    def desde_dict(cls, d: dict) -> EstadoReal:
        return cls(
            pd.Timestamp(d["instante_utc"]).tz_convert("UTC"),
            estado_de_dict(d["estado"]),
            {k: (float(a), float(b)) for k, (a, b) in d.get("saldos_mes", {}).items()},
        )


def _ventana_observada(fd: FuenteDatos, previsor, t: pd.Timestamp, r: pd.Timestamp) -> pd.DataFrame:
    """Lo observado en [r, t) tal y como se veía en ``t``; lo que falta, del previsor."""
    obs = fd.vista(t)[list(COLUMNAS)].loc[r : t - pd.Timedelta("1ns")]
    idx = pd.date_range(r, t, freq="15min", inclusive="left")
    obs = obs.reindex(idx)
    if obs.isna().any().any():
        prev = previsor.series(t, r, t)
        obs = obs.fillna(prev)
    return obs


def estimar_estado(
    banco: Banco,
    fd: FuenteDatos,
    previsor,
    dia: date,
    real: EstadoReal | None,
    primer_dia: date,
    planes: dict[date, dict | None],
) -> tuple[Estado, dict | None]:
    """Estado estimado a las 00:00 de ``dia`` con lo sabido en ``tau`` y saldo del mes."""
    t = horario.tau(dia)
    m0 = local_midnight_utc(dia)
    sim = Simulador(banco)
    ses = fd.sesiones_reales()
    if real is None:
        r = local_midnight_utc(primer_dia)
        real = EstadoReal(r, estado_inicial(banco, ses, r), {})
    if real.instante >= t:  # primer día de la versión: convención del banco
        return estado_inicial_estimado(banco, fd, previsor, t, m0, real.estado), None
    if (t - real.instante) > pd.Timedelta(days=MAX_HUECO_ESTADO_DIAS):
        raise ProtocolError(f"Estado real demasiado antiguo ({iso_utc(real.instante)}): respaldo")
    # 1) De R a tau con lo observado y los planes sellados -> foto estimada en tau.
    obs = _ventana_observada(fd, previsor, t, real.instante)
    ent = _entradas(banco, obs)
    llegadas = [s for s in ses if s.llegada < t]
    res = sim.ejecutar(ent, llegadas, real.estado.copia(), ControladorDias(banco, planes))
    foto = res.estado
    # 2) De tau a las 00:00 de D con previsiones y el plan del día D-1 (§0.7).
    est = previsor.estado_observado(t, foto)
    ent_r = _entradas(banco, previsor.series(t, t, m0))
    ses_r = previsor.sesiones(t, t, m0)
    est0 = sim.ejecutar(ent_r, ses_r, est, ControladorDias(banco, planes)).estado
    return est0, {"registros": res.registros, "saldos": real.saldos_mes}


def saldo_mes(info: dict | None, t: pd.Timestamp, m0, m2) -> dict | None:
    """Saldo causal del mes: lo simulado de R a tau (``saldo_mensual``) + lo anterior a R."""
    if info is None:
        return None
    out = saldo_mensual(info["registros"], t, m0, m2)
    for mes, (e, b) in info["saldos"].items():
        if mes in out:
            out[mes] = (out[mes][0] + e, out[mes][1] + b)
    return out or None


@contextmanager
def en_modo(modo: Modo):
    with modo.permiso():
        yield
