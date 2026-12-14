"""Apertura de la caja fuerte: una sola vez, registrada y anclada.

Flujo de ``marea vault open`` (dos pasos):

1. **Solicitud.** Exige zonas bloqueadas, cadenas válidas, presupuesto disponible,
   etiqueta git del candidato, árbol limpio y la precomprobación del evaluador (p. ej.
   ``caja_v1``: datos completos de la caja, solo metadatos). Escribe ``apertura_solicitada`` en
   ``vault_log.jsonl`` con el hash de contenido del candidato. **Consume el
   presupuesto**: un fallo o un reintento posterior ya no tiene apertura.
2. **Ejecución.** Exige que la solicitud esté commiteada (y subida a un remoto, salvo
   ``sin_ancla`` en pruebas), que la etiqueta no haya cambiado y la frase de paso de
   Marco. Repite la precomprobación ANTES de ``apertura_iniciada`` (si falla, la solicitud
   sigue pendiente). Ejecuta el evaluador dentro del contexto aislado (único sitio donde el
   cargador permite la caja) y registra solo el informe agregado.

La frase de paso no se guarda: solo su hash scrypt con sal en ``vault_key.json``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from marea.data.loader import DataLoader, MemoryBackend, _isolated_vault_access
from marea.errors import ProtocolError, VaultBudgetExhausted
from marea.protocol import caja, gitutil
from marea.protocol.registry import VAULT_BUDGET, Registry, canonical
from marea.protocol.zones import ZONES_PATH, Zones, load_zones, verify_lock
from marea.timeutils import iso_utc, now_utc

KEY_FILE = "vault_key.json"
MIN_PASSPHRASE = 12
_SCRYPT = {"n": 2**15, "r": 8, "p": 1}  # ~32 MB por intento: encarece la fuerza bruta


# --- Frase de paso -------------------------------------------------------------


def _scrypt(frase: str, salt: bytes, params: Mapping[str, int]) -> bytes:
    return hashlib.scrypt(
        frase.encode("utf-8"),
        salt=salt,
        n=params["n"],
        r=params["r"],
        p=params["p"],
        maxmem=128 * 1024 * 1024,
        dklen=32,
    )


def set_key(registry_root: Path, frase: str) -> Path:
    """Guarda el hash (scrypt + sal) de la frase de paso. No sobrescribe."""
    path = Path(registry_root) / KEY_FILE
    if path.exists():
        raise ProtocolError(f"{KEY_FILE} ya existe: la frase de paso no se cambia desde aquí")
    if len(frase) < MIN_PASSPHRASE:
        raise ProtocolError(f"La frase de paso debe tener al menos {MIN_PASSPHRASE} caracteres")
    salt = secrets.token_bytes(16)
    data = {
        "algoritmo": "scrypt",
        **_SCRYPT,
        "sal": salt.hex(),
        "hash": _scrypt(frase, salt, _SCRYPT).hex(),
        "creado_utc": iso_utc(now_utc()),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


def check_key(registry_root: Path, frase: str) -> bool:
    path = Path(registry_root) / KEY_FILE
    if not path.exists():
        raise ProtocolError(f"No hay frase de paso: ejecuta `marea vault set-key` ({KEY_FILE})")
    data = json.loads(path.read_text(encoding="utf-8"))
    actual = _scrypt(frase, bytes.fromhex(data["sal"]), data)
    return hmac.compare_digest(actual.hex(), data["hash"])


# --- Evaluadores -----------------------------------------------------------------


@dataclass(frozen=True)
class EvalContext:
    zones: Zones
    candidato: str
    commit: str
    arbol: str


Evaluator = Callable[[EvalContext], Mapping]


def evaluador_prueba(ctx: EvalContext) -> dict:
    """Evaluador de prueba: lee datos sintéticos de la caja y devuelve un agregado.

    El evaluador real es ``caja_v1`` (``marea.protocol.caja``).
    """
    vault = ctx.zones.vault
    idx = pd.date_range(vault.start_utc, vault.end_utc, freq="15min", inclusive="left")
    rng = np.random.default_rng(0)
    frame = pd.DataFrame(
        {
            "ts_utc": idx,
            "available_at": idx - pd.Timedelta(hours=10),
            "valor": rng.normal(size=len(idx)),
        }
    )
    loader = DataLoader(MemoryBackend({"sintetica": frame}), ctx.zones)
    df = loader.get("sintetica", vault.start_utc, vault.end_utc)
    return {"filas": len(df), "media": round(float(df["valor"].mean()), 6)}


EVALUADORES: dict[str, Evaluator] = {
    "prueba": evaluador_prueba,
    caja.NOMBRE: caja.evaluador_caja_v1,
}
EVALUADORES_SOLO_PRUEBAS = frozenset({"prueba"})

#: Comprobaciones previas por evaluador (sin leer valores de la caja). Corren en el paso 1
#: ANTES de registrar la solicitud y en el paso 2 ANTES de ``apertura_iniciada``: si fallan,
#: no se consume la apertura (o la solicitud queda pendiente y se puede reintentar).
Precomprobacion = Callable[["VaultContext", str], Mapping]
PRECOMPROBACIONES: dict[str, Precomprobacion] = {
    caja.NOMBRE: lambda vctx, etiqueta: caja.precomprobar_apertura(vctx, etiqueta),
}


# --- Apertura --------------------------------------------------------------------


@dataclass
class VaultContext:
    repo: Path
    registry: Registry
    zones_path: Path = ZONES_PATH

    @property
    def vault_log_relpath(self) -> str:
        try:
            path = self.registry.vault_log.path.resolve()
            return path.relative_to(self.repo.resolve()).as_posix()
        except ValueError as exc:
            raise ProtocolError("El registro debe estar dentro del repositorio git") from exc


def pending_request(registry: Registry) -> dict | None:
    """Última solicitud aún no ejecutada (sin ``apertura_iniciada`` posterior)."""
    pending = None
    for entry in registry.vault_log.entries():
        if entry["tipo"] == "apertura_solicitada":
            pending = entry
        elif entry["tipo"] == "apertura_iniciada":
            pending = None
    return pending


def request_opening(
    ctx: VaultContext,
    *,
    candidato: str,
    motivo: str,
    evaluador: str,
    sin_ancla: bool = False,
    now: pd.Timestamp | None = None,
) -> dict:
    """Paso 1: registra la solicitud de apertura (consume el presupuesto)."""
    reg = ctx.registry
    if not motivo.strip():
        raise ProtocolError("El motivo de la apertura es obligatorio")
    if evaluador not in EVALUADORES:
        disponibles = sorted(EVALUADORES)
        raise ProtocolError(f"Evaluador desconocido: {evaluador!r} (disponibles: {disponibles})")
    if evaluador in EVALUADORES_SOLO_PRUEBAS and not sin_ancla:
        raise ProtocolError(f"El evaluador {evaluador!r} es solo para pruebas")
    zonas_sha = verify_lock(ctx.zones_path)
    if zonas_sha is None:
        raise ProtocolError("Las zonas no están bloqueadas: no se puede abrir la caja")
    reg.require_valid()
    if reg.vault_openings() >= VAULT_BUDGET:
        raise VaultBudgetExhausted(
            f"Presupuesto agotado: la caja ya se ha abierto {reg.vault_openings()}/{VAULT_BUDGET}"
        )
    commit = gitutil.tag_commit(ctx.repo, candidato)
    if commit is None:
        raise ProtocolError(
            f"No existe la etiqueta git {candidato!r} (el candidato debe estar congelado)"
        )
    if not gitutil.is_clean(ctx.repo):
        raise ProtocolError("El árbol git tiene cambios sin confirmar")
    pre = PRECOMPROBACIONES.get(evaluador)
    precomprobacion = dict(pre(ctx, candidato)) if pre is not None else None
    datos = {
        "numero": reg.vault_openings() + 1,
        "presupuesto": VAULT_BUDGET,
        "candidato": candidato,
        "commit": commit,
        "arbol": gitutil.tag_tree(ctx.repo, candidato),
        "motivo": motivo.strip(),
        "evaluador": evaluador,
        "zonas_sha256": zonas_sha,
        "n_global": reg.n_global(),
        "ancla_externa": not sin_ancla,
    }
    if precomprobacion is not None:
        datos["precomprobacion"] = precomprobacion
    entry = reg.vault_log.append("apertura_solicitada", datos, now=now)
    reg.write_leaderboard()
    return entry


def execute_opening(
    ctx: VaultContext,
    *,
    frase: str,
    sin_ancla: bool = False,
    now: pd.Timestamp | None = None,
) -> dict:
    """Paso 2: verifica ancla y frase, ejecuta el evaluador aislado y registra el informe."""
    reg = ctx.registry
    reg.require_valid()
    request = pending_request(reg)
    if request is None:
        raise VaultBudgetExhausted("No hay ninguna solicitud de apertura pendiente")
    datos = request["datos"]
    if datos["ancla_externa"] and sin_ancla:
        raise ProtocolError("La solicitud exige ancla externa: no se puede ejecutar sin ancla")

    # La solicitud debe estar confirmada en git (y en el remoto si hay ancla).
    if not gitutil.is_clean(ctx.repo):
        raise ProtocolError("El árbol git tiene cambios: commitea la solicitud de apertura")
    committed = gitutil.file_at_head(ctx.repo, ctx.vault_log_relpath) or ""
    if request["hash"] not in committed:
        raise ProtocolError("La solicitud de apertura no está commiteada")
    if not sin_ancla:
        anchor = gitutil.last_commit_touching(ctx.repo, ctx.vault_log_relpath)
        if anchor is None or not gitutil.on_remote(ctx.repo, anchor):
            raise ProtocolError("Falta el ancla externa: haz push del commit de la solicitud")

    # El candidato no puede haber cambiado desde la solicitud.
    candidato = datos["candidato"]
    commit = gitutil.tag_commit(ctx.repo, candidato)
    arbol = gitutil.tag_tree(ctx.repo, candidato) if commit else None
    if commit != datos["commit"] or arbol != datos["arbol"]:
        reg.vault_log.append("candidato_alterado", {"solicitud": request["hash"]}, now=now)
        raise ProtocolError(f"La etiqueta {candidato!r} ha cambiado desde la solicitud")

    # Antes de iniciar: datos completos y candidato ejecutable (la solicitud sigue pendiente).
    pre = PRECOMPROBACIONES.get(datos["evaluador"])
    if pre is not None:
        pre(ctx, candidato)

    if not check_key(reg.root, frase):
        reg.vault_log.append("frase_incorrecta", {"solicitud": request["hash"]}, now=now)
        raise ProtocolError("Frase de paso incorrecta")

    started = reg.vault_log.append(
        "apertura_iniciada", {"solicitud": request["hash"], "ancla_externa": not sin_ancla}, now=now
    )
    evaluator = EVALUADORES[datos["evaluador"]]
    eval_ctx = EvalContext(load_zones(ctx.zones_path), candidato, datos["commit"], datos["arbol"])
    try:
        with _isolated_vault_access(started["hash"]):
            informe = dict(evaluator(eval_ctx))
        informe_txt = canonical(informe)  # debe ser serializable
    except Exception as exc:
        reg.vault_log.append(
            "apertura_fallida", {"solicitud": request["hash"], "error": repr(exc)[:500]}, now=now
        )
        reg.write_leaderboard()
        raise
    result = reg.vault_log.append(
        "apertura_resultado",
        {
            "solicitud": request["hash"],
            "informe": informe,
            "informe_sha256": hashlib.sha256(informe_txt.encode("utf-8")).hexdigest(),
        },
        now=now,
    )
    reg.write_leaderboard()
    return result
