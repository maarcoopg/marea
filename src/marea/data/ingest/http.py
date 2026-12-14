"""Sesión HTTP compartida (adaptada de pulso-pvpc): reintentos con espera y caché en disco."""

from __future__ import annotations

import threading
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "marea/0.1 (open-data research project)"
TIMEOUT_S = 120

_local = threading.local()


def _build_session() -> requests.Session:
    retry = Retry(
        total=6,
        backoff_factor=2.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def session() -> requests.Session:
    """Una sesión por hilo (``requests.Session`` no es segura entre hilos)."""
    current = getattr(_local, "session", None)
    if current is None:
        current = _local.session = _build_session()
    return current


def get(url: str, **kwargs: object) -> requests.Response:
    """GET con el timeout del proyecto. No lanza por código HTTP."""
    kwargs.setdefault("timeout", TIMEOUT_S)
    return session().get(url, **kwargs)  # type: ignore[arg-type]


def download_file(url: str, target: Path, *, chunk: int = 1 << 20) -> Path:
    """Descarga ``url`` a ``target`` (atómico, en streaming). No repite si ya existe."""
    target = Path(target)
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    with get(url, stream=True, timeout=600) as resp:
        resp.raise_for_status()
        with tmp.open("wb") as fh:
            for block in resp.iter_content(chunk):
                fh.write(block)
    tmp.replace(target)
    return target
