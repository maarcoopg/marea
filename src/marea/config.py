"""Constantes compartidas: rutas del proyecto y zonas horarias."""

from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo


def _find_project_root() -> Path:
    for start in (Path(__file__).resolve().parent, Path.cwd().resolve()):
        for candidate in (start, *start.parents):
            if (candidate / "pyproject.toml").is_file():
                return candidate
    return Path.cwd().resolve()


# --- Rutas -----------------------------------------------------------------
PROJECT_ROOT: Path = Path(os.environ.get("MAREA_RAIZ", _find_project_root())).expanduser().resolve()
REGISTRY_DIRNAME = "registry"
# Almacén de datos (fuera de git): crudos en data/raw, series en data/series y data/vault.
DATA_ROOT: Path = Path(os.environ.get("MAREA_DATOS", PROJECT_ROOT / "data")).expanduser().resolve()
RAW_ROOT: Path = DATA_ROOT / "raw"
# Informes (fuera de git). MAREA_INFORMES permite compartir una carpeta entre worktrees; debe
# llamarse ``reports`` porque el registro guarda las rutas como ``reports/...``.
REPORTS_DIR: Path = (
    Path(os.environ.get("MAREA_INFORMES", PROJECT_ROOT / "reports")).expanduser().resolve()
)

# --- Tiempo ----------------------------------------------------------------
# Todo se guarda en UTC; las decisiones y las fechas de zona usan la hora de España.
TZ_LOCAL = ZoneInfo("Europe/Madrid")
TZ_LOCAL_NAME = "Europe/Madrid"

# Paso temporal único del análisis (OMIE es de 15 min desde el 01/10/2025).
PASO = "15min"
