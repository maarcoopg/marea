"""Evaluador ``caja_v1`` de la caja fuerte (PROTOCOLO §6, «Evaluador caja_v1»). Pre-registrado.

Qué hace, en orden (todo fijado antes de abrir, nada se elige a la vista del resultado):

1. **Precomprobación** (``precomprobar``; paso 1 de ``vault open`` ANTES de registrar la
   solicitud y otra vez en el paso 2 antes de ``apertura_iniciada``, así que un fallo aquí
   nunca consume la apertura): configuración del candidato en ``vivo/versiones.yaml`` y en
   su etiqueta, secreto de la semilla ``caja``, perfil de consumo, cobertura COMPLETA de la
   verdad y de las previsiones de todos los días de la caja, y ``auditar_serie`` (columnas,
   nulos/NaN/±inf, rejilla, disponibilidad en cada tau: SOLO pasa/falla, nunca valores ni
   recuentos), escritura en ``reports/caja`` y que el código congelado importa, valida su
   configuración y tiene una guarda conocida por hash (subproceso ``--comprobar``).
2. **Ejecución** (``evaluador_caja_v1``, dentro de ``_isolated_vault_access``): ``git
   worktree`` del commit del candidato, comprobación de su árbol y subproceso con el código
   CONGELADO (``caja_runner``): líneas A, B, C, C2, E y D día a día sobre toda la caja. El
   subproceso no escribe nada: devuelve los costes diarios por la tubería.
3. **Informe** (``informe``): cifras pre-registradas, agregadas, en memoria. El sha256 de
   ``dias.parquet`` entra en el informe; ``vault.execute_opening`` lo registra en el log y
   SOLO DESPUÉS ``publicar`` escribe ``reports/caja/<candidato>/``.

Un fallo técnico sin informe no consume la apertura: ``vault.execute_opening`` registra solo
el tipo y la ubicación del error y la misma solicitud puede reintentarse si las ``huellas``
fijadas en la solicitud siguen iguales. Si falla la escritura tras el registro, ``marea vault
recuperar`` regenera los archivos sin contar como apertura.

``reproducir_desarrollo`` ejecuta EXACTAMENTE el mismo camino (worktree + subproceso +
consumo generado) sobre un tramo de Desarrollo y lo compara con los costes diarios
registrados de un experimento: es la prueba del evaluador sin tocar la caja.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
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
    "(2026-01-01 a 2026-12-09), una sola apertura."
)
DECLARACIONES = (
    "Los modelos del periodo en vivo ya entrenaron con datos de 2026 (permiso "
    "vivo_entrenamiento, PROTOCOLO §8); el candidato evaluado aquí no.",
    "C* es la más barata de C y C2 en el total de la caja (misma definición que en "
    "Desarrollo); el desglose mensual usa ese mismo C*.",
    "El cliente de la caja (consumo y flota) usa la semilla secreta del rol caja.",
    "Enmienda 1 (15/12/2026, antes de abrir): el examen termina el 2026-12-09 y no el "
    "2026-12-13, por falta de meteorología observada. Los días 10 a 13 no se usan ni se puntúan.",
)


# --- candidato y configuración -------------------------------------------------------------


@dataclass(frozen=True)
class Candidato:
    etiqueta: str
    commit: str
    arbol: str
    config: str  # ruta relativa al repositorio
    config_sha256: str  # bytes de la config EN EL ÁRBOL DE LA ETIQUETA
    versiones_entrada_sha256: str = ""  # entrada de la etiqueta en vivo/versiones.yaml


def candidato(repo: Path, etiqueta: str) -> Candidato:
    """Etiqueta congelada + su configuración.

    La asignación etiqueta -> config se lee de ``vivo/versiones.yaml`` del COMMIT ``HEAD``
    (nunca del árbol de trabajo): la etiqueta no puede contener su propia entrada, que se
    añade después de congelarla. La config se lee del árbol de la etiqueta.
    """
    commit = gitutil.tag_commit(repo, etiqueta)
    if commit is None:
        raise ProtocolError(f"No existe la etiqueta git {etiqueta!r}")
    texto = gitutil.file_bytes_at(repo, "HEAD", VERSIONES.as_posix())
    if texto is None:
        raise ProtocolError(f"Falta {VERSIONES.as_posix()} en HEAD")
    versiones = (yaml.safe_load(texto.decode("utf-8")) or {}).get("versiones") or []
    entradas = [v for v in versiones if v.get("etiqueta") == etiqueta]
    if len(entradas) != 1 or not entradas[0].get("config"):
        raise ProtocolError(f"{etiqueta!r} no tiene una configuración única en {VERSIONES}")
    ruta = entradas[0]["config"]
    raw = gitutil.file_bytes_at(repo, commit, ruta)
    if raw is None:
        raise ProtocolError(f"La configuración {ruta} no existe en la etiqueta {etiqueta!r}")
    sha = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
    entrada = hashlib.sha256(canonical(entradas[0]).encode("utf-8")).hexdigest()
    return Candidato(etiqueta, commit, gitutil.tag_tree(repo, etiqueta), ruta, sha, entrada)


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
    v = caja_runner.examen(zones)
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


FALLO_NAN = "nulos o NaN en columnas requeridas"
FALLO_TIEMPOS_NULOS = "nulos en ts_utc o available_at"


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
    - ``ts_utc`` y ``available_at`` sin nulos; columnas requeridas sin nulos/NaN y sin
      ±inf (fallos distintos: en un respaldo solo los NaN de valores son aviso);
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
    # ts_utc nulo ANTES del filtro de rango (un NaT nunca cae dentro y pasaría inadvertido).
    if df["ts_utc"].isna().any():
        fallos.append(FALLO_TIEMPOS_NULOS)
        df = df.dropna(subset=["ts_utc"])
    ts = pd.to_datetime(df["ts_utc"], utc=True)
    df = df[(ts >= inicio) & (ts < fin)]
    if df["available_at"].isna().any():
        if FALLO_TIEMPOS_NULOS not in fallos:
            fallos.append(FALLO_TIEMPOS_NULOS)
        df = df.dropna(subset=["available_at"])
    valores = df[cols]
    if valores.isna().any().any():
        fallos.append(FALLO_NAN)
    numericas = valores.select_dtypes("number").to_numpy(dtype=float)
    if np.isinf(numericas).any():
        fallos.append("valores ±inf en columnas requeridas")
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


def bloqueantes(fallos: list[str], *, respaldo: bool) -> list[str]:
    """Fallos que impiden abrir. En una previsión de RESPALDO solo los NaN de valores son
    aviso (solo rellena huecos de la principal y un NaN no rellena nada); rejilla,
    disponibilidad, ±inf, tiempos nulos o columnas ausentes SÍ bloquean."""
    return [f for f in fallos if not respaldo or f != FALLO_NAN]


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
    requeridas = series_requeridas(cfg)
    respaldo = series_respaldo(cfg)
    cob = cobertura_caja(zones, requeridas, root)
    fuentes, avisos = {}, []
    for serie, c in cob.items():
        fallos = []
        if c["dias_incompletos"]:
            fallos.append(f"días de la caja incompletos desde {c['primer_incompleto']}")
        fallos += auditar_serie(
            serie,
            requeridas[serie],
            inicio=caja_runner.examen(zones).start_utc,
            fin=caja_runner.examen(zones).end_utc,
            historia=zones.zonas["pre_entrenamiento"].start_utc,
            root=root,
        )
        bloquean = bloqueantes(fallos, respaldo=serie in respaldo)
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
        # Solo fechas (metadatos de ts_utc), ningún recuento.
        "cobertura": {s: c["ultimo_completo"] for s, c in cob.items()},
        "fuentes": fuentes,
        "avisos": avisos,
        "dias_caja": _dias_caja(zones),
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


def _runner(wt: Path, config: str, args: list[str], *, timeout: int, sanear: bool = False) -> str:
    """Ejecuta ``caja_runner`` con el código del worktree (``python -c <fuente>``).

    El resultado llega por la tubería de la salida estándar (en memoria, nunca en disco).
    ``sanear`` (la caja): un fallo no lleva nada de la salida de errores del subproceso.
    """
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
        if sanear:
            raise RuntimeError(f"caja_runner terminó con el código {proc.returncode}")
        raise RuntimeError(f"caja_runner falló: {proc.stderr.strip()[-800:]}")
    return proc.stdout


def correr_candidato(
    repo: Path,
    cand: Candidato,
    *,
    desde: date,
    hasta: date,
    rol: str,
    apertura: str | None = None,
) -> tuple[pd.DataFrame, dict, bytes]:
    """Costes diarios del candidato congelado en [desde, hasta], TODO en memoria.

    Devuelve la tabla, el resumen del subproceso y los bytes exactos de ``dias.parquet``
    (su sha256 es el que se registra). Nada se escribe en disco.
    """
    with worktree(repo, cand.commit) as wt:
        _comprobar_arbol(wt, cand.arbol)
        args = ["--desde", str(desde), "--hasta", str(hasta), "--rol", rol]
        if apertura:
            args += ["--apertura", apertura]
        salida = _runner(wt, cand.config, args, timeout=TIMEOUT_S, sanear=bool(apertura))
    parquet, resumen = caja_runner.desempaquetar(salida)
    return pd.read_parquet(io.BytesIO(parquet)), resumen, parquet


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
    if not len(dias) or not np.isfinite(dias[lineas].to_numpy(dtype=float)).all():
        raise ProtocolError("Costes diarios vacíos, con huecos o no finitos")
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
    v = caja_runner.examen(zones)
    return (v.fin - v.inicio).days + 1


@dataclass(frozen=True)
class Evaluacion:
    """Resultado de un evaluador con archivos: el informe va al ``vault_log`` ANTES de que
    ``publicar`` escriba nada en disco (``vault.execute_opening``)."""

    informe: dict
    publicar: Callable[[dict], Path]


def carpeta_informe(informes: Path, etiqueta: str) -> Path:
    return Path(informes) / "caja" / etiqueta


def _escribir(path: Path, datos: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(datos)
    os.replace(tmp, path)  # sustituye una versión anterior si la hubiera


def publicar(informes: Path, informe_log: dict, parquet: bytes | None = None) -> Path:
    """Escribe ``reports/caja/<candidato>/`` a partir del informe REGISTRADO en el log.

    Sin ``parquet``, solo restaura ``informe.json`` si el ``dias.parquet`` presente tiene el
    sha256 registrado. Un directorio previo nunca bloquea: los archivos se sustituyen.
    """
    salida = carpeta_informe(informes, informe_log["candidato"]["etiqueta"])
    salida.mkdir(parents=True, exist_ok=True)
    dias = salida / "dias.parquet"
    if parquet is not None:
        if hashlib.sha256(parquet).hexdigest() != informe_log["dias_sha256"]:
            raise ProtocolError("dias.parquet no coincide con el sha256 registrado")
        _escribir(dias, parquet)
    elif not dias.is_file() or provenance.file_sha256(dias) != informe_log["dias_sha256"]:
        raise ProtocolError("dias.parquet falta o no coincide con el sha256 registrado")
    texto = json.dumps(informe_log, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    _escribir(salida / "informe.json", texto.encode("utf-8"))
    return salida


def dias_publicados(informes: Path, informe_log: dict) -> bool:
    """¿Está ya en disco ``dias.parquet`` con el sha256 registrado?"""
    dias = carpeta_informe(informes, informe_log["candidato"]["etiqueta"]) / "dias.parquet"
    return dias.is_file() and provenance.file_sha256(dias) == informe_log["dias_sha256"]


def evaluador_caja_v1(ctx, *, repo: Path | None = None, informes: Path | None = None):
    """Evaluador real de la caja. Solo corre dentro de la apertura (``_isolated_vault_access``).

    No escribe NADA en disco: el subproceso devuelve los costes diarios por la tubería y aquí
    se calcula el informe en memoria. ``vault.execute_opening`` lo registra en el log y solo
    después llama a ``publicar``.
    """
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
    v = caja_runner.examen(zones)
    dias, res, parquet = correr_candidato(
        repo, cand, desde=v.inicio, hasta=v.fin, rol="caja", apertura=apertura
    )
    if len(dias) != _dias_caja(zones):
        raise ProtocolError("No se evaluaron todos los días de la caja")
    salida = carpeta_informe(informes, ctx.candidato)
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
        "dias_sha256": hashlib.sha256(parquet).hexdigest(),
        "segundos": res["segundos"],
        "memoria_pico_mb": res.get("memoria_pico_mb"),
    }
    canonical(out, finito=True)  # sin NaN ni ±inf antes de devolver nada
    return Evaluacion(out, lambda informe_log: publicar(informes, informe_log, parquet))


def _sha_archivo_en_rango(f: Path, fin: pd.Timestamp) -> str:
    """Bytes del archivo; si la partición cruza ``fin`` (el vivo sigue añadiendo filas del
    puente al mismo mes), solo las filas con ``ts_utc < fin``, en orden canónico. Nada se
    muestra: solo sale el hash."""
    if f.stem < _mes_local(fin - pd.Timedelta(microseconds=1)):
        return provenance.file_sha256(f)
    df = pd.read_parquet(f)
    df = df[pd.to_datetime(df["ts_utc"], utc=True) < fin]
    df = df[sorted(df.columns)].sort_values(sorted(df.columns), kind="mergesort")
    filas = pd.util.hash_pandas_object(df, index=False).to_numpy()
    return hashlib.sha256(filas.tobytes()).hexdigest()


def _mes_local(ts: pd.Timestamp) -> str:
    return ts.tz_convert("Europe/Madrid").strftime("%Y-%m")


def manifiesto_entradas(cfg: dict, zones: Zones, root: Path) -> dict:
    """Hash de las entradas de datos (histórico + caja) de todas las series que lee el
    candidato: un hash por archivo, combinados en orden. Solo hashes, nunca valores."""
    inicio = zones.zonas["pre_entrenamiento"].start_utc
    fin = caja_runner.examen(zones).end_utc
    h = hashlib.sha256()
    n = 0
    for serie in sorted(series_requeridas(cfg)):
        for f in _archivos(root, serie, inicio, fin):
            rel = f.relative_to(root).as_posix()
            h.update(f"{rel}\0{_sha_archivo_en_rango(f, fin)}\n".encode())
            n += 1
    return {"sha256": h.hexdigest(), "archivos": n}


def huellas(
    repo: Path,
    etiqueta: str,
    *,
    zones_path: Path = ZONES_PATH,
    root: Path | None = None,
    sal: str | None = None,
) -> dict:
    """Lo que fija la solicitud y deben repetir los reintentos y ``vault recuperar``: árbol
    del candidato, entradas de datos, semilla secreta (HMAC con sal, nunca el secreto),
    perfil de consumo y ``requirements.lock`` del evaluador."""
    zones = load_zones(zones_path)
    root = Path(root) if root is not None else DATA_ROOT
    cand = candidato(repo, etiqueta)
    cfg = yaml.safe_load(gitutil.file_bytes_at(repo, cand.commit, cand.config).decode("utf-8"))
    secreto = os.environ.get(SECRETO)
    if not secreto:
        raise ProtocolError(f"falta {SECRETO} en el entorno (semilla del cliente de la caja)")
    sal = sal or secrets.token_hex(16)
    perfil = root / PERFIL
    lock = Path(repo) / "requirements.lock"
    return {
        "arbol_candidato": cand.arbol,
        "config": {
            "ruta": cand.config,
            "sha256": cand.config_sha256,
            "versiones_entrada_sha256": cand.versiones_entrada_sha256,
        },
        "entradas": manifiesto_entradas(cfg, zones, root),
        "semilla": {
            "sal": sal,
            "hmac_sha256": hmac.new(sal.encode(), secreto.encode(), hashlib.sha256).hexdigest(),
        },
        "perfil_sha256": provenance.file_sha256(perfil) if perfil.is_file() else None,
        "requirements_lock_sha256": provenance.file_sha256(lock) if lock.is_file() else None,
    }


def huellas_apertura(vctx, etiqueta: str, sal: str | None = None) -> dict:
    """Gancho de ``vault`` (solicitud, reintentos y recuperación)."""
    return huellas(vctx.repo, etiqueta, zones_path=vctx.zones_path, sal=sal)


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
    nuevo, res, _ = correr_candidato(repo, cand, desde=desde, hasta=hasta, rol="dev")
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
    firmada = a[cols] - b[cols]
    dif = firmada.abs()
    # Qué días se salen: fecha y diferencia (nunca niveles de coste).
    fuera = [
        {"dia": str(d), "linea": c, "dif_eur": round(float(firmada.at[d, c]), 4)}
        for c in cols
        for d in dif.index[dif[c] > TOLERANCIA_EUR_DIA]
    ]
    return {
        "dias_comparados": len(a),
        "tolerancia_eur_dia": TOLERANCIA_EUR_DIA,
        "max_dif_eur_dia": {c: float(dif[c].max()) for c in cols},
        "dif_media_eur_dia": {c: float((a[c] - b[c]).mean()) for c in cols},
        "dias_fuera_de_tolerancia": {c: int((dif[c] > TOLERANCIA_EUR_DIA).sum()) for c in cols},
        "detalle_fuera_de_tolerancia": fuera[:20],
        "coincide": bool((dif <= TOLERANCIA_EUR_DIA).all().all()),
    }


__all__ = [
    "NOMBRE",
    "Evaluacion",
    "candidato",
    "cobertura_caja",
    "comparar_ensayo",
    "evaluador_caja_v1",
    "huellas",
    "informe",
    "precomprobar",
    "publicar",
    "reproducir_desarrollo",
    "series_requeridas",
]
