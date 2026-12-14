"""Consultas mínimas a git para el protocolo (commit, árbol limpio, etiquetas)."""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc


def is_repo(repo: Path) -> bool:
    return _git(repo, "rev-parse", "--is-inside-work-tree", check=False).returncode == 0


def head_commit(repo: Path) -> str | None:
    proc = _git(repo, "rev-parse", "HEAD", check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def dirty_paths(repo: Path) -> list[str]:
    """Rutas modificadas o sin seguimiento (respetando .gitignore)."""
    out = _git(repo, "status", "--porcelain", "--untracked-files=all").stdout
    return [line[3:].strip().strip('"') for line in out.splitlines() if line.strip()]


def is_clean(repo: Path, ignore_prefixes: tuple[str, ...] = ()) -> bool:
    return not [p for p in dirty_paths(repo) if not p.startswith(ignore_prefixes)]


def tag_commit(repo: Path, tag: str) -> str | None:
    ref = f"refs/tags/{tag}^{{commit}}"
    proc = _git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def tag_tree(repo: Path, tag: str) -> str:
    """Hash del árbol (contenido) al que apunta la etiqueta."""
    return _git(repo, "rev-parse", f"refs/tags/{tag}^{{tree}}").stdout.strip()


def file_at_head(repo: Path, relpath: str) -> str | None:
    proc = _git(repo, "show", f"HEAD:{relpath}", check=False)
    return proc.stdout if proc.returncode == 0 else None


def file_bytes_at(repo: Path, commit: str, relpath: str) -> bytes | None:
    """Contenido exacto (bytes del blob) de ``relpath`` en ``commit``; None si no existe."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{relpath}"],
        capture_output=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


def on_remote(repo: Path, commit: str) -> bool:
    """¿Algún rastreo remoto contiene ``commit``? (ancla externa tras el push)."""
    proc = _git(repo, "branch", "-r", "--contains", commit, check=False)
    return proc.returncode == 0 and bool(proc.stdout.strip())


def last_commit_touching(repo: Path, relpath: str) -> str | None:
    proc = _git(repo, "log", "-n", "1", "--format=%H", "--", relpath, check=False)
    return proc.stdout.strip() or None


def changed_between(repo: Path, a: str, b: str = "HEAD") -> list[str]:
    """Rutas que cambian entre los commits ``a`` y ``b``."""
    out = _git(repo, "diff", "--name-only", a, b).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]
