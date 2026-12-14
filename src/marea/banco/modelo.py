"""Banco congelado: lectura de los YAML, sensibilidades y funciones de tarifa y calendario.

``load_banco(cliente, cambios)`` devuelve un ``Banco`` inmutable. ``cambios`` aplica una
sensibilidad predefinida (claves con ruta, p. ej. ``comunes.bateria.rte``); el hash del
banco no cambia (identifica la versión), y los cambios quedan en ``Banco.cambios``.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from marea.banco import bloqueo
from marea.config import TZ_LOCAL
from marea.fv import PlantaFV

PERIODOS = 6


# --- Componentes -----------------------------------------------------------------


@dataclass(frozen=True)
class Bateria:
    capacidad_kwh: float
    potencia_kw: float
    soc_min: float
    soc_max: float
    soc_inicial: float
    rte: float
    coste_desgaste_eur_kwh: float

    @property
    def eta_c(self) -> float:
        return math.sqrt(self.rte)

    @property
    def eta_d(self) -> float:
        return math.sqrt(self.rte)

    @property
    def e_min(self) -> float:
        return self.soc_min * self.capacidad_kwh

    @property
    def e_max(self) -> float:
        return self.soc_max * self.capacidad_kwh

    @property
    def e_inicial(self) -> float:
        return self.soc_inicial * self.capacidad_kwh


@dataclass(frozen=True)
class Frio:
    consigna_c: float
    t_min: float
    t_max: float
    capacidad_kwh_k: float
    ua_kw_k: float
    carga_interna_kw: float
    carga_interna_laborable_kw: float
    horas_laborables: tuple[int, int]
    compresor_kw: float
    factor_carnot: float
    t_evap_c: float
    t_cond_min_c: float
    salto_cond_k: float

    def cop(self, t_ext: np.ndarray) -> np.ndarray:
        t_evap = self.t_evap_c + 273.15
        t_cond = np.maximum(np.asarray(t_ext, dtype=float) + self.salto_cond_k, self.t_cond_min_c)
        return self.factor_carnot * t_evap / (t_cond + 273.15 - t_evap)

    def carga_interna(self, hora_local: np.ndarray, laborable: np.ndarray) -> np.ndarray:
        h0, h1 = self.horas_laborables
        extra = laborable & (hora_local >= h0) & (hora_local < h1)
        return self.carga_interna_kw + self.carga_interna_laborable_kw * extra


@dataclass(frozen=True)
class Flota:
    n: int
    bateria_kwh: float
    cargador_kw: float
    rendimiento: float
    llegada_h: dict
    salida_h: dict
    energia_kwh: dict


@dataclass(frozen=True)
class Cliente:
    nombre: str
    descripcion: str
    potencias_contratadas_kw: tuple[float, ...]
    planta: PlantaFV
    limite_vertido_kw: float
    bateria: Bateria
    carga_base_serie: str
    carga_base_media_kw: float
    frio: Frio | None
    flota: Flota | None


@dataclass(frozen=True)
class Precios:
    margen_eur_kwh: float
    ajustes_eur_kwh: float
    coef_perdidas: float
    delta_exc_eur_kwh: float
    suelo_cero: bool
    tope_mensual: bool
    carga_bateria_sin_peajes: bool  # escenario rd1063

    def energia(self, omie_eur_kwh: np.ndarray) -> np.ndarray:
        """Parte de energía del precio de compra (sin peajes ni cargos)."""
        o = np.asarray(omie_eur_kwh, dtype=float)
        return (o + self.ajustes_eur_kwh) * (1 + self.coef_perdidas) + self.margen_eur_kwh

    def excedente(self, omie_eur_kwh: np.ndarray) -> np.ndarray:
        p = np.asarray(omie_eur_kwh, dtype=float) - self.delta_exc_eur_kwh
        return np.maximum(p, 0.0) if self.suelo_cero else p


@dataclass(frozen=True)
class Vigencia:
    desde: date
    hasta: date
    energia: np.ndarray  # total peaje + cargo, EUR/kWh por periodo
    potencia: np.ndarray  # EUR/kW·año por periodo


class Calendario:
    def __init__(self, raw: dict) -> None:
        self.tipo_por_mes: dict[int, str] = {}
        for temporada, meses in raw["temporadas"].items():
            for m in meses:
                self.tipo_por_mes[int(m)] = raw["tipo_laborable_por_temporada"][temporada]
        self.temporada_por_mes = {
            int(m): t for t, meses in raw["temporadas"].items() for m in meses
        }
        self.tabla: dict[str, np.ndarray] = {}
        for tipo, periodos in raw["horas_laborables"].items():
            horas = np.zeros(24, dtype=np.int8)
            for nombre, tramos in periodos.items():
                for h0, h1 in tramos:
                    horas[h0:h1] = int(nombre[1:])
            if (horas == 0).any():
                raise ValueError(f"Calendario: el tipo {tipo} no cubre las 24 h")
            self.tabla[tipo] = horas
        self.festivos = frozenset(raw["festivos_nacionales_fijos"])

    def laborable(self, local: pd.DatetimeIndex) -> np.ndarray:
        """Lunes a viernes no festivos nacionales de fecha fija."""
        mmdd = np.array(local.strftime("%m-%d"))
        return (np.asarray(local.day_of_week) < 5) & ~np.isin(mmdd, list(self.festivos))

    def periodo(self, ts_utc: pd.DatetimeIndex) -> np.ndarray:
        """Periodo 3.0TD (1..6) de cada instante (inicio del cuarto), en hora de España."""
        local = pd.DatetimeIndex(ts_utc).tz_convert(TZ_LOCAL)
        lab = self.laborable(local)
        out = np.full(len(local), 6, dtype=np.int8)
        horas = np.asarray(local.hour)
        meses = np.asarray(local.month)
        for m in range(1, 13):
            sel = lab & (meses == m)
            out[sel] = self.tabla[self.tipo_por_mes[m]][horas[sel]]
        return out


class Tarifa:
    def __init__(self, raw: dict) -> None:
        self.vigencias = [
            Vigencia(
                desde=_fecha(v["desde"]),
                hasta=_fecha(v["hasta"]),
                energia=np.add(v["peaje_energia"], v["cargo_energia"]),
                potencia=np.add(v["peaje_potencia"], v["cargo_potencia"]),
            )
            for v in raw["vigencias"]
        ]
        self.vigencias.sort(key=lambda v: v.desde)

    def vigencia(self, d: date) -> Vigencia:
        for v in self.vigencias:
            if v.desde <= d <= v.hasta:
                return v
        raise ValueError(f"Sin tarifa 3.0TD vigente el {d} en el banco")

    def energia(self, ts_utc: pd.DatetimeIndex, periodo: np.ndarray) -> np.ndarray:
        """Peaje + cargo de energía (EUR/kWh) de cada cuarto según su día local."""
        dias = pd.DatetimeIndex(ts_utc).tz_convert(TZ_LOCAL).date
        out = np.empty(len(dias))
        for d in np.unique(dias):
            sel = dias == d
            out[sel] = self.vigencia(d).energia[np.asarray(periodo)[sel] - 1]
        return out

    def coste_potencia(self, dias: list[date], potencias_kw: tuple[float, ...]) -> float:
        """Término de potencia (fijo, fuera de la métrica) de los días dados, EUR."""
        p = np.asarray(potencias_kw, dtype=float)
        return float(sum((self.vigencia(d).potencia * p).sum() / 365.0 for d in dias))


def _fecha(v: object) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


# --- Banco -----------------------------------------------------------------------


@dataclass(frozen=True)
class Banco:
    version: str
    sha256: str
    cliente: Cliente
    precios: Precios
    calendario: Calendario
    tarifa: Tarifa
    reglas: dict
    liquidacion: dict
    escenario: str = "base"
    cambios: dict = field(default_factory=dict)

    def peaje_compra(self, ts_utc: pd.DatetimeIndex, periodo: np.ndarray) -> np.ndarray:
        return self.tarifa.energia(ts_utc, periodo)


def leer_raw(directorio: Path | None = None) -> dict:
    """Todos los YAML del banco en un único diccionario (clave = nombre del archivo)."""
    raw = {}
    for path in bloqueo.archivos(directorio):
        raw[path.stem] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw


def _set_ruta(raw: dict, ruta: str, valor: object) -> None:
    partes = ruta.split(".")
    if partes[0] == "comunes":
        partes = ["clientes", "comunes", *partes[1:]]
    if partes == ["clientes", "comunes", "bateria", "ventana_soc"]:
        raw["clientes"]["comunes"]["bateria"]["soc_min"] = float(valor[0])
        raw["clientes"]["comunes"]["bateria"]["soc_max"] = float(valor[1])
        return
    if partes == ["precios", "margen_mas_ajustes_eur_kwh"]:
        compra = raw["precios"]["compra"]
        total = compra["margen_eur_kwh"] + compra["ajustes_eur_kwh"]
        compra["margen_eur_kwh"] = float(valor) * compra["margen_eur_kwh"] / total
        compra["ajustes_eur_kwh"] = float(valor) * compra["ajustes_eur_kwh"] / total
        return
    nodo = raw
    for p in partes[:-1]:
        if p not in nodo:
            raise KeyError(f"Sensibilidad desconocida: {ruta}")
        nodo = nodo[p]
    if partes[-1] not in nodo:
        raise KeyError(f"Sensibilidad desconocida: {ruta}")
    nodo[partes[-1]] = valor


def _cliente(raw: dict, nombre: str) -> Cliente:
    comunes = raw["clientes"]["comunes"]
    if nombre not in raw["clientes"]["clientes"]:
        raise KeyError(f"Cliente {nombre!r} no está en el banco")
    c = raw["clientes"]["clientes"][nombre]
    fv = {**comunes["fv"], **c.get("fv", {})}
    ubic = comunes["ubicacion"]
    planta = PlantaFV(
        lat=ubic["lat"],
        lon=ubic["lon"],
        kwp=fv["kwp"],
        inclinacion=fv["inclinacion"],
        azimut=fv["azimut"],
        perdidas=fv["perdidas"],
        coef_temp=fv["coef_temp"],
        inversor_kw=fv["inversor_kw"],
        altitud=ubic["altitud_m"],
    )
    b = comunes["bateria"]
    bateria = Bateria(
        capacidad_kwh=b["capacidad_kwh"],
        potencia_kw=b["potencia_kw"],
        soc_min=b["soc_min"],
        soc_max=b["soc_max"],
        soc_inicial=b["soc_inicial"],
        rte=b["rte"],
        coste_desgaste_eur_kwh=b["coste_desgaste_eur_kwh"],
    )
    frio = None
    if c.get("frio"):
        f = comunes["frio"]
        frio = Frio(
            consigna_c=f["consigna_c"],
            t_min=f["limites_c"][0],
            t_max=f["limites_c"][1],
            capacidad_kwh_k=f["capacidad_termica_kwh_k"],
            ua_kw_k=f["ua_kw_k"],
            carga_interna_kw=f["carga_interna_kw"],
            carga_interna_laborable_kw=f["carga_interna_laborable_kw"],
            horas_laborables=tuple(f["horas_laborables"]),
            compresor_kw=f["compresor_kw"],
            factor_carnot=f["cop"]["factor_carnot"],
            t_evap_c=f["cop"]["t_evap_c"],
            t_cond_min_c=f["cop"]["t_cond_min_c"],
            salto_cond_k=f["cop"]["salto_cond_k"],
        )
    flota = None
    if c.get("flota"):
        fl = comunes["flota"]
        flota = Flota(
            n=fl["n_furgonetas"],
            bateria_kwh=fl["bateria_kwh"],
            cargador_kw=fl["cargador_kw"],
            rendimiento=fl["rendimiento"],
            llegada_h=fl["llegada_h"],
            salida_h=fl["salida_h"],
            energia_kwh=fl["energia_kwh"],
        )
    return Cliente(
        nombre=nombre,
        descripcion=c["descripcion"],
        potencias_contratadas_kw=tuple(float(x) for x in c["potencias_contratadas_kw"]),
        planta=planta,
        limite_vertido_kw=float(comunes["limite_vertido_kw"]),
        bateria=bateria,
        carga_base_serie=comunes["carga_base"]["serie"],
        carga_base_media_kw=float(comunes["carga_base"]["media_kw"]),
        frio=frio,
        flota=flota,
    )


def construir(
    raw: dict, *, cliente: str, escenario: str, sha256: str, cambios: dict | None = None
) -> Banco:
    raw = copy.deepcopy(raw)
    for ruta, valor in (cambios or {}).items():
        _set_ruta(raw, ruta, valor)
    pr = raw["precios"]
    if escenario not in pr["escenarios"]:
        raise KeyError(f"Escenario {escenario!r} no está en el banco")
    esc = pr["escenarios"][escenario] or {}
    precios = Precios(
        margen_eur_kwh=pr["compra"]["margen_eur_kwh"],
        ajustes_eur_kwh=pr["compra"]["ajustes_eur_kwh"],
        coef_perdidas=pr["compra"]["coef_perdidas"],
        delta_exc_eur_kwh=pr["excedentes"]["delta_eur_kwh"],
        suelo_cero=bool(pr["excedentes"]["suelo_cero"]),
        tope_mensual=bool(pr["excedentes"]["tope_mensual"]),
        carga_bateria_sin_peajes=bool(esc.get("carga_bateria_sin_peajes", False)),
    )
    versiones = {v.get("version") for v in raw.values() if isinstance(v, dict)}
    if len(versiones) != 1:
        raise ValueError(f"Archivos del banco con versiones distintas: {versiones}")
    return Banco(
        version=versiones.pop(),
        sha256=sha256,
        cliente=_cliente(raw, cliente),
        precios=precios,
        calendario=Calendario(raw["calendario"]),
        tarifa=Tarifa(raw["tarifa"]),
        reglas=raw["reglas"],
        liquidacion=raw["liquidacion"],
        escenario=escenario,
        cambios=dict(cambios or {}),
    )


def load_banco(
    cliente: str = "mixto",
    *,
    cambios: dict | None = None,
    escenario: str = "base",
    directorio: Path | None = None,
) -> Banco:
    """Banco de la versión en ``directorio`` (por defecto banco-v1); verifica su bloqueo."""
    bloqueo.verify_lock(directorio)
    return construir(
        leer_raw(directorio),
        cliente=cliente,
        escenario=escenario,
        sha256=bloqueo.hash_banco(directorio),
        cambios=cambios,
    )
