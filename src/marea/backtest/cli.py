"""CLI ``marea backtest``: backtest exploratorio en Desarrollo (nunca la caja)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Annotated

import typer

from marea.config import REPORTS_DIR
from marea.errors import ProtocolError

app = typer.Typer(help="Backtest exploratorio en Desarrollo.", no_args_is_help=True)
LINEAS_DEF = "A,B,C,C2,D,E,E_fv,E_precio"


@app.command("run")
def run(
    desde: Annotated[str, typer.Option(help="Primer día (AAAA-MM-DD, local).")],
    hasta: Annotated[str, typer.Option(help="Último día incluido (AAAA-MM-DD, local).")],
    lineas: Annotated[str, typer.Option(help="Separadas por comas.")] = LINEAS_DEF,
    cliente: Annotated[str, typer.Option(help="mixto, solo_frio o solo_flota.")] = "mixto",
    salida: Annotated[Path | None, typer.Option(help="Carpeta de salida.")] = None,
) -> None:
    """Simula las líneas en [desde, hasta] y escribe Parquet + resumen."""
    from marea.backtest.runner import ejecutar

    d0, d1 = date.fromisoformat(desde), date.fromisoformat(hasta)
    salida = salida or REPORTS_DIR / "backtest" / f"{cliente}_{d0}_{d1}"
    try:
        out = ejecutar(
            d0,
            d1,
            lineas=tuple(x.strip() for x in lineas.split(",")),
            cliente=cliente,
            salida=salida,
        )
    except ProtocolError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo((salida / "resumen.md").read_text(encoding="utf-8"))
    typer.echo(f"Total {out['resumen']['segundos_total']} s. Salida: {salida}")
