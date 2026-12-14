"""Evaluador ``caja_v1`` de la caja fuerte (PROTOCOLO §6, «Evaluador caja_v1»). Pre-registrado.

Qué hace, en orden (todo fijado antes de abrir, nada se elige a la vista del resultado):

1. **Precomprobación** (``precomprobar``; paso 1 de ``vault open`` ANTES de registrar la
   solicitud y otra vez en el paso 2 antes de ``apertura_iniciada``, así que un fallo aquí
   nunca consume la apertura): configuración del candidato en ``vivo/versiones.yaml`` y en
   su etiqueta, secreto de la semilla ``caja``, perfil de consumo, cobertura COMPLETA de la
   verdad y de las previsiones de todos los días de la caja, y ``auditar_serie`` (columnas,
   nulos/NaN, rejilla, disponibilidad en cada tau: SOLO pasa/falla, nunca valores ni
   recuentos), escritura en ``reports/caja`` y que el código congelado importa, valida su
   configuración y tiene una guarda conocida por hash (subproceso ``--comprobar``).
2. **Ejecución** (``evaluador_caja_v1``, dentro de ``_isolated_vault_access``): ``git
   worktree`` del commit del candidato, comprobación de su árbol y subproceso con el código
   CONGELADO (``caja_runner``): líneas A, B, C, C2, E y D día a día sobre toda la caja.
3. **Informe** (``informe``): cifras pre-registradas, agregadas; ``dias.parquet`` se guarda
   en ``reports/caja/<candidato>/`` y su sha256 entra en el informe.

Un fallo técnico sin informe no consume la apertura: ``vault.execute_opening`` registra solo
el tipo y la ubicación del error y la misma solicitud puede reintentarse.

``reproducir_desarrollo`` ejecuta EXACTAMENTE el mismo camino (worktree + subproceso +
consumo generado) sobre un tramo de Desarrollo y lo compara con los costes diarios
registrados de un experimento: es la prueba del evaluador sin tocar la caja.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from marea.config import DATA_ROOT, PROJECT_ROOT, REPORTS_DIR
from marea.data.loader import (
    _VAULT_GRANT,
    LIBRE_DIR,
    RESTRINGIDO_DIR,
    _partitions,
    cobertura,
    exigir_sin_entrenamiento_vivo,
)
from marea.errors import ProtocolError
from marea.protocol import caja_runner, gitutil, provenance
from marea.protocol.registry import canonical
from marea.protocol.stats import ParametrosPromocion, intervalo
from marea.protocol.zones import ZONES_PATH, Zones, file_hash, load_zones

NOMBRE = "caja_v1"
#: Código que fija la huella del evaluador en la solicitud (``vault.huella_evaluador``): si
#: cambia, una solicitud pendiente ya no puede ejecutarse ni reintentarse.
ARCHIVOS_EVALUADOR = tuple(
    str(Path(__file__).with_name(n)) for n in ("caja.py", "caja_runner.py", "stats.py")
)
VERSIONES = Path("vivo") / "versiones.yaml"
PERFIL = Path("perfiles") / "perfil_consumo.parquet"
SECRETO = "MAREA_SEMILLA_SECRETA"
TIMEOUT_S = 8 * 3600
TOLERANCIA_EUR_DIA = 0.01  # la misma que ``exp verify``
#: Verdad del simulador (paso nominal en minutos). El consumo se genera en la apertura.
SERIES_VERDAD = {"omie_precio": 15, "meteo_real__zaragoza": 60}
PASO_PREVISION_MIN = 60
#: Columnas que leen el simulador (FV con pvlib, temperatura) y los previsores de E7.
COLUMNAS_METEO = (
    "shortwave_radiation",
    "direct_normal_irradiance",
    "diffuse_radiation",
    "temperature_2m",
    "wind_speed_10m",
)
COLUMNAS = {
    "omie_precio": ("precio_es", "resolucion_min"),
    "meteo_real__zaragoza": COLUMNAS_METEO,
}
COLUMNAS_PREVISION = (*COLUMNAS_METEO, "wind_speed_100m", "plazo_dias")
#: Horizontes en los que cada fuente debe estar disponible en tau (14:00 de D-1): el precio
#: de D (horizonte 1) y las previsiones de D y D+1 (horizontes 1 y 2). La verdad ERA5 no.
HORIZONTES = {"omie_precio": (1,), "meteo_real__zaragoza": ()}
COLUMNAS_PERFIL = ("tipo_dia", "mes", "cuarto", "pu")
AVISO = (
    "Cliente HIPOTÉTICO y SIMULADO. Evidencia confirmatoria de la caja fuerte "
    "(2026-01-01 a 2026-12-13), una sola apertura."
)
DECLARACIONES = (
    "Los modelos del periodo en vivo ya entrenaron con datos de 2026 (permiso "
    "vivo_entrenamiento, PROTOCOLO §8); el candidato evaluado aquí no.",
    "C* es la más barata de C y C2 en el total de la caja (misma definición que en "
    "Desarrollo); el desglose mensual usa ese mismo C*.",
    "El cliente de la caja (consumo y flota) usa la semilla secreta del rol caja.",
)


# --- candidato y configuración -------------------------------------------------------------


@dataclass(frozen=True)
class Candidato:
    etiqueta: str
    commit: str
    arbol: str
    config: str  # ruta relativa al repositorio
    config_sha256: str


def candidato(repo: Path, etiqueta: str) -> Candidato:
    """Etiqueta congelada + su configuración (``vivo/versiones.yaml``, bytes de la etiqueta)."""
    commit = gitutil.tag_commit(repo, etiqueta)
    if commit is None:
        raise ProtocolError(f"No existe la etiqueta git {etiqueta!r}")
    path = Path(repo) / VERSIONES
    if not path.is_file():
        raise ProtocolError(f"Falta {VERSIONES.as_posix()}")
    versiones = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("versiones") or []
    rutas = [v.get("config") for v in versiones if v.get("etiqueta") == etiqueta]
    if len(rutas) != 1 or not rutas[0]:
        raise ProtocolError(f"{etiqueta!r} no tiene una configuración única en {VERSIONES}")
    raw = gitutil.file_bytes_at(repo, commit, rutas[0])
    if raw is None:
        raise ProtocolError(f"La configuración {rutas[0]} no existe en la etiqueta {etiqueta!r}")

    sha = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    return Candidato(etiqueta, commit, gitutil.tag_tree(repo, etiqueta), rutas[0], sha)


ZONAS_REL = "src/marea/protocol/zones.yaml"


def comprobar_zonas(repo: Path, cand: Candidato, zones_path: Path = ZONES_PATH) -> str:
    """El candidato (que carga sus propias zonas) debe tener las zonas bloqueadas vigentes."""
    raw = gitutil.file_bytes_at(repo, cand.commit, ZONAS_REL)
    vigente = file_hash(zones_path)
    if raw is None or hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() != vigente:
        raise ProtocolError(f"Las zonas de {cand.etiqueta!r} no son las bloqueadas vigentes")
    return vigente


def series_requeridas(cfg: dict) -> dict[str, int]:
    """Series que deben cubrir la caja: verdad + previsiones meteorológicas del candidato."""
    from marea.forecast.meteo import SERIE_PRINCIPAL, SERIE_RESPALDO

    out = dict(SERIES_VERDAD)
    meteo = {SERIE_PRINCIPAL, SERIE_RESPALDO}  # las usa el consumo LightGBM por defecto
    for var, spec in (cfg.get("previsores") or {}).items():
        spec = spec or {}
        meteo.update(spec[k] for k in ("serie", "respaldo") if spec.get(k))
        if var == "precio" and spec.get("tipo") == "lgbm":
            puntos = spec.get("puntos", ("zaragoza", "madrid", "sevilla", "badajoz"))
            meteo.update(f"meteo_prev__ecmwf_ifs025__{p}" for p in puntos)
    out.update({s: PASO_PREVISION_MIN for s in sorted(meteo)})
    return out


def series_respaldo(cfg: dict) -> set[str]:
    """Previsiones que SOLO hacen de respaldo: sus valores solo rellenan huecos de la
    principal, que debe estar completa y disponible en cada tau. Para ellas solo bloquean las
    columnas ausentes; el resto es aviso."""
    from marea.forecast.meteo import SERIE_PRINCIPAL, SERIE_RESPALDO

    principales, respaldos = {SERIE_PRINCIPAL}, {SERIE_RESPALDO}
    for var, spec in (cfg.get("previsores") or {}).items():
        spec = spec or {}
        if spec.get("serie"):
            principales.add(spec["serie"])
        if spec.get("respaldo"):
            respaldos.add(spec["respaldo"])
        if var == "precio" and spec.get("tipo") == "lgbm":
            puntos = spec.get("puntos", ("zaragoza", "madrid", "sevilla", "badajoz"))
            principales.update(f"meteo_prev__ecmwf_ifs025__{p}" for p in puntos)
    return respaldos - principales


# --- cobertura (solo metadatos) --------------------------------------------------------------


def cobertura_caja(zones: Zones, series: dict[str, int], root: Path | None = None) -> dict:
    """Días de la caja sin todos sus instantes, por serie. Solo lee ``ts_utc``."""
    v = zones.vault
    out = {}
    for serie, paso in series.items():
        c = cobertura(serie, v.start_utc, v.end_utc, root=root, zones=zones)
        esperados = c["esperados_15min"] * 15 // paso
        malos = c.loc[c["instantes"] < esperados, "dia"]
        out[serie] = {
            "dias": len(c),
            "dias_incompletos": len(malos),
            "primer_incompleto": str(malos.min()) if len(malos) else None,
            "ultimo_completo": str(c.loc[c["instantes"] >= esperados, "dia"].max())
            if (c["instantes"] >= esperados).any()
            else None,
        }
    return out


def _archivos(root: Path, serie: str, inicio: pd.Timestamp, fin: pd.Timestamp) -> list[Path]:
    return [
        f
        for sub in (LIBRE_DIR, RESTRINGIDO_DIR)
        for f in _partitions(root / sub / serie, inicio, fin)
    ]


def auditar_serie(
    serie: str,
    paso: int,
    *,
    inicio: pd.Timestamp,
    fin: pd.Timestamp,
    historia: pd.Timestamp,
    root: Path,
) -> list[str]:
    """Comprobaciones internas de una fuente en [inicio, fin). Devuelve SOLO los nombres de
    las comprobaciones que fallan: nunca valores ni recuentos.

    - columnas requeridas en todas las particiones desde ``historia`` (esquema);
    - sin nulos ni NaN en las columnas requeridas, ``ts_utc`` y ``available_at``;
    - instantes alineados con la rejilla del paso (y resolución de 15 min en OMIE);
    - disponibilidad en tau de cada horizonte (``HORIZONTES``; previsiones: 1 y 2; el
      horizonte 2 no se exige al primer día, que se decide antes del tramo).
    """
    import pyarrow.parquet as pq

    from marea.forecast.base import corte_horizonte

    prevision = serie not in COLUMNAS
    cols = list(COLUMNAS_PREVISION if prevision else COLUMNAS[serie])
    horizontes = (1, 2) if prevision else HORIZONTES[serie]
    fallos = []
    if any(set(cols) - set(pq.read_schema(f).names) for f in _archivos(root, serie, historia, fin)):
        fallos.append("columnas requeridas ausentes")
        return fallos
    archivos = _archivos(root, serie, inicio, fin)
    if not archivos:
        return ["sin datos"]
    df = pd.concat(
        [pd.read_parquet(f, columns=["ts_utc", "available_at", *cols]) for f in archivos],
        ignore_index=True,
    )
    ts = pd.to_datetime(df["ts_utc"], utc=True)
    df = df[(ts >= inicio) & (ts < fin)]
    if df.isna().any().any():
        fallos.append("nulos o NaN en columnas requeridas")
        df = df.dropna(subset=["ts_utc", "available_at"])
    ts = pd.to_datetime(df["ts_utc"], utc=True)
    if ((ts.dt.minute % paso) != 0).any() or (ts.dt.second != 0).any():
        fallos.append("instantes fuera de la rejilla")
    if serie == "omie_precio" and (df["resolucion_min"] != 15).any():
        fallos.append("resolución distinta de 15 min")
    disp = df.assign(ts_utc=ts).groupby("ts_utc")["available_at"].min()
    disp = pd.to_datetime(disp, utc=True)
    dia = pd.DatetimeIndex(disp.index).tz_convert("Europe/Madrid").date
    primero = inicio.tz_convert("Europe/Madrid").date()
    for h in horizontes:
        corte = corte_horizonte(disp.index, h).to_numpy()
        tarde = disp.to_numpy() > corte
        if h == 2:
            tarde &= dia != primero
        if tarde.any():
            fallos.append(f"no disponible a tiempo en el horizonte {h}")
    return fallos


def validar_perfil(path: Path) -> list[str]:
    """Perfil de consumo (``consumo.generar_consumo``): rejilla completa y ``pu`` válido."""
    if not path.is_file():
        return ["falta el perfil de consumo"]
    perfil = pd.read_parquet(path)
    if set(COLUMNAS_PERFIL) - set(perfil.columns):
        return ["perfil sin las columnas requeridas"]
    fallos = []
    claves = perfil[["tipo_dia", "mes", "cuarto"]].drop_duplicates()
    completo = (
        len(claves) == len(perfil) == 3 * 12 * 96
        and set(perfil["tipo_dia"]) == {"laborable", "sabado", "festivo"}
        and set(perfil["mes"]) == set(range(1, 13))
        and set(perfil["cuarto"]) == set(range(96))
    )
    if not completo:
        fallos.append("perfil sin la rejilla completa (tipo de día x mes x cuarto)")
    pu = pd.to_numeric(perfil["pu"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(pu).all() or (pu < 0).any():
        fallos.append("perfil con valores no válidos")
    return fallos


def precomprobar(
    repo: Path,
    etiqueta: str,
    *,
    zones_path: Path = ZONES_PATH,
    root: Path | None = None,
    codigo: bool = True,
) -> dict:
    """Falla limpio (``ProtocolError``) si la caja no puede evaluarse entera. Sin leer valores."""
    zones = load_zones(zones_path)
    cand = candidato(repo, etiqueta)
    cfg = yaml.safe_load(gitutil.file_bytes_at(repo, cand.commit, cand.config).decode("utf-8"))
    comprobar_zonas(repo, cand, zones_path)
    root = Path(root) if root is not None else DATA_ROOT
    problemas = []
    if not os.environ.get(SECRETO):
        problemas.append(f"falta {SECRETO} en el entorno (semilla del cliente de la caja)")
    problemas += validar_perfil(root / PERFIL)
    if (REPORTS_DIR / "caja" / etiqueta).exists():
        problemas.append(f"ya existe {(REPORTS_DIR / 'caja' / etiqueta).as_posix()}")
    requeridas = series_requeridas(cfg)
    respaldo = series_respaldo(cfg)
    cob = cobertura_caja(zones, requeridas, root)
    fuentes, avisos = {}, []
    for serie, c in cob.items():
        fallos = []
        if c["dias_incompletos"]:
            fallos.append(
                f"{c['dias_incompletos']} días de la caja incompletos "
                f"(primero {c['primer_incompleto']})"
            )
        fallos += auditar_serie(
            serie,
            requeridas[serie],
            inicio=zones.vault.start_utc,
            fin=zones.vault.end_utc,
            historia=zones.zonas["pre_entrenamiento"].start_utc,
            root=root,
        )
        bloquean = [
            f for f in fallos if serie not in respaldo or f == "columnas requeridas ausentes"
        ]
        problemas += [f"{serie}: {f}" for f in bloquean]
        avisos += [f"{serie} (respaldo): {f}" for f in fallos if f not in bloquean]
        fuentes[serie] = "falla" if bloquean else ("aviso" if fallos else "ok")
    informes = REPORTS_DIR / "caja"
    try:
        informes.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=informes, prefix=".prueba-"):
            pass
    except OSError:
        problemas.append(f"no se puede escribir en {informes.as_posix()}")
    if problemas:
        raise ProtocolError("La caja no puede evaluarse entera: " + "; ".join(problemas))
    if codigo:
        try:
            with worktree(repo, cand.commit) as wt:
                _comprobar_arbol(wt, cand.arbol)
                _runner(wt, cand.config, ["--comprobar"], timeout=600)
        except (RuntimeError, subprocess.SubprocessError) as exc:
            raise ProtocolError(f"El código de {etiqueta!r} no puede ejecutarse: {exc}") from exc
    return {
        "evaluador": NOMBRE,
        "config": cand.config,
        "config_sha256": cand.config_sha256,
        "cobertura": {s: c["dias"] - c["dias_incompletos"] for s, c in cob.items()},
        "fuentes": fuentes,
        "avisos": avisos,
        "dias_caja": next(iter(cob.values()))["dias"],
    }


# --- ejecución del candidato congelado ---------------------------------------------------------


@contextmanager
def worktree(repo: Path, commit: str) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="marea-caja-") as tmp:
        wt = Path(tmp) / "wt"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--detach", str(wt), commit],
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            yield wt
        finally:
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)],
                capture_output=True,
            )


def _comprobar_arbol(wt: Path, arbol: str) -> None:
    real = gitutil._git(wt, "rev-parse", "HEAD^{tree}").stdout.strip()
    if real != arbol:
        raise ProtocolError(f"El worktree no tiene el árbol del candidato ({real[:10]})")


def _runner(wt: Path, config: str, args: list[str], *, timeout: int) -> str:
    """Ejecuta ``caja_runner`` con el código del worktree (``python -c <fuente>``)."""
    fuente = Path(caja_runner.__file__).read_text(encoding="utf-8")
    env = {
        **os.environ,
        "PYTHONPATH": str(wt / "src"),
        "MAREA_RAIZ": str(wt),
        "MAREA_DATOS": str(DATA_ROOT),
    }
    with tempfile.TemporaryDirectory(prefix="marea-caja-cwd-") as cwd:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                fuente,
                "--src",
                str(wt / "src"),
                "--config",
                str(wt / config),
                *args,
            ],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
        )
    if proc.returncode != 0:
        # Solo la cola del error: la traza no lleva valores de datos.
        raise RuntimeError(f"caja_runner falló: {proc.stderr.strip()[-800:]}")
    return proc.stdout


def correr_candidato(
    repo: Path,
    cand: Candidato,
    *,
    desde: date,
    hasta: date,
    rol: str,
    salida: Path,
    apertura: str | None = None,
) -> tuple[pd.DataFrame, dict, str]:
    """Costes diarios del candidato congelado en [desde, hasta]. Escribe ``salida/dias.parquet``."""
    with worktree(repo, cand.commit) as wt:
        _comprobar_arbol(wt, cand.arbol)
        args = ["--desde", str(desde), "--hasta", str(hasta), "--rol", rol]
        args += ["--salida", str(salida)]
        if apertura:
            args += ["--apertura", apertura]
        _runner(wt, cand.config, args, timeout=TIMEOUT_S)
    dias = pd.read_parquet(salida / "dias.parquet")
    resumen = json.loads((salida / "resumen.json").read_text(encoding="utf-8"))
    return dias, resumen, provenance.file_sha256(salida / "dias.parquet")


# --- informe (cifras pre-registradas) -----------------------------------------------------------


def _r(x: float, n: int = 4) -> float:
    return round(float(x), n)


def _bloque_metricas(sub: pd.DataFrame, ref: str) -> dict:
    n = len(sub)
    lineas = list(caja_runner.LINEAS)
    coste = {c: float(sub[c].sum()) for c in lineas}
    ahorro_d = (coste[ref] - coste["D"]) / n
    ahorro_e = (coste[ref] - coste["E"]) / n
    return {
        "dias": n,
        "coste_eur_dia": {c: _r(coste[c] / n) for c in lineas} | {"C*": _r(coste[ref] / n)},
        "ahorro_D_vs_Cstar_eur_dia": _r(ahorro_d),
        "ahorro_E_vs_Cstar_eur_dia": _r(ahorro_e),
        "fraccion_D_sobre_E": _r(ahorro_d / ahorro_e) if abs(ahorro_e) > 1e-9 else None,
        "dias_D_peor_que_Cstar": int((sub["D"] > sub[ref]).sum()),
    }


def informe(dias: pd.DataFrame, p: ParametrosPromocion | None = None) -> dict:
    """Cifras pre-registradas a partir de los costes diarios (columnas ``dia`` + líneas)."""
    p = p or ParametrosPromocion()
    dias = dias.sort_values("dia").reset_index(drop=True)
    lineas = list(caja_runner.LINEAS)
    if dias[lineas].isna().any().any() or not len(dias):
        raise ProtocolError("Costes diarios vacíos o con huecos")
    totales = {c: float(dias[c].sum()) for c in lineas}
    ref = comparador(totales)
    d = (dias[ref] - dias["D"]).to_numpy(dtype=float)  # > 0: D ahorra frente a C*
    ic = {str(b): [_r(x) for x in intervalo(d, b, p)] for b in p.bloques}
    mes = pd.to_datetime(dias["dia"]).dt.strftime("%Y-%m")
    mensual = [{"mes": m, **_bloque_metricas(sub, ref)} for m, sub in dias.groupby(mes)]
    total = _bloque_metricas(dias, ref)
    return {
        "comparador": ref,
        **total,
        "ic95_ahorro_D_vs_Cstar_eur_dia": ic,
        "ic_supera_cero_ambos_bloques": all(v[0] > 0 for v in ic.values()),
        "bootstrap": {
            "bloques": list(p.bloques),
            "remuestreos": p.remuestreos,
            "alfa": p.alfa,
            "semilla": p.semilla,
            "funcion": "marea.protocol.stats.intervalo (bootstrap_medias de la promoción)",
        },
        "mensual": mensual,
    }


def comparador(totales: dict[str, float]) -> str:
    from marea.lines.metricas import comparador as _comparador

    return _comparador(totales)


# --- evaluador registrado ---------------------------------------------------------------------


def _dias_caja(zones: Zones) -> int:
    v = zones.vault
    return (v.fin - v.inicio).days + 1


def evaluador_caja_v1(ctx, *, repo: Path | None = None, informes: Path | None = None) -> dict:
    """Evaluador real de la caja. Solo corre dentro de la apertura (``_isolated_vault_access``)."""
    exigir_sin_entrenamiento_vivo(NOMBRE)
    apertura = _VAULT_GRANT.get()
    if apertura is None:
        raise ProtocolError(f"{NOMBRE} solo se ejecuta dentro de una apertura registrada")
    repo = Path(repo) if repo is not None else PROJECT_ROOT
    informes = Path(informes) if informes is not None else REPORTS_DIR
    cand = candidato(repo, ctx.candidato)
    if (cand.commit, cand.arbol) != (ctx.commit, ctx.arbol):
        raise ProtocolError(f"La etiqueta {ctx.candidato!r} no es la de la solicitud")
    zonas_sha = comprobar_zonas(repo, cand)
    zones = ctx.zones
    v = zones.vault
    salida = informes / "caja" / ctx.candidato
    if salida.exists():
        raise ProtocolError(f"{salida} ya existe: la caja solo se evalúa una vez")
    # Todo se prepara en una carpeta de trabajo y se publica al final con un solo rename: un
    # fallo técnico no deja restos y la misma solicitud puede reintentarse.
    salida.parent.mkdir(parents=True, exist_ok=True)
    trabajo = Path(tempfile.mkdtemp(prefix=f".{ctx.candidato}-", dir=salida.parent))
    try:
        dias, res, sha = correr_candidato(
            repo, cand, desde=v.inicio, hasta=v.fin, rol="caja", salida=trabajo, apertura=apertura
        )
        if len(dias) != _dias_caja(zones):
            raise ProtocolError("No se evaluaron todos los días de la caja")
        out = {
            "evaluador": NOMBRE,
            "aviso": AVISO,
            "declaraciones": list(DECLARACIONES),
            "candidato": {
                "etiqueta": cand.etiqueta,
                "commit": cand.commit,
                "arbol": cand.arbol,
                "config": cand.config,
                "config_sha256": cand.config_sha256,
            },
            "evaluador_commit": gitutil.head_commit(repo),
            "zonas_sha256": zonas_sha,
            "banco_sha256": res["banco_sha256"],
            "rango": [str(v.inicio), str(v.fin)],
            "dias_evaluados": len(dias),
            **informe(dias),
            "coste_total_con_liquidacion_eur": {
                k: _r(x, 2) for k, x in res["coste_total_con_liquidacion_eur"].items()
            },
            "respaldos": res["respaldos"],
            "ajustes_modelo": res["ajustes_modelo"],
            "ve_incumplida_kwh": _r(res["ve_incumplida_kwh"], 3),
            "parches": res["parches"],
            "datos_sha256": res["datos_sha256"],
            "dias_parquet": salida.relative_to(informes.parent).as_posix() + "/dias.parquet",
            "dias_sha256": sha,
            "segundos": res["segundos"],
            "memoria_pico_mb": res.get("memoria_pico_mb"),
        }
        canonical(out)  # serializable antes de publicar nada
        (trabajo / "resumen.json").unlink()
        (trabajo / "informe.json").write_text(
            json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(trabajo, salida)
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
    return out


def precomprobar_apertura(vctx, etiqueta: str) -> dict:
    """Gancho de ``vault.request_opening``/``execute_opening`` (antes de consumir nada)."""
    return precomprobar(vctx.repo, etiqueta, zones_path=vctx.zones_path)


# --- ensayo sobre Desarrollo (sin la caja) ----------------------------------------------------


def reproducir_desarrollo(
    repo: Path,
    etiqueta: str,
    *,
    registry,
    exp_id: str,
    desde: date,
    hasta: date,
    comparar_desde: date,
    informes: Path | None = None,
    lineas: tuple[str, ...] = caja_runner.LINEAS,
) -> dict:
    """Mismo camino que la apertura (worktree + subproceso + consumo generado, rol ``dev``)
    sobre [desde, hasta] de Desarrollo; compara con los costes diarios registrados de
    ``exp_id`` desde ``comparar_desde`` (antes: calentamiento del estado y de los modelos).

    Devuelve solo diferencias (nunca cifras de EUR de Desarrollo).
    """
    from marea.protocol.experimentos import _dias

    informes = Path(informes) if informes is not None else REPORTS_DIR
    cand = candidato(repo, etiqueta)
    zones = load_zones()
    if not (zones.zonas["desarrollo"].inicio <= desde <= comparar_desde <= hasta):
        raise ProtocolError("El ensayo debe estar en Desarrollo y comparar dentro del tramo")
    if hasta > zones.zonas["desarrollo"].fin:
        raise ProtocolError("El ensayo no puede pasar de Desarrollo")
    viejo = _dias(registry, exp_id, informes.parent)
    with tempfile.TemporaryDirectory(prefix="marea-ensayo-") as tmp:
        nuevo, res, _ = correr_candidato(
            repo, cand, desde=desde, hasta=hasta, rol="dev", salida=Path(tmp)
        )
    return comparar_ensayo(nuevo, viejo, comparar_desde, lineas) | {
        "candidato": cand.etiqueta,
        "commit": cand.commit,
        "experimento": exp_id,
        "tramo": [str(desde), str(hasta)],
        "parches": res["parches"],
        "ajustes_modelo": res["ajustes_modelo"],
        "respaldos": res["respaldos"],
        "segundos": res["segundos"],
        "memoria_pico_mb": res.get("memoria_pico_mb"),
    }


def comparar_ensayo(
    nuevo: pd.DataFrame,
    viejo: pd.DataFrame,
    desde: date,
    lineas: tuple[str, ...] = caja_runner.LINEAS,
) -> dict:
    a = nuevo.assign(dia=pd.to_datetime(nuevo["dia"]).dt.date).set_index("dia")
    b = viejo.copy()
    b.index = pd.to_datetime(b.index).date
    a = a[a.index >= desde]
    b = b.loc[[d for d in a.index if d in b.index]]
    if len(b) != len(a) or not len(a):
        raise ProtocolError("El experimento registrado no tiene los mismos días que el ensayo")
    cols = [c for c in lineas if c in b.columns]
    dif = (a[cols] - b[cols]).abs()
    return {
        "dias_comparados": len(a),
        "tolerancia_eur_dia": TOLERANCIA_EUR_DIA,
        "max_dif_eur_dia": {c: float(dif[c].max()) for c in cols},
        "dif_media_eur_dia": {c: float((a[c] - b[c]).mean()) for c in cols},
        "dias_fuera_de_tolerancia": {c: int((dif[c] > TOLERANCIA_EUR_DIA).sum()) for c in cols},
        "coincide": bool((dif <= TOLERANCIA_EUR_DIA).all().all()),
    }


__all__ = [
    "NOMBRE",
    "candidato",
    "cobertura_caja",
    "comparar_ensayo",
    "evaluador_caja_v1",
    "informe",
    "precomprobar",
    "reproducir_desarrollo",
    "series_requeridas",
]
