"""CLI ``marea data``: descarga de fuentes al almacén y auditoría de cobertura."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Annotated

import pandas as pd
import typer

from marea.config import PROJECT_ROOT, TZ_LOCAL
from marea.data import almacen
from marea.protocol import provenance
from marea.timeutils import now_utc

app = typer.Typer(help="Datos: descarga y auditoría.", no_args_is_help=True)
fetch_app = typer.Typer(help="Descarga fuentes al almacén (data/).", no_args_is_help=True)
app.add_typer(fetch_app, name="fetch")

INICIO = date(2021, 1, 1)
INICIO_PREVIOUS_RUNS = date(2024, 1, 1)
INICIO_HF = date(2022, 1, 1)
FIN_HF = date(2025, 12, 31)  # solo pre-entrenamiento y comparación en Desarrollo

Fecha = Annotated[str | None, typer.Option(help="AAAA-MM-DD (día local).")]


def _hoy() -> date:
    return now_utc().tz_convert(TZ_LOCAL).date()


def _d(value: str | None, default: date) -> date:
    return date.fromisoformat(value) if value else default


def _logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")


@fetch_app.command("omie")
def fetch_omie(desde: Fecha = None, hasta: Fecha = None) -> None:
    """Precios del mercado diario (España y Portugal), resolución nativa."""
    from marea.data.ingest import omie

    _logging()
    start, end = _d(desde, INICIO), _d(hasta, _hoy() + timedelta(days=1))
    result = omie.download_range(start, end)
    counts = almacen.write_series(omie.SERIE, result.data, key=("ts_utc",))
    typer.echo(f"OMIE {start}..{end}: {len(result.data)} filas {counts}")
    if result.missing_days:
        typer.echo(f"Días sin publicar: {[str(d) for d in result.missing_days]}")


@fetch_app.command("meteo")
def fetch_meteo(
    desde: Fecha = None,
    hasta: Fecha = None,
    solo: Annotated[
        str, typer.Option(help="real, prev, hf o todo (separados por comas).")
    ] = "todo",
    puntos: Annotated[
        str | None,
        typer.Option(help="Solo Previous Runs (ECMWF) de estos puntos (separados por comas)."),
    ] = None,
) -> None:
    """Open-Meteo: ERA5 (verdad), Previous Runs (previsión con emisión) e Historical Forecast."""
    from marea.data.ingest import openmeteo as om

    _logging()
    end = _d(hasta, _hoy())
    partes = {"real", "prev", "hf"} if solo == "todo" else set(solo.split(","))
    nave = om.NAVE
    if "real" in partes:
        df = om.fetch_real(nave, _d(desde, INICIO), min(end, _hoy() - timedelta(days=1)))
        typer.echo(
            f"{om.serie_real(nave.nombre)}: {almacen.write_series(om.serie_real(nave.nombre), df)}"
        )
    if "prev" in partes:
        start = max(_d(desde, INICIO_PREVIOUS_RUNS), INICIO_PREVIOUS_RUNS)
        trabajos = [(nave, om.MODELO_PRINCIPAL), (nave, om.MODELO_SECUNDARIO)]
        trabajos += [(p, om.MODELO_PRINCIPAL) for p in (*om.PUNTOS_EXTRA, *om.PUNTOS_VIENTO)]
        if puntos:
            elegidos = set(puntos.split(","))
            trabajos = [(p, m) for p, m in trabajos if p.nombre in elegidos]
        for punto, modelo in trabajos:
            df = om.fetch_previous_runs(punto, modelo, start, end)
            name = om.serie_prev(modelo, punto.nombre)
            typer.echo(f"{name}: {almacen.write_series(name, df, key=('ts_utc', 'plazo_dias'))}")
    if "hf" in partes:
        start = max(_d(desde, INICIO_HF), INICIO_HF)
        df = om.fetch_historical_forecast(nave, om.MODELO_HF, start, min(end, FIN_HF))
        name = om.serie_hf(om.MODELO_HF, nave.nombre)
        typer.echo(f"{name}: {almacen.write_series(name, df)}")


@fetch_app.command("esios")
def fetch_esios(desde: Fecha = None, hasta: Fecha = None) -> None:
    """Previsiones D+1 de REE (demanda, eólica, FV). Caché mensual; token fuera del repo."""
    from marea.data.ingest import esios

    _logging()
    start, end = _d(desde, INICIO), _d(hasta, _hoy() + timedelta(days=1))
    for serie in esios.INDICADORES:
        df = esios.descargar(serie, start, end)
        counts = almacen.write_series(serie, df, key=("ts_utc",))
        typer.echo(f"{serie} {start}..{end}: {len(df)} filas {counts}")


@fetch_app.command("consumo")
def fetch_consumo() -> None:
    """KIT y GoiEner (no residenciales) → perfiles; serie de consumo base con semilla dev."""
    from marea import consumo
    from marea.data.ingest import consumo_fuentes as cf

    _logging()
    kit = cf.cargar_kit()
    goi = cf.cargar_goiener()
    perfil = consumo.ajustar_perfiles(kit, goi)
    path = consumo.guardar_perfil(perfil)
    entradas = [
        *cf.raw_dir("kit").glob("*.csv"),
        cf.raw_dir("goiener") / "no_residenciales.parquet",
    ]
    fechas = pd.concat([kit["ts_local"], goi["ts_local"]])
    provenance.write_manifest(
        path,
        inicio=fechas.min().date(),
        fin=fechas.max().date() + timedelta(days=1),
        hash_entradas=provenance.hash_inputs([e for e in entradas if e.exists()]),
        repo=PROJECT_ROOT,
        motivo="Perfiles de consumo (KIT 2016-2017 + GoiEner no residencial 2021-2022)",
    )
    typer.echo(f"Perfil guardado en {path} ({len(perfil)} filas) con manifiesto")
    serie = consumo.generar_consumo("2021-01-01", "2026-01-01", semilla="dev", perfil=perfil)
    counts = almacen.write_series(consumo.SERIE_DEV, serie)
    typer.echo(f"{consumo.SERIE_DEV}: {counts}")


@fetch_app.command("todo")
def fetch_todo() -> None:
    """OMIE, meteo y consumo con los rangos por defecto."""
    fetch_omie()
    fetch_meteo()
    fetch_consumo()


@app.command("audit")
def audit(
    sin_corridas: Annotated[
        bool, typer.Option("--sin-corridas", help="No descarga corridas sueltas (más rápido).")
    ] = False,
) -> None:
    """Informe de cobertura en reports/auditoria_datos.md (la caja, solo metadatos)."""
    from marea.data import auditoria

    _logging()
    path = auditoria.escribir_informe(contrastar_corridas=not sin_corridas)
    typer.echo(f"Informe escrito en {path}")
