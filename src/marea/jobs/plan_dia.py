"""Plan del día D para UNA versión congelada (optimizador con los previsores de su config).

Se ejecuta con el código de la etiqueta git de la versión (el orquestador lo lanza como
subproceso desde un ``git worktree`` de la etiqueta) o en el mismo proceso (ensayos y
pruebas). Contrato estable de la línea de órdenes::

    python -m marea.jobs.plan_dia --dia AAAA-MM-DD --config <yaml> --version <nombre>
        --estado <carpeta de estado> --modo vivo|simulado --primer-dia AAAA-MM-DD
        --salida <plan.json>

Lee el estado real y los planes sellados de la carpeta de estado, y escribe el plan
(sin sellar: sella el orquestador). Corte de información: ``tau`` (14:00 de D-1).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from marea.backtest.datos import FuenteDatos
from marea.banco import Banco, load_banco
from marea.config import TZ_LOCAL
from marea.data.loader import DataLoader, almacen
from marea.forecast.combinado import PrevisorExperimento
from marea.jobs import horario, nucleo
from marea.jobs.sellos import FORMATO_PLAN, AlmacenVivo
from marea.lines.lineas import _entradas
from marea.optim.milp import planificar
from marea.protocol.experimentos import cargar_config
from marea.protocol.zones import Zones, load_zones
from marea.timeutils import iso_utc, local_midnight_utc


def planes_previos(
    alm: AlmacenVivo, version: str, desde: date, hasta: date
) -> dict[date, dict | None]:
    """Plan sellado y puntual de cada día en [desde, hasta]; None = respaldo (regla C)."""
    out: dict[date, dict | None] = {}
    d = desde
    while d <= hasta:
        out[d] = alm.leer_plan(d, version) if alm.sello_valido(version, d) else None
        d += timedelta(days=1)
    return out


def estado_real(alm: AlmacenVivo, version: str) -> nucleo.EstadoReal | None:
    path = alm.ruta_estado(version)
    if not path.is_file():
        return None
    return nucleo.EstadoReal.desde_dict(json.loads(path.read_text(encoding="utf-8")))


def plan_version(
    dia: date,
    config: Path,
    version: str,
    alm: AlmacenVivo,
    modo: nucleo.Modo,
    primer_dia: date,
    *,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
) -> dict:
    cfg, cfg_sha = cargar_config(config)
    banco = banco or load_banco(cfg.get("cliente", "mixto"))
    nucleo.comprobar_tarifa(banco, dia)
    modo.comprobar_dia(dia)
    # Planificar = alimentar previsores: con vivo_entrenamiento (caja y puente, solo lectura
    # para entrenar). El plan no contiene ninguna métrica de fechas de la caja.
    modo = modo.para_entrenar()
    t = horario.tau(dia)
    m0 = local_midnight_utc(dia)
    m1 = local_midnight_utc(dia + timedelta(days=1))
    m2 = local_midnight_utc(dia + timedelta(days=2))
    if modo.limite is not None:
        m2 = min(m2, modo.limite)
    real = estado_real(alm, version)
    desde_estado = real.instante if real is not None else local_midnight_utc(primer_dia)
    inicio = min(m0, desde_estado)
    with modo.permiso():
        loader = loader or almacen(zones=modo.zones, cache=True)
        fd: FuenteDatos = nucleo.fuente(banco, loader, modo, inicio, m2)
        ctx = nucleo.ContextoVivo(banco, fd, loader, modo.zones, artefactos_dir=None)
        ctx.inicio_modo = modo.inicio
        previsor = PrevisorExperimento.desde_config(cfg.get("nombre", version), cfg, ctx)
        dia_r = desde_estado.tz_convert(TZ_LOCAL).date()
        planes = planes_previos(alm, version, dia_r, dia - timedelta(days=1))
        est0, info = nucleo.estimar_estado(banco, fd, previsor, dia, real, primer_dia, planes)
        ent_p = _entradas(banco, previsor.series(t, m0, m2))
        plan = planificar(
            banco,
            ent_p,
            previsor.sesiones(t, m0, m2),
            est0,
            n_ejecutados=ent_p.posicion(m1),
            saldo_mes=nucleo.saldo_mes(info, t, m0, m2),
        )
        vista = fd.vista(t)
    cons = plan.consignas.loc[m0 : m1 - pd.Timedelta("1ns")]
    return {
        "formato": FORMATO_PLAN,
        "dia": dia.isoformat(),
        "version": version,
        "tipo": "optimizador",
        "tau_utc": iso_utc(t),
        "config": Path(config).name,
        "config_sha256": cfg_sha,
        "banco_sha256": banco.sha256,
        "entradas_sha256": nucleo.hash_entradas(
            vista, {"config_sha256": cfg_sha, "estado0": nucleo.estado_a_dict(est0)}
        ),
        "estado0": nucleo.estado_a_dict(est0),
        "coste_previsto_eur": round(plan.coste_previsto, 4),
        "holguras": round(plan.holguras, 6),
        "respaldos_prevision": previsor.resumen_respaldos(),
        "consignas": {
            "ts_utc": [iso_utc(x) for x in cons.index],
            **{c: nucleo._redondear(cons[c]) for c in cons.columns},
        },
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="marea.jobs.plan_dia")
    p.add_argument("--dia", required=True)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--version", required=True)
    p.add_argument("--estado", required=True, type=Path)
    p.add_argument("--modo", default="vivo")
    p.add_argument("--primer-dia", required=True)
    p.add_argument("--salida", required=True, type=Path)
    a = p.parse_args(argv)
    zones: Zones = load_zones()
    plan = plan_version(
        date.fromisoformat(a.dia),
        a.config,
        a.version,
        AlmacenVivo(a.estado),
        nucleo.Modo(a.modo, zones),
        date.fromisoformat(a.primer_dia),
    )
    a.salida.write_text(json.dumps(plan, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
