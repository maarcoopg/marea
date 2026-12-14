"""CLI ``marea live``: proceso diario sellado, puntuación y verificación de sellos."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Annotated

import typer

from marea.config import PROJECT_ROOT

app = typer.Typer(help="Periodo en vivo: plan diario sellado y puntuación.", no_args_is_help=True)

Estado = Annotated[Path, typer.Option(help="Carpeta de estado (checkout de la rama sellos).")]
Modo = Annotated[str, typer.Option(help="vivo (semilla secreta) o simulado (Desarrollo).")]


def _logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("pyomo").setLevel(logging.WARNING)


def _salir(exc: Exception, codigo: int = 1) -> typer.Exit:
    typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
    return typer.Exit(code=codigo)


@app.command("diario")
def diario(
    estado: Estado,
    modo: Modo = "vivo",
    dia: Annotated[str | None, typer.Option(help="Forzar D (AAAA-MM-DD), solo ensayos.")] = None,
    ensayo: Annotated[bool, typer.Option(help="Planifica aunque no sea la hora.")] = False,
    sin_descarga: Annotated[bool, typer.Option("--sin-descarga")] = False,
    publicar: Annotated[bool, typer.Option(help="Commit y push de la rama sellos.")] = False,
) -> None:
    """Plan de D para cada versión congelada y las líneas C/C2, y sello (decide si le toca)."""
    from marea.jobs import daily_live, nucleo

    _logging()
    if publicar and (ensayo or dia):
        raise _salir(ValueError("Un ensayo nunca se publica"))
    try:
        res = daily_live.ejecutar(
            modo=modo,
            estado=estado,
            repo=PROJECT_ROOT,
            dia=date.fromisoformat(dia) if dia else None,
            ensayo=ensayo,
            descargar=not sin_descarga,
        )
    except nucleo.TarifaNoVigente as exc:
        if publicar:
            daily_live.publicar(estado, "Vivo: sin tarifa vigente (respaldo anotado)")
        raise _salir(exc, codigo=3) from exc
    typer.echo(json.dumps(asdict(res), ensure_ascii=False, indent=1, default=str))
    if publicar and res.estado == "hecho":
        daily_live.publicar(estado, f"Sellos del {res.dia} ({len(res.sellos)} planes)")


@app.command("puntuar")
def puntuar(
    estado: Estado,
    modo: Modo = "vivo",
    hasta: Annotated[str | None, typer.Option(help="Último día a puntuar.")] = None,
    publicar: Annotated[bool, typer.Option(help="Commit y push de la rama sellos.")] = False,
) -> None:
    """Simulación continua con datos reales y export de resultados (web-data/)."""
    from marea.jobs import daily_live, score_live

    _logging()
    res = score_live.puntuar(
        estado=estado, modo=modo, hasta=date.fromisoformat(hasta) if hasta else None
    )
    typer.echo(json.dumps(res, ensure_ascii=False))
    if publicar:
        daily_live.publicar(estado, f"Puntuación hasta {res['hasta']}")


@app.command("verificar")
def verificar(estado: Estado) -> None:
    """Comprueba la cadena de sellos y que cada plan coincide con su hash."""
    from marea.jobs.sellos import AlmacenVivo

    problemas = AlmacenVivo(estado).verificar()
    for p in problemas:
        typer.secho(p, fg=typer.colors.RED, err=True)
    if problemas:
        raise typer.Exit(code=1)
    typer.echo("Sellos íntegros")


@app.command("descargar")
def descargar() -> None:
    """Descarga incremental del vivo hasta hoy (precios, meteo y consumo simulado)."""
    from marea.jobs import datos_vivo, horario, nucleo, secretos
    from marea.protocol.zones import load_zones
    from marea.timeutils import now_utc

    _logging()
    if not secretos.cargar_semilla():
        raise _salir(nucleo.ProtocolError("Falta la semilla secreta del vivo"))
    hoy = horario.hoy_local(now_utc())
    res = datos_vivo.actualizar(nucleo.Modo("vivo", load_zones()), hoy, hoy)
    typer.echo(json.dumps(res, ensure_ascii=False))
