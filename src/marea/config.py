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

# --- Tiempo ----------------------------------------------------------------
# Todo se guarda en UTC; las decisiones y las fechas de zona usan la hora de España.
TZ_LOCAL = ZoneInfo("Europe/Madrid")
TZ_LOCAL_NAME = "Europe/Madrid"
