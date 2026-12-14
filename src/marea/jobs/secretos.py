"""Secretos del proceso en vivo: variable de entorno (Actions) o fichero en ``~/.marea``.

Nunca se escriben en el repositorio, en registros ni en logs: estas funciones solo dicen
SI existen (``describir``), nunca su valor.

- ``MAREA_SEMILLA_SECRETA`` / ``~/.marea/semilla_secreta``: semilla del cliente simulado
  en vivo (``marea.consumo`` la lee del entorno, y solo con el permiso del proceso en vivo).
- ``MAREA_ESIOS_TOKEN`` / ``~/.marea/esios_token``: token de ESIOS (solo si hace falta).
"""

from __future__ import annotations

import os
from pathlib import Path

DIRECTORIO = Path(os.environ.get("MAREA_SECRETOS", Path.home() / ".marea"))
SEMILLA = ("MAREA_SEMILLA_SECRETA", "semilla_secreta")
ESIOS = ("MAREA_ESIOS_TOKEN", "esios_token")


def leer(nombre: tuple[str, str], directorio: Path | None = None) -> str | None:
    """Valor del secreto (entorno primero, después fichero) o None si no está."""
    var, fichero = nombre
    valor = os.environ.get(var, "").strip()
    if valor:
        return valor
    path = Path(directorio or DIRECTORIO) / fichero
    if path.is_file():
        valor = path.read_text(encoding="utf-8").strip()
        return valor or None
    return None


def cargar_semilla(directorio: Path | None = None) -> bool:
    """Deja la semilla secreta en el entorno del proceso (la lee ``marea.consumo``)."""
    valor = leer(SEMILLA, directorio)
    if valor is None:
        return False
    os.environ[SEMILLA[0]] = valor
    return True


def describir(directorio: Path | None = None) -> dict[str, bool]:
    """Qué secretos hay disponibles (sin revelar nada)."""
    return {n[0]: leer(n, directorio) is not None for n in (SEMILLA, ESIOS)}
