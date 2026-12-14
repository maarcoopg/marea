"""Sellado de los planes del vivo (PROTOCOLO §0.9, §9) y almacén de estado versionado.

El estado del vivo vive en una carpeta que es un checkout de la rama ``sellos`` (en
Actions) o una carpeta cualquiera (ensayos y pruebas)::

    registry/seals.jsonl         cadena encadenada por hash (``marea.protocol.registry``)
    planes/<AAAA-MM-DD>/<v>.json plan sellado de cada versión y línea (solo el día D)
    tiempo/<AAAA-MM-DD>/<v>.tsr  sello de tiempo RFC 3161 de la entrada ``sello`` (TSA externa)
    estado/<v>.json              último estado REAL simulado de cada versión (puntuación)
    resultados.jsonl             costes diarios por versión (puntuación)
    web-data/*.json              export estático para la web y la API

Tipos de entrada de la cadena:

- ``alta``: primera vez que el proceso ve una versión congelada (etiqueta git). Su
  ``primer_dia`` es la fecha de congelación: se puntúa solo desde ahí.
- ``sello``: plan de D con ``plan_sha256`` (contenido del fichero del plan),
  ``entradas_sha256`` (lo que vio el planificador en ``tau``), commit del código, id de la
  ejecución de Actions y si llegó antes del corte. La hora la acredita un sello de tiempo
  RFC 3161 de una TSA externa sobre el hash de la entrada (``marea.jobs.tiempo``), no git.
- ``respaldo``: no hubo plan válido (fallo, tarde, sin ejecución, sin tarifa): se aplica
  la regla C. El día cuenta igual.

Alterar un plan ya sellado (o la cadena) rompe ``verificar``.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from marea.protocol.registry import Chain, canonical

FORMATO_PLAN = 1


def plan_sha256(plan: dict) -> str:
    return hashlib.sha256(canonical(plan).encode("utf-8")).hexdigest()


def info_ejecucion() -> dict:
    """Identificadores de la ejecución de GitHub Actions (vacíos fuera de Actions)."""
    env = os.environ
    return {
        "run_id": env.get("GITHUB_RUN_ID"),
        "run_attempt": env.get("GITHUB_RUN_ATTEMPT"),
        "repositorio": env.get("GITHUB_REPOSITORY"),
        "commit_codigo": env.get("GITHUB_SHA"),
    }


@dataclass
class AlmacenVivo:
    raiz: Path

    def __post_init__(self) -> None:
        self.raiz = Path(self.raiz)

    # --- rutas ------------------------------------------------------------------------
    @property
    def cadena(self) -> Chain:
        return Chain(self.raiz / "registry" / "seals.jsonl")

    def ruta_plan(self, dia: date, version: str) -> Path:
        return self.raiz / "planes" / dia.isoformat() / f"{version}.json"

    def ruta_estado(self, version: str) -> Path:
        return self.raiz / "estado" / f"{version}.json"

    def ruta_prueba(self, dia: date, version: str) -> Path:
        return self.raiz / "tiempo" / dia.isoformat() / f"{version}.tsr"

    def guardar_prueba(self, dia: date, version: str, token: bytes) -> Path:
        path = self.ruta_prueba(dia, version)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(token)
        return path

    def leer_prueba(self, dia: date, version: str) -> bytes | None:
        path = self.ruta_prueba(dia, version)
        return path.read_bytes() if path.is_file() else None

    @property
    def resultados(self) -> Path:
        return self.raiz / "resultados.jsonl"

    @property
    def web(self) -> Path:
        return self.raiz / "web-data"

    # --- planes -------------------------------------------------------------------------
    def guardar_plan(self, plan: dict) -> tuple[Path, str]:
        dia = date.fromisoformat(plan["dia"])
        path = self.ruta_plan(dia, plan["version"])
        if path.exists():
            raise FileExistsError(f"Ya hay plan de {plan['version']} el {dia}: no se reescribe")
        path.parent.mkdir(parents=True, exist_ok=True)
        texto = canonical(plan)
        path.write_text(texto + "\n", encoding="utf-8", newline="\n")
        return path, plan_sha256(plan)

    def leer_plan(self, dia: date, version: str) -> dict | None:
        path = self.ruta_plan(dia, version)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    # --- cadena -----------------------------------------------------------------------
    def entradas(self) -> list[dict]:
        return self.cadena.entries()

    def anotar(self, tipo: str, datos: dict, *, now=None) -> dict:
        return self.cadena.append(tipo, datos, now=now)

    def altas(self) -> dict[str, dict]:
        return {e["datos"]["version"]: e for e in self.entradas() if e["tipo"] == "alta"}

    def por_dia(self, version: str) -> dict[date, dict]:
        """Última entrada (sello o respaldo) de cada día para ``version``."""
        out: dict[date, dict] = {}
        for e in self.entradas():
            if e["tipo"] in ("sello", "respaldo") and e["datos"]["version"] == version:
                out[date.fromisoformat(e["datos"]["dia"])] = e
        return out

    def sello_valido(self, version: str, dia: date) -> dict | None:
        """Sello puntual de ``version`` para ``dia`` cuyo plan coincide con su hash."""
        for e in self.entradas():
            d = e["datos"]
            if (
                e["tipo"] == "sello"
                and d["version"] == version
                and d["dia"] == dia.isoformat()
                and d["a_tiempo"]
            ):
                plan = self.leer_plan(dia, version)
                if plan is not None and plan_sha256(plan) == d["plan_sha256"]:
                    return e
        return None

    def verificar(self) -> list[str]:
        """Problemas de la cadena y de los planes sellados (vacía si todo cuadra)."""
        problemas = list(self.cadena.verify())
        for e in self.entradas():
            if e["tipo"] != "sello":
                continue
            d = e["datos"]
            plan = self.leer_plan(date.fromisoformat(d["dia"]), d["version"])
            if plan is None:
                problemas.append(f"Falta el plan sellado de {d['version']} el {d['dia']}")
            elif plan_sha256(plan) != d["plan_sha256"]:
                problemas.append(f"Plan de {d['version']} el {d['dia']} distinto de su sello")
        return problemas
