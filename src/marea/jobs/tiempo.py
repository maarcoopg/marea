"""Prueba de tiempo externa de los sellos del vivo: sello de tiempo RFC 3161 (PROTOCOLO §9).

Por qué: la hora de un commit de git la pone quien hace el commit (``GIT_COMMITTER_DATE``)
y un commit con fecha previa puede empujarse tarde. La puntualidad de un sello no puede
depender de nada que controlemos nosotros.

Cómo:

- Al sellar el plan de D, el proceso diario pide a una TSA pública (por defecto FreeTSA,
  ``MAREA_TSA_URL``) un sello de tiempo RFC 3161 sobre el ``hash`` de la entrada ``sello``
  de la cadena (que cubre día, versión, ``plan_sha256``, entradas y commit). La respuesta
  (``.tsr``, firmada por la TSA) se guarda en ``tiempo/<AAAA-MM-DD>/<versión>.tsr`` de la
  rama ``sellos``. Si la TSA falla, los reintentos programados la vuelven a pedir antes
  del corte.
- La puntuación (modo vivo) verifica con ``openssl ts -verify`` la firma, que la huella
  sellada es la de la entrada y la cadena de certificados hasta la raíz de la TSA
  versionada en ``vivo/tsa/cacert.pem``. Solo cuenta como a tiempo si la hora de la TSA
  (``genTime``) es anterior al corte de sellado. Sin prueba, prueba inválida o sin raíz de
  confianza -> regla C (respaldo). El día nunca se excluye.
- Cualquiera puede comprobarlo sin nosotros: ``openssl ts -verify -digest <hash> -in
  <tsr> -CAfile cacert.pem`` con el certificado raíz publicado por la TSA.

Se usa la herramienta ``openssl`` (en los runners de Ubuntu y en Git para Windows), sin
dependencias nuevas de Python. ``MAREA_OPENSSL`` permite indicar el ejecutable.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from marea.config import PROJECT_ROOT

TSA_URL = "https://freetsa.org/tsr"
CA_TSA = PROJECT_ROOT / "vivo" / "tsa" / "cacert.pem"
TIMEOUT_S = 30
Transporte = Callable[[bytes], bytes]
_CANDIDATOS_WINDOWS = (
    "C:/Program Files/Git/mingw64/bin/openssl.exe",
    "C:/Program Files/Git/usr/bin/openssl.exe",
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class SinOpenSSL(RuntimeError):
    """No se encuentra la herramienta ``openssl``."""


def openssl() -> str:
    exe = os.environ.get("MAREA_OPENSSL") or shutil.which("openssl")
    if exe:
        return exe
    for c in _CANDIDATOS_WINDOWS:
        if Path(c).is_file():
            return c
    raise SinOpenSSL("No se encuentra openssl (instálalo o define MAREA_OPENSSL)")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([openssl(), *args], capture_output=True, text=True, timeout=120)


def _huella(digest: str) -> str:
    if not _HEX64.match(digest):
        raise ValueError("La huella a sellar debe ser un SHA-256 en hexadecimal")
    return digest


def consulta(digest: str) -> bytes:
    """Petición RFC 3161 (TimeStampReq) sobre ``digest`` con nonce y certificado de la TSA."""
    with tempfile.TemporaryDirectory(prefix="marea-tsq-") as tmp:
        q = Path(tmp) / "q.tsq"
        proc = _run("ts", "-query", "-digest", _huella(digest), "-sha256", "-cert", "-out", str(q))
        if proc.returncode != 0:
            raise RuntimeError(f"openssl ts -query falló: {proc.stderr.strip()[-300:]}")
        return q.read_bytes()


def transporte_http(url: str | None = None) -> Transporte:
    """POST de la petición a la TSA (``application/timestamp-query``)."""
    url = url or os.environ.get("MAREA_TSA_URL") or TSA_URL

    def enviar(peticion: bytes) -> bytes:
        req = urllib.request.Request(
            url,
            data=peticion,
            headers={"Content-Type": "application/timestamp-query"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.read()

    return enviar


def solicitar(digest: str, transporte: Transporte) -> bytes:
    """Pide el sello de tiempo y comprueba que la respuesta corresponde a la petición."""
    peticion = consulta(digest)
    respuesta = transporte(peticion)
    with tempfile.TemporaryDirectory(prefix="marea-tsr-") as tmp:
        q, r = Path(tmp) / "q.tsq", Path(tmp) / "r.tsr"
        q.write_bytes(peticion)
        r.write_bytes(respuesta)
        texto = _run("ts", "-reply", "-in", str(r), "-text")
        pet = _run("ts", "-query", "-in", str(q), "-text")
        if texto.returncode != 0 or "Granted" not in texto.stdout:
            raise RuntimeError("La TSA no concedió el sello de tiempo")
        # Huella y nonce de la respuesta = los de la petición. La firma se verifica al
        # puntuar, contra la raíz de la TSA versionada.
        if _hora(texto.stdout) is None or _imprint(texto.stdout) != digest:
            raise RuntimeError("Respuesta de la TSA sin hora o con otra huella")
        if _nonce(texto.stdout) != _nonce(pet.stdout):
            raise RuntimeError("Respuesta de la TSA con otro nonce")
    return respuesta


@dataclass(frozen=True)
class Prueba:
    valida: bool
    hora_utc: pd.Timestamp | None
    motivo: str


def verificar(digest: str, token: bytes | None, ca: Path | None = None) -> Prueba:
    """Verifica el sello de tiempo de ``digest`` contra la raíz de la TSA."""
    ca = Path(ca) if ca is not None else Path(os.environ.get("MAREA_TSA_CA") or CA_TSA)
    if not token:
        return Prueba(False, None, "sin_prueba_tiempo")
    if not ca.is_file():
        return Prueba(False, None, "sin_raiz_tsa")
    try:
        digest = _huella(digest)
        with tempfile.TemporaryDirectory(prefix="marea-ver-") as tmp:
            r = Path(tmp) / "r.tsr"
            r.write_bytes(token)
            ver = _run("ts", "-verify", "-digest", digest, "-in", str(r), "-CAfile", str(ca))
            if ver.returncode != 0 or "OK" not in ver.stdout:
                return Prueba(False, None, "prueba_tiempo_invalida")
            texto = _run("ts", "-reply", "-in", str(r), "-text")
    except (SinOpenSSL, ValueError, OSError, subprocess.SubprocessError):
        return Prueba(False, None, "prueba_tiempo_invalida")
    hora = _hora(texto.stdout) if texto.returncode == 0 else None
    if hora is None:
        return Prueba(False, None, "prueba_tiempo_invalida")
    return Prueba(True, hora, "ok")


_RE_HORA = re.compile(
    r"Time stamp:\s*([A-Z][a-z]{2})\s+(\d+)\s+(\d\d:\d\d:\d\d)(?:\.\d+)?\s+(\d{4})"
)


def _hora(texto: str) -> pd.Timestamp | None:
    m = _RE_HORA.search(texto)
    if m is None:
        return None
    mes, dia, hms, anio = m.groups()
    return pd.Timestamp(f"{dia} {mes} {anio} {hms}", tz="UTC")


def _imprint(texto: str) -> str | None:
    """Huella sellada (hex) del texto de ``openssl ts -reply -text`` (bloque Message data)."""
    if "Message data:" not in texto:
        return None
    bloque = texto.split("Message data:", 1)[1].splitlines()[1:]
    partes = []
    for linea in bloque:
        m = re.match(r"^\s+[0-9a-f]{4} - ((?:[0-9a-f]{2}[ -]?){1,16})", linea)
        if m is None:
            break
        partes.append(re.sub(r"[ -]", "", m.group(1)))
    return "".join(partes) or None


def _nonce(texto: str) -> str | None:
    m = re.search(r"Nonce:\s*(\S+)", texto)
    return m.group(1) if m else None
