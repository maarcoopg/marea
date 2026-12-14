"""Sensibilidades predefinidas del banco (ANÁLISIS: no es candidato, no cuenta en N).

Corre el campeón (su configuración registrada, byte a byte) sobre todo Desarrollo con cada
punto de ``banco/v1/sensibilidades.yaml``: un parámetro cada vez (más los casos combinados
predefinidos). En cada punto se recalculan TODAS las líneas (A, B, C, C2, D y E) con el banco
modificado, así que el ahorro de D se mide frente al C* de esa misma variante. Los puntos
que coinciden con el banco base no se recalculan: su resultado es el del campeón.

Cada punto calculado se registra como entrada ``analisis_sensibilidad`` en la cadena (la
escribe solo el proceso principal, en orden de llegada; los cálculos van en paralelo).
No promueve nada ni cambia el campeón. Cliente HIPOTÉTICO y SIMULADO.
"""

from __future__ import annotations

import math
import os
import re
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from marea.banco import bloqueo, load_banco
from marea.banco.modelo import leer_raw
from marea.config import REPORTS_DIR
from marea.data.loader import exigir_sin_entrenamiento_vivo
from marea.errors import ProtocolError
from marea.protocol import gitutil
from marea.protocol.experimentos import (
    AVISO,
    _comprobar_entorno,
    _ejecutar,
    _json,
    _resultado,
    campeon,
    cargar_config,
    comprobar_config,
)
from marea.protocol.registry import Registry
from marea.protocol.zones import ZONES_PATH, load_zones

TIPO = "analisis_sensibilidad"
SENSIBILIDADES = bloqueo.BANCO_DIR / "sensibilidades.yaml"


@dataclass(frozen=True)
class Punto:
    grupo: str  # "una_a_una" o "combinadas"
    clave: str  # clave del YAML (o nombre del caso combinado)
    indice: int | None
    valor: object
    cliente: str = "mixto"
    escenario: str = "base"
    cambios: dict = field(default_factory=dict)
    base: bool = False

    @property
    def id(self) -> str:
        return self.clave if self.indice is None else f"{self.clave}[{self.indice}]"

    @property
    def carpeta(self) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", self.id).strip("_")


def _cerca(a: object, b: object) -> bool:
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_cerca(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    return a == b


def valor_base(raw: dict, clave: str, cliente: str) -> object:
    """Valor que tiene ``clave`` en el banco sin modificar."""
    if clave == "cliente":
        return cliente
    if clave == "escenario":
        return "base"
    if clave == "comunes.bateria.ventana_soc":
        b = raw["clientes"]["comunes"]["bateria"]
        return [b["soc_min"], b["soc_max"]]
    if clave == "precios.margen_mas_ajustes_eur_kwh":
        c = raw["precios"]["compra"]
        return c["margen_eur_kwh"] + c["ajustes_eur_kwh"]
    partes = clave.split(".")
    nodo = raw["clientes"] if partes[0] == "comunes" else raw
    for p in partes:
        if p not in nodo:
            raise ProtocolError(f"Sensibilidad desconocida: {clave}")
        nodo = nodo[p]
    return nodo


def _punto(grupo: str, clave: str, indice, valor, cambios: dict, cliente: str) -> Punto:
    cli, esc, resto = cliente, "base", {}
    for k, v in cambios.items():
        if k == "cliente":
            cli = v
        elif k == "escenario":
            esc = v
        else:
            resto[k] = v
    return Punto(grupo, clave, indice, valor, cli, esc, resto)


def puntos(cliente: str = "mixto", path: Path = SENSIBILIDADES) -> list[Punto]:
    """Todos los puntos predefinidos, marcando los que coinciden con el banco base."""
    s = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    raw = leer_raw(Path(path).parent)
    out = []
    for clave, valores in s["una_a_una"].items():
        base = valor_base(raw, clave, cliente)
        for i, v in enumerate(valores):
            p = _punto("una_a_una", clave, i, v, {clave: v}, cliente)
            out.append(Punto(**{**asdict(p), "base": _cerca(v, base)}))
    for nombre, cambios in (s.get("combinadas") or {}).items():
        base = all(_cerca(v, valor_base(raw, k, cliente)) for k, v in cambios.items())
        p = _punto("combinadas", nombre, None, cambios, dict(cambios), cliente)
        out.append(Punto(**{**asdict(p), "base": base}))
    return out


def _calcular(
    punto: Punto,
    config: Path,
    zones_path: Path,
    informes: Path | None,
    repo: Path,
    nombre_analisis: str,
) -> dict:
    """Corre un punto (en un proceso aparte). No toca el registro."""
    t0 = time.perf_counter()
    cfg, _ = cargar_config(config)
    banco = load_banco(punto.cliente, cambios=punto.cambios or None, escenario=punto.escenario)
    salida = (
        informes / "sensibilidades" / nombre_analisis / punto.carpeta
        if informes is not None
        else None
    )
    out = _ejecutar(
        {**cfg, "cliente": punto.cliente},
        f"{cfg.get('nombre', 'campeon')}+{punto.id}",
        zones=load_zones(zones_path),
        zones_path=zones_path,
        loader=None,
        banco=banco,
        desde=None,
        hasta=None,
        informes=informes,
        salida=salida,
        repo=repo,
        series=None,
    )
    r = out["resumen"]
    r["segundos"]["punto"] = round(time.perf_counter() - t0, 1)
    if salida is not None:
        _json(salida / "resumen.json", {"aviso": AVISO, "punto": asdict(punto), **r})
    return r


def correr_sensibilidades(
    config: Path,
    *,
    registry: Registry,
    zones_path: Path = ZONES_PATH,
    informes: Path | None = REPORTS_DIR,
    procesos: int = 1,
    solo: list[str] | None = None,
    comprobar_git: bool = True,
    path: Path = SENSIBILIDADES,
    calcular=_calcular,
    al_terminar=None,
) -> list[dict]:
    """Corre los puntos no-base (o los de ``solo``) y registra cada uno al terminar."""
    exigir_sin_entrenamiento_vivo("exp sensibilidades")
    cid = campeon(registry)
    if cid is None:
        raise ProtocolError("No hay campeón: las sensibilidades se corren sobre el campeón")
    previo = _resultado(registry, cid)
    cfg, cfg_sha = cargar_config(config)
    if cfg_sha != previo["config_sha256"]:
        raise ProtocolError(f"{Path(config).name} no es la configuración registrada de {cid}")
    commit = None
    if comprobar_git:
        if not gitutil.is_clean(registry.repo, ignore_prefixes=registry._registry_prefix()):
            raise ProtocolError("Árbol git con cambios fuera de registry/: confirma antes")
        commit = gitutil.head_commit(registry.repo)
        comprobar_config(registry.repo, commit, config)
        _comprobar_entorno(registry.repo)
    s = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    nombre = f"sensibilidades-{s['version']}-{cid}"
    todos = puntos(cfg.get("cliente", "mixto"), path)
    if solo:
        desconocidos = set(solo) - {p.id for p in todos}
        if desconocidos:
            raise ProtocolError(f"Puntos desconocidos: {sorted(desconocidos)}")
        pendientes = [p for p in todos if p.id in solo and not p.base]
    else:
        pendientes = [p for p in todos if not p.base]

    def registrar(p: Punto, r: dict) -> dict:
        datos = {
            "analisis": nombre,
            "punto": p.id,
            "grupo": p.grupo,
            "clave": p.clave,
            "indice": p.indice,
            "valor": p.valor,
            "cliente": p.cliente,
            "escenario": p.escenario,
            "cambios": p.cambios,
            "campeon": cid,
            "commit": commit,
            "config": Path(config).name,
            "config_sha256": cfg_sha,
            "banco_sha256": r["banco_sha256"],
            "nivel2": r["nivel2"],
            "nivel1": r["nivel1"],
            "datos_manifiesto_sha256": r["datos"]["manifiesto_sha256"],
            "dias_sha256": r.get("dias_sha256"),
            "segundos": r["segundos"],
            "informe": r.get("informe"),
        }
        e = registry.experiments.append(TIPO, datos)
        if al_terminar is not None:
            al_terminar(p, datos)
        return e

    args = (Path(config).resolve(), zones_path, informes, registry.repo, nombre)
    hechos = []
    if procesos <= 1:
        for p in pendientes:
            hechos.append(registrar(p, calcular(p, *args)))
    else:
        with ProcessPoolExecutor(max_workers=procesos) as ex:
            fut = {ex.submit(calcular, p, *args): p for p in pendientes}
            for f in as_completed(fut):
                hechos.append(registrar(fut[f], f.result()))
    registry.write_leaderboard()
    return hechos


def resultados(registry: Registry, cid: str | None = None) -> dict[str, dict]:
    """Último resultado registrado de cada punto (id -> datos) para el campeón ``cid``."""
    cid = cid or campeon(registry)
    out = {}
    for e in registry.experiments.entries():
        if e["tipo"] == TIPO and e["datos"]["campeon"] == cid:
            out[e["datos"]["punto"]] = e["datos"]
    return out


def resumen_texto(datos: dict) -> str:
    t = datos["nivel2"]["total"]
    return (
        f"{datos['punto']}: ahorro D {t['ahorro_D_eur_dia']} EUR/día vs {t['comparador']}, "
        f"fracción vs E {t['fraccion_D_sobre_E']} ({datos['segundos'].get('punto')} s)"
    )


def procesos_por_defecto() -> int:
    return max(1, min(4, (os.cpu_count() or 2) // 4))


__all__ = [
    "SENSIBILIDADES",
    "TIPO",
    "Punto",
    "correr_sensibilidades",
    "procesos_por_defecto",
    "puntos",
    "resultados",
    "resumen_texto",
    "valor_base",
]
