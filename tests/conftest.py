"""Utilidades comunes de las pruebas: repos git temporales y series sintéticas."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from marea.protocol.zones import ZONES_PATH, load_zones


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


def commit_all(repo: Path, message: str = "cambio") -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def zones():
    return load_zones()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Repositorio git temporal con una copia propia de zones.yaml."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "pruebas@example.invalid")
    git(root, "config", "user.name", "Pruebas")
    git(root, "config", "core.autocrlf", "false")
    (root / "config").mkdir()
    shutil.copy(ZONES_PATH, root / "config" / "zones.yaml")
    (root / "codigo.py").write_text("X = 1\n", encoding="utf-8")
    commit_all(root, "inicio")
    return root


def make_series(start: str, end: str, freq: str = "15min", lag: str = "1h") -> pd.DataFrame:
    """Serie sintética en UTC con ``available_at = ts_utc + lag``."""
    idx = pd.date_range(start, end, freq=freq, inclusive="left", tz="UTC")
    return pd.DataFrame(
        {"ts_utc": idx, "available_at": idx + pd.Timedelta(lag), "valor": range(len(idx))}
    )
