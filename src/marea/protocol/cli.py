"""CLI `marea`: zonas, experimentos, registro, caja fuerte, procedencia y datos."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer

from marea.backtest.cli import app as backtest_app
from marea.banco.cli import app as banco_app
from marea.config import PROJECT_ROOT, REGISTRY_DIRNAME
from marea.data.cli import app as data_app
from marea.errors import ProtocolError
from marea.jobs.cli import app as live_app
from marea.protocol import provenance, vault, zones
from marea.protocol.registry import VAULT_BUDGET, Registry

app = typer.Typer(help="Marea: protocolo de evaluación y herramientas.", no_args_is_help=True)
zones_app = typer.Typer(help="Zonas de datos y su bloqueo.", no_args_is_help=True)
exp_app = typer.Typer(help="Experimentos registrados.", no_args_is_help=True)
registry_app = typer.Typer(help="Registro encadenado por hash.", no_args_is_help=True)
vault_app = typer.Typer(help="Caja fuerte (una sola apertura).", no_args_is_help=True)
prov_app = typer.Typer(help="Manifiestos de procedencia.", no_args_is_help=True)
app.add_typer(zones_app, name="zones")
app.add_typer(exp_app, name="exp")
app.add_typer(registry_app, name="registry")
app.add_typer(vault_app, name="vault")
app.add_typer(prov_app, name="provenance")
app.add_typer(data_app, name="data")
app.add_typer(banco_app, name="banco")
app.add_typer(backtest_app, name="backtest")
app.add_typer(live_app, name="live")


@dataclass
class Settings:
    raiz: Path
    zonas: Path

    @property
    def registry(self) -> Registry:
        return Registry(self.raiz / REGISTRY_DIRNAME, repo=self.raiz)

    @property
    def informes(self) -> Path:
        """``reports/`` de la raíz, o la carpeta compartida de ``MAREA_INFORMES``."""
        env = os.environ.get("MAREA_INFORMES")
        return Path(env).expanduser().resolve() if env else self.raiz / "reports"

    @property
    def base_informes(self) -> Path:
        """Carpeta desde la que se resuelven las rutas ``reports/...`` del registro."""
        return self.informes.parent


@app.callback()
def main(
    ctx: typer.Context,
    raiz: Annotated[
        Path, typer.Option(envvar="MAREA_RAIZ", help="Raíz del repositorio (registro y git).")
    ] = PROJECT_ROOT,
    zonas: Annotated[Path, typer.Option(help="Archivo de zonas.")] = zones.ZONES_PATH,
) -> None:
    ctx.obj = Settings(raiz.resolve(), zonas.resolve())


def _fail(exc: Exception) -> typer.Exit:
    typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
    return typer.Exit(code=1)


# --- zones ----------------------------------------------------------------------


@zones_app.command("show")
def zones_show(ctx: typer.Context) -> None:
    """Muestra las zonas en hora de España y en UTC."""
    z = zones.load_zones(ctx.obj.zonas)
    typer.echo(f"Versión: {z.version}")
    for zone in [*z.zonas.values(), *z.subzonas.values()]:
        sub = f" (en {zone.padre})" if zone.padre else ""
        fin = zone.fin or "abierta"
        end = zone.end_utc if zone.end_utc is not None else "-"
        typer.echo(
            f"  {zone.nombre:<18} {zone.inicio} a {fin}  [{zone.acceso}]{sub}  "
            f"UTC [{zone.start_utc}, {end})"
        )


@zones_app.command("lock")
def zones_lock(ctx: typer.Context) -> None:
    """Bloquea el archivo de zonas (escribe zones.lock con su hash). Solo al final de la Fase 1."""
    try:
        data = zones.lock(ctx.obj.zonas)
        ctx.obj.registry.experiments.append(
            "zonas_bloqueadas", {"version": data["version"], "zonas_sha256": data["sha256"]}
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(f"Zonas bloqueadas: {data['sha256']}")


@zones_app.command("verify")
def zones_verify(ctx: typer.Context) -> None:
    """Comprueba que el archivo de zonas coincide con su bloqueo (si existe)."""
    try:
        locked = zones.verify_lock(ctx.obj.zonas)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo("Zonas sin bloquear todavía." if locked is None else f"Zonas íntegras: {locked}")


# --- exp --------------------------------------------------------------------------


@exp_app.command("new")
def exp_new(
    ctx: typer.Context,
    hipotesis: Annotated[str, typer.Option(help="Hipótesis escrita antes de ejecutar.")],
) -> None:
    """Registra un experimento (borrador si el árbol git no está limpio)."""
    try:
        entry = ctx.obj.registry.new_experiment(hipotesis, zones_path=ctx.obj.zonas)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    d = entry["datos"]
    typer.echo(f"{d['id']} registrado ({d['estado']}), N global = {d['n_global']}")
    if d["estado"] == "borrador":
        typer.echo("Árbol git con cambios: el experimento no entra en el ranking.")
    typer.echo("Confirma la entrada en git antes de ejecutar el experimento.")


@exp_app.command("run")
def exp_run(
    ctx: typer.Context,
    exp_id: Annotated[str, typer.Argument(help="ID del experimento (EXP-0001...).")],
    config: Annotated[Path, typer.Option(help="YAML con los previsores (confirmado en git).")],
) -> None:
    """Corre D con los previsores de la configuración en todo Desarrollo (walk-forward)."""
    from marea.protocol.experimentos import correr_experimento

    try:
        out = correr_experimento(
            exp_id,
            config.resolve(),
            registry=ctx.obj.registry,
            zones_path=ctx.obj.zonas,
            informes=ctx.obj.informes,
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    r = out["resumen"]
    for per in ("dev_a", "dev_b", "total"):
        m = r["nivel2"][per]
        typer.echo(
            f"{per}: ahorro D vs {m['comparador']} = {m['ahorro_D_eur']} EUR "
            f"({m['ahorro_D_eur_dia']} EUR/día), fracción vs E = {m['fraccion_D_sobre_E']}"
        )
    typer.echo(f"Nivel 1: {r['nivel1']}")
    typer.echo(f"Tiempos: {r['segundos']}. Informe: {r.get('informe')}")


@exp_app.command("verify")
def exp_verify(
    ctx: typer.Context,
    exp_id: Annotated[str, typer.Argument(help="ID del experimento ya puntuado.")],
    config: Annotated[Path, typer.Option(help="YAML con el que se registró (mismos bytes).")],
    restaurar: Annotated[
        bool,
        typer.Option(
            help="Si faltan los artefactos del experimento, compara con el hash registrado "
            "y, si coincide byte a byte, los restaura en reports/experimentos/<id>."
        ),
    ] = False,
) -> None:
    """Re-ejecuta un experimento con el código actual y compara (no cuenta en N)."""
    from marea.protocol.experimentos import verificar_experimento

    try:
        out = verificar_experimento(
            exp_id,
            config.resolve(),
            registry=ctx.obj.registry,
            raiz=ctx.obj.base_informes,
            zones_path=ctx.obj.zonas,
            informes=ctx.obj.informes,
            restaurar=restaurar,
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    v = out["verificacion"]
    typer.echo(f"{exp_id}: {'coincide' if v['coincide'] else 'NO coincide'}")
    if "restaurado" in v:
        typer.echo(
            f"  hash de dias.parquet igual al registrado: {v['dias_sha256_coincide']}; "
            f"restaurado: {v['restaurado']}"
        )
    typer.echo(f"  máx. dif. EUR/día por línea: {v.get('max_dif_eur_dia')}")
    typer.echo(f"  ahorro D EUR/día (registrado, ahora): {v['ahorro_D_eur_dia']}")


@exp_app.command("analisis")
def exp_analisis(
    ctx: typer.Context,
    nombre: Annotated[str, typer.Argument(help="Nombre del análisis (carpeta del informe).")],
    config: Annotated[Path, typer.Option(help="YAML de previsores (confirmado en git).")],
    variante: Annotated[str, typer.Option(help="Oráculo parcial: fv, precio, consumo, series.")],
) -> None:
    """Diagnóstico con un oráculo parcial (no es candidato ni cuenta en N)."""
    from marea.protocol.experimentos import analisis_oraculo

    try:
        out = analisis_oraculo(
            nombre,
            config.resolve(),
            variante,
            registry=ctx.obj.registry,
            zones_path=ctx.obj.zonas,
            informes=ctx.obj.informes,
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    n2 = out["analisis"]["nivel2"]
    for per in ("dev_a", "dev_b", "total"):
        m = n2[per]
        typer.echo(
            f"{per}: ahorro {m['ahorro_D_eur_dia']} EUR/día, fracción vs E "
            f"{m['fraccion_D_sobre_E']}"
        )


@exp_app.command("sensibilidades")
def exp_sensibilidades(
    ctx: typer.Context,
    config: Annotated[Path, typer.Option(help="YAML registrado del campeón (mismos bytes).")],
    procesos: Annotated[int, typer.Option(help="Puntos en paralelo (0 = automático).")] = 0,
    solo: Annotated[
        list[str] | None, typer.Option(help="Solo estos puntos, p. ej. 'comunes.bateria.rte[0]'.")
    ] = None,
) -> None:
    """Sensibilidades predefinidas del banco sobre el campeón (análisis; no cuenta en N)."""
    from marea.protocol.sensibilidades import (
        correr_sensibilidades,
        procesos_por_defecto,
        resumen_texto,
    )

    t0 = time.perf_counter()
    try:
        hechos = correr_sensibilidades(
            config.resolve(),
            registry=ctx.obj.registry,
            zones_path=ctx.obj.zonas,
            informes=ctx.obj.informes,
            procesos=procesos or procesos_por_defecto(),
            solo=solo,
            al_terminar=lambda p, d: typer.echo(resumen_texto(d)),
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(f"{len(hechos)} puntos registrados en {time.perf_counter() - t0:.0f} s")


@exp_app.command("cambio-regla")
def exp_cambio_regla(
    ctx: typer.Context,
    version: Annotated[str, typer.Argument(help="Versión de la regla de promoción (v1, v2).")],
    motivo: Annotated[str, typer.Option(help="Por qué se cambia.")],
    aprobado_por: Annotated[str, typer.Option(help="Quién lo aprueba.")],
) -> None:
    """Registra un cambio de la regla de promoción (rige para lo registrado después)."""
    from marea.protocol.experimentos import registrar_cambio_regla

    try:
        e = registrar_cambio_regla(
            ctx.obj.registry, version, motivo=motivo, aprobado_por=aprobado_por
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    d = e["datos"]
    typer.echo(
        f"Regla {d['version_anterior']} -> {d['version_regla']} registrada ({e['hash'][:10]})"
    )


@exp_app.command("promote")
def exp_promote(
    ctx: typer.Context,
    exp_id: Annotated[str, typer.Argument(help="ID del experimento candidato.")],
) -> None:
    """Aplica la regla de promoción frente al campeón vigente y la registra."""
    from marea.protocol.experimentos import promover

    try:
        d = promover(exp_id, registry=ctx.obj.registry, raiz=ctx.obj.base_informes)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(f"{exp_id}: {'PROMOVIDO' if d['aceptada'] else 'rechazado'}")
    for m in d["motivos"]:
        typer.echo(f"  - {m}")
    if "limite_inferior" in d:
        typer.echo(
            f"  mejora media {d['media_eur_dia']:.3f} EUR/día (A {d['media_dev_a']:.3f}, "
            f"B {d['media_dev_b']:.3f}); IC95 inf {d['limite_inferior']}; "
            f"umbral {d['umbral_eur_dia']:.3f}; SPA {d['spa_descriptivo']['p_texto']}"
        )


# --- registry ---------------------------------------------------------------------


@registry_app.command("verify")
def registry_verify(ctx: typer.Context) -> None:
    """Verifica las cadenas de hashes del registro."""
    report = ctx.obj.registry.verify_all()
    bad = False
    for name, problems in report.items():
        if problems:
            bad = True
            for p in problems:
                typer.secho(f"{name}: {p}", fg=typer.colors.RED, err=True)
        else:
            typer.echo(f"{name}: cadena válida")
    if bad:
        raise typer.Exit(code=1)


@registry_app.command("leaderboard")
def registry_leaderboard(ctx: typer.Context) -> None:
    """Regenera LEADERBOARD.md."""
    reg = ctx.obj.registry
    reg.init()
    typer.echo(f"Escrito {reg.write_leaderboard()}")


# --- vault -----------------------------------------------------------------------


@vault_app.command("set-key")
def vault_set_key(ctx: typer.Context) -> None:
    """Fija la frase de paso de la caja (solo se guarda su hash con sal)."""
    frase = typer.prompt("Frase de paso", hide_input=True, confirmation_prompt=True)
    try:
        path = vault.set_key(ctx.obj.registry.root, frase)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(f"Hash de la frase guardado en {path}")


@vault_app.command("status")
def vault_status(ctx: typer.Context) -> None:
    """Aperturas consumidas y solicitud pendiente."""
    reg = ctx.obj.registry
    typer.echo(f"Caja abierta {reg.vault_openings()}/{VAULT_BUDGET} veces")
    pending = vault.pending_request(reg)
    if pending:
        typer.echo(f"Solicitud pendiente: {pending['datos']['candidato']} ({pending['hash'][:12]})")


@vault_app.command("open")
def vault_open(
    ctx: typer.Context,
    candidato: Annotated[str, typer.Option(help="Etiqueta git del candidato congelado.")],
    motivo: Annotated[str, typer.Option(help="Motivo de la apertura.")] = "",
    evaluador: Annotated[str, typer.Option(help="Evaluador aislado a ejecutar.")] = "",
    sin_ancla: Annotated[bool, typer.Option("--sin-ancla", hidden=True)] = False,
) -> None:
    """Abre la caja: 1.ª llamada registra la solicitud; 2.ª (tras commit y push) la ejecuta."""
    vctx = vault.VaultContext(ctx.obj.raiz, ctx.obj.registry, ctx.obj.zonas)
    try:
        pending = vault.pending_request(vctx.registry)
        if pending is None:
            entry = vault.request_opening(
                vctx, candidato=candidato, motivo=motivo, evaluador=evaluador, sin_ancla=sin_ancla
            )
            typer.echo(
                f"Apertura {entry['datos']['numero']}/{VAULT_BUDGET} solicitada "
                f"({entry['hash'][:12]}). Apertura reservada (solo un resultado la consume).\n"
                "Commitea registry/ y haz push; después repite este comando para ejecutarla."
            )
            return
        if pending["datos"]["candidato"] != candidato:
            raise ProtocolError(
                f"Hay una solicitud pendiente para {pending['datos']['candidato']!r}"
            )
        frase = typer.prompt("Frase de paso", hide_input=True)
        result = vault.execute_opening(vctx, frase=frase, sin_ancla=sin_ancla)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(f"Apertura ejecutada. Informe: {result['datos']['informe']}")


@vault_app.command("cancelar")
def vault_cancelar(
    ctx: typer.Context,
    motivo: Annotated[str, typer.Option(help="Motivo de la cancelación (obligatorio).")] = "",
) -> None:
    """Cancela la solicitud pendiente sin resultado (no consume la apertura)."""
    vctx = vault.VaultContext(ctx.obj.raiz, ctx.obj.registry, ctx.obj.zonas)
    try:
        entry = vault.cancel_request(vctx, motivo=motivo)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    n = len(entry["datos"]["intentos"])
    typer.echo(
        f"Solicitud {entry['datos']['solicitud'][:12]} cancelada ({n} intentos previos). "
        "Commitea registry/ y haz push."
    )


@vault_app.command("interrumpido")
def vault_interrumpido(ctx: typer.Context) -> None:
    """Registra como fallo ``interrumpido`` un intento iniciado que no terminó (no consume)."""
    vctx = vault.VaultContext(ctx.obj.raiz, ctx.obj.registry, ctx.obj.zonas)
    try:
        entry = vault.close_interrupted(vctx)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    if entry is None:
        typer.echo("No hay ningún intento sin terminar.")
    else:
        typer.echo(f"Intento {entry['datos']['intento']} registrado como interrumpido.")


@vault_app.command("recuperar")
def vault_recuperar(ctx: typer.Context) -> None:
    """Regenera los archivos de la última apertura desde vault_log. NO cuenta como apertura.

    Si ``dias.parquet`` ya está con su sha256, solo restaura ``informe.json``. Si no, pide la
    frase y re-ejecuta la evaluación (mismas huellas); solo publica si el sha256 coincide.
    """
    from marea.protocol import caja

    vctx = vault.VaultContext(ctx.obj.raiz, ctx.obj.registry, ctx.obj.zonas)
    try:
        par = vault.ultimo_resultado(vctx.registry)
        frase = None
        if par is not None and not caja.dias_publicados(
            ctx.obj.informes, par[1]["datos"]["informe"]
        ):
            frase = typer.prompt("Frase de paso", hide_input=True)
        entry = vault.recover_opening(vctx, frase=frase, informes=ctx.obj.informes)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(f"Archivos recuperados ({entry['datos']['modo']}); no consume apertura.")


@vault_app.command("precomprobar")
def vault_precomprobar(
    ctx: typer.Context,
    candidato: Annotated[str, typer.Option(help="Etiqueta git del candidato congelado.")],
) -> None:
    """¿Puede abrirse ya la caja con caja_v1? Cobertura (solo metadatos) y código. No consume."""
    from marea.protocol import caja

    try:
        info = caja.precomprobar(ctx.obj.raiz, candidato, zones_path=ctx.obj.zonas)
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(json.dumps(info, indent=2, ensure_ascii=False))


@vault_app.command("ensayo")
def vault_ensayo(
    ctx: typer.Context,
    candidato: Annotated[str, typer.Option(help="Etiqueta git del candidato congelado.")],
    exp: Annotated[str, typer.Option(help="Experimento registrado con el que comparar.")],
    desde: Annotated[str, typer.Option(help="Inicio del tramo (Desarrollo).")] = "2024-03-07",
    hasta: Annotated[str, typer.Option(help="Fin del tramo (Desarrollo).")] = "2024-04-15",
    comparar_desde: Annotated[str, typer.Option(help="Primer día comparado.")] = "2024-03-07",
    lineas: Annotated[str, typer.Option(help="Líneas comparadas, separadas por comas.")] = (
        "A,B,C,C2,E,D"
    ),
) -> None:
    """Ensaya caja_v1 sobre Desarrollo (mismo código) y compara con un experimento registrado.

    Solo imprime diferencias, nunca cifras de EUR. No toca la caja ni el registro.
    """
    from datetime import date

    from marea.protocol import caja

    try:
        out = caja.reproducir_desarrollo(
            ctx.obj.raiz,
            candidato,
            registry=ctx.obj.registry,
            exp_id=exp,
            desde=date.fromisoformat(desde),
            hasta=date.fromisoformat(hasta),
            comparar_desde=date.fromisoformat(comparar_desde),
            informes=ctx.obj.informes,
            lineas=tuple(x.strip() for x in lineas.split(",") if x.strip()),
        )
    except ProtocolError as exc:
        raise _fail(exc) from exc
    typer.echo(json.dumps(out, indent=2, ensure_ascii=False))
    if not out["coincide"]:
        raise typer.Exit(code=1)


# --- provenance ------------------------------------------------------------------


@prov_app.command("check")
def provenance_check(
    ctx: typer.Context,
    ruta: Annotated[
        Path | None, typer.Argument(help="Carpeta a revisar (por defecto, la raíz).")
    ] = None,
) -> None:
    """Falla si algún manifiesto es inválido o su rango toca la caja."""
    root = ruta or ctx.obj.raiz
    z = zones.load_zones(ctx.obj.zonas)
    problems = provenance.check_tree(root, z)
    for path, probs in problems.items():
        for p in probs:
            typer.secho(f"{path}: {p}", fg=typer.colors.RED, err=True)
    if problems:
        raise typer.Exit(code=1)
    typer.echo(f"{len(provenance.find_manifests(root))} manifiestos revisados, sin problemas.")


@app.command("web-export")
def web_export_cmd(
    salida: Annotated[Path | None, typer.Option(help="Carpeta de salida (web/public/data)")] = None,
    sin_dias: Annotated[bool, typer.Option(help="No re-simula los días de ejemplo")] = False,
) -> None:
    """Exporta los JSON estáticos de la web pública (solo Desarrollo, nunca la caja)."""
    from marea import web_export

    args = ["--salida", str(salida)] if salida else []
    raise typer.Exit(web_export.main(args + (["--sin-dias"] if sin_dias else [])))


if __name__ == "__main__":
    app()
