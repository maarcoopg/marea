"""API mínima de solo lectura: resultados en vivo, clasificación y sellos.

No calcula nada: sirve los JSON que exporta ``marea live puntuar`` (``web-data/`` de la rama
``sellos``). Carpeta en ``MAREA_WEB_DATA`` (por defecto ``<raíz>/web-data``). Sin despliegue
todavía; en local: ``uvicorn marea.api.app:app``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query

from marea.config import PROJECT_ROOT

ARCHIVOS = {"resumen": "vivo.json", "resultados": "resultados.json", "sellos": "sellos.json"}


def carpeta() -> Path:
    return Path(os.environ.get("MAREA_WEB_DATA", PROJECT_ROOT / "web-data"))


def _leer(clave: str):
    path = carpeta() / ARCHIVOS[clave]
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Aún no hay {ARCHIVOS[clave]}")
    return json.loads(path.read_text(encoding="utf-8"))


def crear_app() -> FastAPI:
    api = FastAPI(
        title="marea · vivo",
        description="Resultados en vivo de un cliente HIPOTÉTICO y SIMULADO (solo lectura).",
        version="1",
    )

    @api.get("/salud")
    def salud() -> dict:
        return {"ok": True, "datos": {k: (carpeta() / v).is_file() for k, v in ARCHIVOS.items()}}

    @api.get("/vivo")
    def resumen() -> dict:
        return _leer("resumen")

    @api.get("/vivo/clasificacion")
    def clasificacion() -> list:
        return _leer("resumen").get("clasificacion", [])

    @api.get("/vivo/resultados")
    def resultados(
        version: str | None = None,
        desde: str | None = Query(None, description="AAAA-MM-DD"),
        hasta: str | None = Query(None, description="AAAA-MM-DD"),
    ) -> list:
        filas = _leer("resultados")
        return [
            f
            for f in filas
            if (version is None or f["version"] == version)
            and (desde is None or f["dia"] >= desde)
            and (hasta is None or f["dia"] <= hasta)
        ]

    @api.get("/vivo/sellos")
    def sellos(dia: str | None = None, version: str | None = None) -> list:
        return [
            s
            for s in _leer("sellos")
            if (dia is None or s.get("dia") == dia)
            and (version is None or s.get("version") == version)
        ]

    return api


app = crear_app()
