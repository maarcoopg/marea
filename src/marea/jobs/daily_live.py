"""Proceso diario del vivo: plan de D para cada versión congelada y las líneas C y C2, y sello.

Se lanza varias veces al día desde GitHub Actions (``daily-live.yml``) y decide si le toca:

1. D = mañana (hora de España) solo a partir de las 14:00. Corte de información: ``tau`` =
   14:00 de D-1, fijo; los reintentos ven lo mismo (vistas ``as_of``).
2. Sin tarifa vigente para D (o D+1) en el banco: se anota y FALLA de forma explícita.
3. Días anteriores sin entrada en la cadena y con el corte ya pasado: ``respaldo``
   (``sin_ejecucion``). Los días nunca se excluyen.
4. Para cada versión (``vivo/versiones.yaml``: nombre, etiqueta git, config) y para C y C2:
   si ya hay sello válido, nada; si se pasó el corte de sellado (23:00 de D-1), ``respaldo``
   (``tarde``); si no, se calcula el plan (con el código de la etiqueta, en un ``git
   worktree``) y se sella: fichero del plan + entrada ``sello`` con sus hashes, el commit y
   la ejecución de Actions. Un fallo deja ``respaldo`` (``fallo``) y el siguiente intento
   programado lo reintenta antes del corte.
5. Prueba de tiempo: sello RFC 3161 de una TSA externa sobre el hash de la entrada ``sello``
   (``marea.jobs.tiempo``). Si la TSA falla, los intentos siguientes lo piden de nuevo
   mientras no haya pasado el corte; sin prueba válida la puntuación aplica la regla C.
6. ``publicar``: commit y push de la carpeta de estado (rama ``sellos``).

Por qué una rama ``sellos`` y no ``main``: el proceso escribe a diario; en ``main`` cada
mejora entra por PR y no debe mezclarse con commits automáticos (ni pelearse con ellos). La
rama ``sellos`` es huérfana, solo la escribe Actions, y su historial es el sello externo.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

from marea.banco import Banco, load_banco
from marea.config import DATA_ROOT, PROJECT_ROOT
from marea.data.loader import DataLoader, almacen
from marea.jobs import datos_vivo, horario, nucleo, plan_dia, tiempo
from marea.jobs.sellos import AlmacenVivo, info_ejecucion
from marea.protocol import gitutil
from marea.protocol.experimentos import cargar_config
from marea.protocol.zones import load_zones
from marea.timeutils import iso_utc, local_midnight_utc, now_utc

log = logging.getLogger(__name__)
VERSIONES_PATH = Path("vivo") / "versiones.yaml"
LINEAS = ("C", "C2")
TIMEOUT_PLAN_S = 1800
RETRASO_SIMULADO = pd.Timedelta(minutes=10)


@dataclass(frozen=True)
class Version:
    nombre: str
    etiqueta: str | None
    config: str


def cargar_versiones(repo: Path) -> list[Version]:
    path = Path(repo) / VERSIONES_PATH
    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = [Version(v["nombre"], v.get("etiqueta"), v["config"]) for v in raw.get("versiones", [])]
    nombres = [v.nombre for v in out]
    if len(set(nombres)) != len(nombres) or set(nombres) & set(LINEAS):
        raise ValueError(f"Nombres de versión repetidos o reservados: {nombres}")
    return out


@dataclass
class Resultado:
    dia: str | None
    estado: str
    a_tiempo: bool | None = None
    sellos: list[str] = field(default_factory=list)
    respaldos: dict[str, str] = field(default_factory=dict)
    omitidas: dict[str, str] = field(default_factory=dict)
    sin_prueba: dict[str, str] = field(default_factory=dict)
    descarga: dict | None = None


def _error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:400]}"


def probar_tiempo(
    alm: AlmacenVivo, entrada: dict, transporte: tiempo.Transporte, res: Resultado
) -> bool:
    """Sello de tiempo externo de una entrada ``sello``. Un fallo no rompe el proceso."""
    d = entrada["datos"]
    try:
        token = tiempo.solicitar(entrada["hash"], transporte)
    except Exception as exc:  # la TSA puede fallar: se reintenta en el siguiente intento
        log.warning("Sin sello de tiempo para %s el %s: %s", d["version"], d["dia"], exc)
        res.sin_prueba[d["version"]] = _error(exc)
        return False
    alm.guardar_prueba(date.fromisoformat(d["dia"]), d["version"], token)
    res.sin_prueba.pop(d["version"], None)
    return True


def registrar_ausencias(alm: AlmacenVivo, hasta: date, ahora: pd.Timestamp) -> list[str]:
    """Respaldo ``sin_ejecucion`` en los días sin ninguna entrada cuyo corte ya pasó."""
    anotados = []
    for version, alta in alm.altas().items():
        hechos = alm.por_dia(version)
        d = date.fromisoformat(alta["datos"]["primer_dia"])
        while d < hasta:
            if d not in hechos and ahora > horario.corte_sellado(d):
                alm.anotar(
                    "respaldo",
                    {
                        "dia": d.isoformat(),
                        "version": version,
                        "motivo": "sin_ejecucion",
                        **info_ejecucion(),
                    },
                )
                anotados.append(f"{version}:{d}")
            d += timedelta(days=1)
    return anotados


def _plan_en_etiqueta(
    repo: Path, v: Version, dia: date, alm: AlmacenVivo, modo: nucleo.Modo, primer: date
) -> dict:
    """Plan con el código CONGELADO de la etiqueta (subproceso en un worktree temporal)."""
    with tempfile.TemporaryDirectory(prefix="marea-version-") as tmp:
        wt = Path(tmp) / "wt"
        salida = Path(tmp) / "plan.json"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--detach", str(wt), v.etiqueta],
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            env = {
                **os.environ,
                "PYTHONPATH": str(wt / "src"),
                "MAREA_RAIZ": str(wt),
                "MAREA_DATOS": str(DATA_ROOT),
            }
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "marea.jobs.plan_dia",
                    "--dia",
                    dia.isoformat(),
                    "--config",
                    str(wt / v.config),
                    "--version",
                    v.nombre,
                    "--estado",
                    str(alm.raiz.resolve()),
                    "--modo",
                    modo.nombre,
                    "--primer-dia",
                    primer.isoformat(),
                    "--salida",
                    str(salida),
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_PLAN_S,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"plan_dia falló: {proc.stderr.strip()[-400:]}")
            return json.loads(salida.read_text(encoding="utf-8"))
        finally:
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)],
                capture_output=True,
            )


def ejecutar(
    ahora: pd.Timestamp | None = None,
    *,
    modo: str = "vivo",
    estado: Path,
    repo: Path = PROJECT_ROOT,
    dia: date | None = None,
    ensayo: bool = False,
    en_proceso: bool = False,
    descargar: bool = True,
    versiones: list[Version] | None = None,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
    tsa: tiempo.Transporte | None = None,
) -> Resultado:
    """Un intento del proceso diario.

    ``ensayo``: planifica aunque se haya pasado el corte (nunca se publica). ``en_proceso``:
    corre las versiones con el código actual, aunque no tengan etiqueta (ensayos y pruebas).
    ``tsa``: transporte a la autoridad de sellado de tiempo; por defecto, la TSA pública en
    modo vivo (sin ensayo) y ninguna en los demás casos.
    """
    if ahora is None:
        # En modo simulado el reloj es simulado: el intento ocurre 10 min después de tau.
        simulado = modo == "simulado" and dia is not None
        ahora = horario.tau(dia) + RETRASO_SIMULADO if simulado else now_utc()
    zones = load_zones()
    m = nucleo.Modo(modo, zones)
    alm = AlmacenVivo(estado)
    problemas = alm.cadena.verify()
    if problemas:
        raise nucleo.ProtocolError(f"Cadena de sellos rota: {problemas[:3]}")
    dia = dia or horario.dia_objetivo(ahora)
    if dia is None:
        return Resultado(None, "no_toca")
    m.comprobar_dia(dia)
    res = Resultado(dia.isoformat(), "hecho", a_tiempo=horario.a_tiempo(dia, ahora))
    versiones = cargar_versiones(repo) if versiones is None else versiones
    codigo = info_ejecucion()["commit_codigo"] or gitutil.head_commit(repo)
    if tsa is None and m.nombre == "vivo" and not ensayo:
        tsa = tiempo.transporte_http()

    registrar_ausencias(alm, dia, ahora)
    try:
        nucleo.comprobar_tarifa(banco or load_banco("mixto"), dia)
    except nucleo.TarifaNoVigente as exc:
        for nombre in [*(v.nombre for v in versiones), *LINEAS]:
            if dia not in alm.por_dia(nombre):
                alm.anotar(
                    "respaldo",
                    {
                        "dia": dia.isoformat(),
                        "version": nombre,
                        "motivo": "sin_tarifa",
                        **info_ejecucion(),
                    },
                )
        raise exc

    if m.nombre == "vivo":
        from marea.jobs import secretos

        if not secretos.cargar_semilla():
            raise nucleo.ProtocolError(
                "Falta la semilla secreta (MAREA_SEMILLA_SECRETA o ~/.marea/semilla_secreta)"
            )
        if descargar:
            res.descarga = datos_vivo.actualizar(m, dia, horario.hoy_local(ahora))

    altas = alm.altas()
    trabajos: list[tuple[str, Version | None, str | None]] = []
    for v in versiones:
        commit = gitutil.tag_commit(repo, v.etiqueta) if v.etiqueta else None
        if commit is None and not (ensayo or en_proceso):
            res.omitidas[v.nombre] = f"sin etiqueta git {v.etiqueta!r}: versión no congelada"
            continue
        trabajos.append((v.nombre, v, commit))
    trabajos += [(linea, None, None) for linea in LINEAS]

    banco_c = None
    fd_c = None
    for nombre, v, commit in trabajos:
        sellado = alm.sello_valido(nombre, dia)
        if sellado:
            res.omitidas[nombre] = "ya sellado"
            sin_prueba = alm.leer_prueba(dia, nombre) is None
            if tsa is not None and sin_prueba and ahora <= horario.corte_sellado(dia):
                probar_tiempo(alm, sellado, tsa, res)
            continue
        if nombre not in altas:
            alta = {
                "version": nombre,
                "etiqueta": v.etiqueta if v else None,
                "commit_version": commit if v else codigo,
                "config": v.config if v else None,
                "primer_dia": dia.isoformat(),
                "zona": m.zona(dia),
            }
            altas[nombre] = alm.anotar("alta", alta, now=ahora)
        primer = date.fromisoformat(altas[nombre]["datos"]["primer_dia"])
        if not res.a_tiempo and not ensayo:
            if dia not in alm.por_dia(nombre):
                alm.anotar(
                    "respaldo",
                    {
                        "dia": dia.isoformat(),
                        "version": nombre,
                        "motivo": "tarde",
                        **info_ejecucion(),
                    },
                    now=ahora,
                )
            res.respaldos[nombre] = "tarde"
            continue
        try:
            if v is None:
                if fd_c is None:
                    banco_c = banco or load_banco("mixto")
                    with m.permiso():
                        ld = loader or almacen(zones=zones, cache=True)
                        fd_c = nucleo.fuente(
                            banco_c,
                            ld,
                            m,
                            local_midnight_utc(dia),
                            local_midnight_utc(dia + timedelta(days=2)),
                        )
                with m.permiso():
                    plan = nucleo.plan_regla(nombre, banco_c, fd_c, dia)
            elif commit is not None and not (ensayo or en_proceso):
                plan = _plan_en_etiqueta(repo, v, dia, alm, m, primer)
            else:
                plan = plan_dia.plan_version(
                    dia, Path(repo) / v.config, nombre, alm, m, primer, loader=loader, banco=banco
                )
            if plan["dia"] != dia.isoformat() or plan["version"] != nombre:
                raise nucleo.ProtocolError("El plan no corresponde a la versión y el día pedidos")
            _, sha = alm.guardar_plan(plan)
            cfg_sha = cargar_config(Path(repo) / v.config)[1] if v else None
            entrada = alm.anotar(
                "sello",
                {
                    "dia": dia.isoformat(),
                    "version": nombre,
                    "tipo": plan["tipo"],
                    "plan_sha256": sha,
                    "entradas_sha256": plan["entradas_sha256"],
                    "config_sha256": cfg_sha,
                    "commit_version": commit if v else codigo,
                    "tau_utc": iso_utc(horario.tau(dia)),
                    "a_tiempo": bool(res.a_tiempo),
                    "ensayo": ensayo,
                    "zona": m.zona(dia),
                    **info_ejecucion(),
                },
                now=ahora,
            )
            res.sellos.append(nombre)
            if tsa is not None:
                probar_tiempo(alm, entrada, tsa, res)
        except Exception as exc:  # cualquier fallo -> respaldo, el día cuenta
            log.exception("Plan de %s para %s", nombre, dia)
            alm.anotar(
                "respaldo",
                {
                    "dia": dia.isoformat(),
                    "version": nombre,
                    "motivo": "fallo",
                    "error": _error(exc),
                    **info_ejecucion(),
                },
                now=ahora,
            )
            res.respaldos[nombre] = _error(exc)
    return res


def publicar(estado: Path, mensaje: str, *, rama: str = "sellos", intentos: int = 3) -> bool:
    """Commit y push de la carpeta de estado. Devuelve False si no había cambios."""
    git = lambda *a, check=True: subprocess.run(  # noqa: E731
        ["git", "-C", str(estado), *a], capture_output=True, text=True, check=check
    )
    git("add", "-A")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return False
    git("commit", "-q", "-m", mensaje)
    for i in range(intentos):
        if git("push", "origin", f"HEAD:{rama}", check=False).returncode == 0:
            return True
        log.warning("Push rechazado (intento %d): rebase y reintento", i + 1)
        git("pull", "--rebase", "origin", rama, check=False)
    raise RuntimeError(f"No se pudo subir la rama {rama}")
