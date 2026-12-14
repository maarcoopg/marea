"""CLI ``marea banco``: hash, bloqueo y verificación del banco congelado."""

from __future__ import annotations

import typer

from marea.banco import bloqueo
from marea.banco.modelo import leer_raw
from marea.errors import ProtocolError

app = typer.Typer(help="Banco congelado (banco-v1).", no_args_is_help=True)


def _version() -> str:
    versiones = {v.get("version") for v in leer_raw().values()}
    if len(versiones) != 1:
        raise ProtocolError(f"Archivos del banco con versiones distintas: {versiones}")
    return versiones.pop()


@app.command("show")
def show() -> None:
    """Versión, archivos y hash actual del banco."""
    typer.echo(f"Versión: {_version()}  ({bloqueo.BANCO_DIR})")
    for p in bloqueo.archivos():
        typer.echo(f"  {p.name}")
    typer.echo(f"Hash: {bloqueo.hash_banco()}")


@app.command("lock")
def lock(ctx: typer.Context) -> None:
    """Bloquea el banco (escribe banco.lock y lo anota en el registro). Una sola vez."""
    try:
        data = bloqueo.lock(version=_version())
        ctx.obj.registry.experiments.append(
            "banco_bloqueado", {"version": data["version"], "banco_sha256": data["sha256"]}
        )
    except ProtocolError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Banco {data['version']} bloqueado: {data['sha256']}")


@app.command("verify")
def verify() -> None:
    """Comprueba que el banco coincide con su bloqueo (si existe)."""
    try:
        locked = bloqueo.verify_lock()
    except ProtocolError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo("Banco sin bloquear todavía." if locked is None else f"Banco íntegro: {locked}")
