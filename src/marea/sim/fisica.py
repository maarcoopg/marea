"""Simulador de ejecución en cuartos de hora con la física del banco.

En cada cuarto: llegan/salen furgonetas, el controlador pide consignas (frío y flota;
después la batería, conociendo la demanda neta real), y el simulador las aplica con los
datos REALES recortando lo imposible:

- Frío (1 nodo, Euler explícito): ``T' = T + dt/C·(Q_int + UA·(T_ext - T) - COP·P)``. Si la
  consigna sacaría T de [t_min, t_max], se corrige la potencia (dentro de 0..máx).
- Flota: cada furgoneta conectada carga su consigna (0..cargador), sin pasar de lo que le
  falta; si con la potencia máxima ya no llegaría a la salida, carga forzada.
- Batería en AC: una sola consigna con signo (nunca carga y descarga a la vez). RTE
  repartida: entra ``P·dt·eta_c`` y sale ``P·dt/eta_d``. SoC en [soc_min, soc_max].
  Nunca exporta: la descarga se limita a la demanda neta.
- Red: importación ≤ potencia contratada del periodo (se reduce carga de batería, flota no
  forzada y frío hasta su mínimo; si aun así no basta se anota ``exceso_kw``); vertido ≤
  límite (se recorta FV). La red cubre todas las desviaciones.

Balance en cada cuarto: ``imp - exp = base + frio + ve + carga - descarga - fv_usada``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import pandas as pd

from marea.banco import Banco
from marea.sim.entradas import CUARTO, DT_H, Entradas
from marea.sim.flota import Sesion

EPS = 1e-9


@dataclass
class EstadoVE:
    salida: pd.Timestamp
    restante_kwh: float  # lado batería del vehículo


@dataclass
class Estado:
    e_bat: float  # kWh almacenados
    t_frio: float | None
    ve: dict[int, EstadoVE] = field(default_factory=dict)

    def copia(self) -> Estado:
        return Estado(
            self.e_bat,
            self.t_frio,
            {k: EstadoVE(v.salida, v.restante_kwh) for k, v in self.ve.items()},
        )


def estado_inicial(banco: Banco, sesiones: Iterable[Sesion], inicio: pd.Timestamp) -> Estado:
    """Inicio de periodo (banco): SoC inicial, consigna, furgonetas ya llegadas sin cargar."""
    cli = banco.cliente
    ve = {
        s.van: EstadoVE(s.salida, s.energia_kwh) for s in sesiones if s.llegada < inicio < s.salida
    }
    t = cli.frio.consigna_c if cli.frio is not None else None
    return Estado(cli.bateria.e_inicial, t, ve)


class Controlador(Protocol):
    def cargas(self, k: int, ent: Entradas, estado: Estado) -> tuple[float, dict[int, float]]:
        """Consigna del compresor (kW eléctricos) y de cada furgoneta conectada (kW AC)."""
        ...

    def bateria(self, k: int, ent: Entradas, estado: Estado, neto_kw: float) -> float:
        """Consigna de la batería (kW AC, + carga, - descarga); ``neto_kw`` = demanda - FV."""
        ...

    # Opcional: ``limite_fv(k, ent, estado) -> float | None`` (tope de FV; None = sin tope).


@dataclass
class ResultadoSim:
    registros: pd.DataFrame
    estado: Estado
    instantaneas: dict[pd.Timestamp, Estado]
    ve_incumplida_kwh: float


COLUMNAS = [
    "base_kw",
    "fv_kw",
    "fv_usada_kw",
    "frio_kw",
    "t_frio",
    "ve_kw",
    "ve_forzada_kw",
    "carga_kw",
    "descarga_kw",
    "e_bat",
    "imp_kw",
    "exp_kw",
    "exceso_kw",
    "sp_bat_kw",
    "sp_frio_kw",
    "sp_ve_kw",
]


class Simulador:
    def __init__(self, banco: Banco) -> None:
        self.banco = banco
        self.cli = banco.cliente

    def ejecutar(
        self,
        ent: Entradas,
        sesiones: Iterable[Sesion],
        estado: Estado,
        ctrl: Controlador,
        *,
        instantaneas_en: Iterable[pd.Timestamp] = (),
    ) -> ResultadoSim:
        cli, bat, fr, fl = self.cli, self.cli.bateria, self.cli.frio, self.cli.flota
        estado = estado.copia()
        n = ent.n
        out = {c: np.zeros(n) for c in COLUMNAS}
        llegadas: dict[int, list[Sesion]] = {}
        t0, t_fin = ent.ts[0], ent.ts[-1] + CUARTO
        for s in sesiones:
            if t0 <= s.llegada < t_fin:
                llegadas.setdefault(ent.posicion(s.llegada), []).append(s)
        pedidas = {pd.Timestamp(t).tz_convert("UTC") for t in instantaneas_en}
        fotos: dict[pd.Timestamp, Estado] = {}
        incumplida = 0.0
        e_min, e_max, pb = bat.e_min, bat.e_max, bat.potencia_kw
        eta_c, eta_d = bat.eta_c, bat.eta_d
        lim_exp = cli.limite_vertido_kw
        limite_fv = getattr(ctrl, "limite_fv", None)

        for k in range(n):
            ts = ent.ts[k]
            if ts in pedidas:
                fotos[ts] = estado.copia()
            # --- flota: salidas y llegadas
            for van in [v for v, e in estado.ve.items() if e.salida <= ts]:
                incumplida += max(estado.ve.pop(van).restante_kwh, 0.0)
            for s in llegadas.get(k, ()):
                if s.van in estado.ve:
                    incumplida += max(estado.ve.pop(s.van).restante_kwh, 0.0)
                estado.ve[s.van] = EstadoVE(s.salida, s.energia_kwh)

            sp_frio, sp_ve = ctrl.cargas(k, ent, estado)
            # Recorte voluntario de FV (inversor), p. ej. para comprar a precio negativo.
            lim_fv = limite_fv(k, ent, estado) if limite_fv is not None else None
            fv_disp = ent.fv_kw[k] if lim_fv is None else min(ent.fv_kw[k], max(lim_fv, 0.0))
            # --- frío
            p_frio, p_frio_min = 0.0, 0.0
            if fr is not None:
                c_dt = fr.capacidad_kwh_k / DT_H
                q = ent.q_int[k] + fr.ua_kw_k * (ent.t_ext[k] - estado.t_frio)
                cop = ent.cop[k]
                # potencias que llevan T exactamente a t_max / t_min
                p_lo = (q - (fr.t_max - estado.t_frio) * c_dt) / cop
                p_hi = (q - (fr.t_min - estado.t_frio) * c_dt) / cop
                p_frio_min = min(max(p_lo, 0.0), fr.compresor_kw)
                p_frio_max = max(min(p_hi, fr.compresor_kw), p_frio_min)
                p_frio = min(max(float(sp_frio), p_frio_min), p_frio_max)
            # --- flota
            p_ve: dict[int, float] = {}
            forz: dict[int, float] = {}
            if fl is not None:
                for van, ev in estado.ve.items():
                    rest_ac = max(ev.restante_kwh, 0.0) / fl.rendimiento
                    tras = max((ev.salida - ts) / CUARTO - 1.0, 0.0)
                    f = max(0.0, (rest_ac - fl.cargador_kw * DT_H * tras) / DT_H)
                    tope = min(fl.cargador_kw, rest_ac / DT_H)
                    forz[van] = min(f, tope)
                    p_ve[van] = min(max(float(sp_ve.get(van, 0.0)), forz[van]), tope)
            ve_tot = sum(p_ve.values())
            neto = ent.base_kw[k] + p_frio + ve_tot - fv_disp
            # --- batería
            sp_bat = float(ctrl.bateria(k, ent, estado, neto))
            carga = min(max(sp_bat, 0.0), pb, max(e_max - estado.e_bat, 0.0) / (eta_c * DT_H))
            descarga = min(max(-sp_bat, 0.0), pb, max(estado.e_bat - e_min, 0.0) * eta_d / DT_H)
            descarga = min(descarga, max(neto, 0.0))  # la batería nunca exporta
            # --- red: límite de importación
            g = neto + carga - descarga
            pmax = ent.pmax_imp[k]
            if g > pmax + EPS:
                r = min(carga, g - pmax)
                carga -= r
                g -= r
            if g > pmax + EPS and p_ve:
                for van in sorted(p_ve, key=lambda v: estado.ve[v].salida, reverse=True):
                    r = min(p_ve[van] - forz[van], g - pmax)
                    if r > 0:
                        p_ve[van] -= r
                        g -= r
                ve_tot = sum(p_ve.values())
            if g > pmax + EPS and fr is not None:
                r = min(p_frio - p_frio_min, g - pmax)
                if r > 0:
                    p_frio -= r
                    g -= r
            exceso = max(g - pmax, 0.0)
            # --- vertido: se recorta FV
            fv_usada = fv_disp
            if -g > lim_exp + EPS:
                fv_usada -= -g - lim_exp
                g = -lim_exp
            # --- actualizar estado
            estado.e_bat += (carga * eta_c - descarga / eta_d) * DT_H
            estado.e_bat = min(max(estado.e_bat, e_min), e_max)  # solo redondeo
            if fr is not None:
                q = ent.q_int[k] + fr.ua_kw_k * (ent.t_ext[k] - estado.t_frio)
                estado.t_frio += DT_H / fr.capacidad_kwh_k * (q - ent.cop[k] * p_frio)
            for van, p in p_ve.items():
                estado.ve[van].restante_kwh -= p * DT_H * fl.rendimiento
            row = out
            row["base_kw"][k] = ent.base_kw[k]
            row["fv_kw"][k] = ent.fv_kw[k]
            row["fv_usada_kw"][k] = fv_usada
            row["frio_kw"][k] = p_frio
            row["t_frio"][k] = estado.t_frio if fr is not None else np.nan
            row["ve_kw"][k] = ve_tot
            # Carga forzada = lo que la obligación de salida añade sobre la consigna.
            row["ve_forzada_kw"][k] = sum(
                max(min(forz[v], p_ve[v]) - float(sp_ve.get(v, 0.0)), 0.0) for v in p_ve
            )
            row["carga_kw"][k] = carga
            row["descarga_kw"][k] = descarga
            row["e_bat"][k] = estado.e_bat
            row["imp_kw"][k] = max(g, 0.0)
            row["exp_kw"][k] = max(-g, 0.0)
            row["exceso_kw"][k] = exceso
            row["sp_bat_kw"][k] = sp_bat
            row["sp_frio_kw"][k] = float(sp_frio) if fr is not None else 0.0
            row["sp_ve_kw"][k] = float(sum(sp_ve.values())) if sp_ve else 0.0

        fin = ent.ts[-1] + CUARTO
        if fin in pedidas:
            fotos[fin] = estado.copia()
        reg = pd.DataFrame(out)
        reg.insert(0, "ts_utc", ent.ts)
        reg["periodo"] = ent.periodo
        reg["omie"] = ent.omie
        reg["p_energia"] = ent.p_energia
        reg["peaje"] = ent.peaje
        reg["p_exc"] = ent.p_exc
        return ResultadoSim(reg, estado, fotos, incumplida)
