"""Evaluador ``caja_v1`` de la caja fuerte (PROTOCOLO §6, «Evaluador caja_v1»). Pre-registrado.

Qué hace, en orden (todo fijado antes de abrir, nada se elige a la vista del resultado):

1. **Precomprobación** (``precomprobar``; paso 1 de ``vault open`` ANTES de registrar la
   solicitud y otra vez en el paso 2 antes de ``apertura_iniciada``, así que un fallo aquí
   nunca consume la apertura): configuración del candidato en ``vivo/versiones.yaml`` y en
   su etiqueta, secreto de la semilla ``caja``, perfil de consumo, cobertura COMPLETA de la
   verdad y de las previsiones meteorológicas de todos los días de la caja (solo metadatos:
   ``loader.cobertura`` lee la columna ``ts_utc``, nunca valores) y que el código congelado
   del candidato importa y valida su configuración (subproceso ``--comprobar``).
2. **Ejecución** (``evaluador_caja_v1``, dentro de ``_isolated_vault_access``): ``git
   worktree`` del commit del candidato, comprobación de su árbol y subproceso con el código
   CONGELADO (``caja_runner``): líneas A, B, C, C2, E y D día a día sobre toda la caja.
3. **Informe** (``informe``): cifras pre-registradas, agregadas; ``dias.parquet`` se guarda
   en ``reports/caja/<candidato>/`` y su sha256 entra en el informe.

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

import pandas as pd
import yaml

from marea.config import DATA_ROOT, PROJECT_ROOT, REPORTS_DIR
from marea.data.loader import _VAULT_GRANT, cobertura, exigir_sin_entrenamiento_vivo
from marea.errors import ProtocolError
from marea.protocol import caja_runner, gitutil, provenance
from marea.protocol.stats import ParametrosPromocion, intervalo
from marea.protocol.zones import ZONES_PATH, Zones, file_hash, load_zones

NOMBRE = "caja_v1"
VERSIONES = Path("vivo") / "versiones.yaml"
PERFIL = Path("perfiles") / "perfil_consumo.parquet"
SECRETO = "MAREA_SEMILLA_SECRETA"
TIMEOUT_S = 8 * 3600
TOLERANCIA_EUR_DIA = 0.01  # la misma que ``exp verify``
#: Verdad del simulador (paso nominal en minutos). El consumo se genera en la apertura.
SERIES_VERDAD = {"omie_precio": 15, "meteo_real__zaragoza": 60}
PASO_PREVISION_MIN = 60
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
    if not (root / PERFIL).is_file():
        problemas.append(f"falta el perfil de consumo {PERFIL.as_posix()}")
    if (REPORTS_DIR / "caja" / etiqueta).exists():
        problemas.append(f"ya existe {(REPORTS_DIR / 'caja' / etiqueta).as_posix()}")
    cob = cobertura_caja(zones, series_requeridas(cfg), root)
    for serie, c in cob.items():
        if c["dias_incompletos"]:
            problemas.append(
                f"{serie}: {c['dias_incompletos']} días de la caja incompletos "
                f"(primero {c['primer_incompleto']})"
            )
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
    with tempfile.TemporaryDirectory(prefix="marea-caja-salida-") as tmp:
        dias, res, sha = correr_candidato(
            repo, cand, desde=v.inicio, hasta=v.fin, rol="caja", salida=Path(tmp), apertura=apertura
        )
        if len(dias) != _dias_caja(zones):
            raise ProtocolError(f"Se evaluaron {len(dias)} días, no los {_dias_caja(zones)}")
        cifras = informe(dias)
        salida.mkdir(parents=True)
        shutil.copy2(Path(tmp) / "dias.parquet", salida / "dias.parquet")
    if provenance.file_sha256(salida / "dias.parquet") != sha:
        raise ProtocolError("dias.parquet cambió al copiarlo")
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
        **cifras,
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
    }
    (salida / "informe.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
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
    return comparar_ensayo(nuevo, viejo, comparar_desde) | {
        "candidato": cand.etiqueta,
        "commit": cand.commit,
        "experimento": exp_id,
        "tramo": [str(desde), str(hasta)],
        "parches": res["parches"],
        "segundos": res["segundos"],
    }


def comparar_ensayo(nuevo: pd.DataFrame, viejo: pd.DataFrame, desde: date) -> dict:
    a = nuevo.assign(dia=pd.to_datetime(nuevo["dia"]).dt.date).set_index("dia")
    b = viejo.copy()
    b.index = pd.to_datetime(b.index).date
    a = a[a.index >= desde]
    b = b.loc[[d for d in a.index if d in b.index]]
    if len(b) != len(a) or not len(a):
        raise ProtocolError("El experimento registrado no tiene los mismos días que el ensayo")
    cols = [c for c in caja_runner.LINEAS if c in b.columns]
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
