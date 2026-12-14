"""Huellas para reproducir y cachear: código, entorno y datos de entrada.

- ``hash_codigo(rutas)``: SHA-256 de los ``.py`` de unas carpetas o archivos del paquete
  (fin de línea normalizado a LF, como el repositorio).
- ``entorno()``: versión de Python, plataforma, paquetes instalados (nombre==versión) y si
  coinciden con ``requirements.lock`` (entorno bloqueado con hashes).
- ``BackendRegistrado``: envuelve el backend del cargador y anota el hash de cada lectura
  (serie, rango, filas): es el manifiesto de datos de un experimento.
- ``origen_datos()``: dónde está el almacén (``MAREA_DATOS``) para el registro.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import sys
from importlib import metadata
from pathlib import Path

import pandas as pd

from marea.config import DATA_ROOT, PROJECT_ROOT
from marea.protocol import provenance
from marea.timeutils import iso_utc

PAQUETE = Path(__file__).resolve().parents[1]
LOCKFILE = "requirements.lock"

#: Código del que dependen las líneas fijas (A, B, C, C2, E): simulador, planificador,
#: reglas, banco, datos y física FV. No incluye ``forecast/`` ni ``protocol/``.
CODIGO_LINEAS_FIJAS = (
    "backtest",
    "banco",
    "data/almacen.py",
    "data/loader.py",
    "data/paso.py",
    "lines",
    "optim",
    "sim",
    "fv.py",
    "consumo.py",
    "timeutils.py",
    "config.py",
    "errors.py",
)

#: Paquetes que pueden cambiar un resultado numérico (no herramientas de desarrollo).
PAQUETES_NUMERICOS = (
    "numpy",
    "pandas",
    "pyarrow",
    "pvlib",
    "holidays",
    "pyomo",
    "highspy",
    "lightgbm",
    "scipy",
    "pyyaml",
    "duckdb",
    "tzdata",
    "pytz",
    "python-dateutil",
)


def _norm(nombre: str) -> str:
    return re.sub(r"[-_.]+", "-", nombre).lower()


def archivos_codigo(rutas: tuple[str, ...], raiz: Path = PAQUETE) -> list[Path]:
    out: list[Path] = []
    for r in rutas:
        p = raiz / r
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out.extend(sorted(q for q in p.rglob("*.py") if "__pycache__" not in q.parts))
        else:
            raise FileNotFoundError(f"Ruta de código inexistente: {p}")
    return out


def hash_codigo(rutas: tuple[str, ...], raiz: Path = PAQUETE) -> str:
    h = hashlib.sha256()
    for p in archivos_codigo(rutas, raiz):
        rel = p.relative_to(raiz).as_posix()
        h.update(rel.encode() + b"\0")
        h.update(hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).digest())
    return h.hexdigest()


# --- entorno ---------------------------------------------------------------------------


def paquetes_instalados() -> dict[str, str]:
    out = {}
    for d in metadata.distributions():
        nombre = d.metadata.get("Name")
        if nombre and _norm(nombre) != "marea":
            out[_norm(nombre)] = d.version
    return dict(sorted(out.items()))


def leer_lock(path: Path) -> dict[str, str]:
    out = {}
    for linea in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", linea)
        if m:
            out[_norm(m.group(1))] = m.group(2)
    return out


def entorno(repo: Path = PROJECT_ROOT) -> dict:
    """Huella del entorno. ``numerico_sha256`` es la parte que entra en claves de caché."""
    paq = paquetes_instalados()
    numericos = {k: paq.get(k) for k in map(_norm, PAQUETES_NUMERICOS)}
    py = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    base_num = "|".join([py, *(f"{k}=={v}" for k, v in numericos.items())])
    out = {
        "python": py,
        "plataforma": platform.platform(),
        "paquetes_sha256": hashlib.sha256(
            "\n".join(f"{k}=={v}" for k, v in paq.items()).encode()
        ).hexdigest(),
        "numericos": numericos,
        "numerico_sha256": hashlib.sha256(base_num.encode()).hexdigest(),
    }
    lock = Path(repo) / LOCKFILE
    if lock.is_file():
        esperado = leer_lock(lock)
        dif = {
            k: {"lock": v, "instalado": paq.get(k)} for k, v in esperado.items() if paq.get(k) != v
        }
        out |= {
            "lock_sha256": provenance.file_sha256(lock),
            "lock_coincide": not dif,
            "lock_diferencias": dif,
        }
    else:
        out |= {"lock_sha256": None, "lock_coincide": False, "lock_diferencias": {}}
    return out


def ruta_publica(ruta: Path, raiz: Path | None = None) -> str:
    """Ruta sin datos personales: relativa a la raíz del repo o un identificador.

    Las entradas del registro son públicas: nunca guardan rutas absolutas (usuario, disco).
    Fuera del repo (p. ej. el almacén del árbol principal usado desde un worktree) se guarda
    ``externo:<hash corto de la ruta>``, que basta para ver si dos ejecuciones usaron el mismo.
    """
    ruta = Path(ruta).expanduser().resolve()
    raiz = Path(raiz if raiz is not None else PROJECT_ROOT).resolve()
    try:
        return ruta.relative_to(raiz).as_posix() or "."
    except ValueError:
        clave = hashlib.sha256(ruta.as_posix().lower().encode("utf-8")).hexdigest()[:12]
        return f"externo:{clave}"


def origen_datos() -> dict:
    """Dónde está el almacén, sin rutas absolutas (desde 15/12/2026; las entradas viejas no
    se reescriben)."""
    env = os.environ.get("MAREA_DATOS")
    return {
        "MAREA_DATOS": ruta_publica(Path(env)) if env else None,
        "raiz_datos": ruta_publica(DATA_ROOT),
    }


# --- datos ------------------------------------------------------------------------------


class BackendRegistrado:
    """Backend del cargador que anota el hash de todo lo que lee (manifiesto de datos)."""

    def __init__(self, backend) -> None:
        self.backend = backend
        self.lecturas: dict[tuple[str, str, str], dict] = {}

    def read(self, serie: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        df = self.backend.read(serie, start, end)
        clave = (serie, iso_utc(start), iso_utc(end))
        info = {
            "filas": len(df),
            "sha256": provenance.hash_frame(df.reset_index(drop=True)),
        }
        previa = self.lecturas.get(clave)
        if previa is not None and previa != info:
            raise RuntimeError(f"La serie {serie} cambió durante el experimento ({clave})")
        self.lecturas[clave] = info
        return df

    def manifiesto(self) -> dict:
        lecturas = [
            {"serie": s, "inicio_utc": a, "fin_utc": b, **info}
            for (s, a, b), info in sorted(self.lecturas.items())
        ]
        h = hashlib.sha256()
        for r in lecturas:
            h.update(f"{r['serie']}|{r['inicio_utc']}|{r['fin_utc']}|{r['sha256']}\n".encode())
        series = sorted({r["serie"] for r in lecturas})
        return {"sha256": h.hexdigest(), "series": series, "lecturas": lecturas}
