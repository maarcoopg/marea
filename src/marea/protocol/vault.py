"""Apertura de la caja fuerte: una sola vez, registrada y anclada.

Flujo de ``marea vault open`` (dos pasos):

1. **Solicitud.** Exige zonas bloqueadas, cadenas válidas, presupuesto disponible,
   etiqueta git del candidato, árbol limpio y la precomprobación del evaluador (p. ej.
   ``caja_v1``: datos completos de la caja, solo metadatos). Escribe ``apertura_solicitada`` en
   ``vault_log.jsonl`` con el hash de contenido del candidato y del evaluador. La solicitud
   RESERVA la única apertura para ese candidato: no se admite otra solicitud.
2. **Ejecución.** Exige que la solicitud esté commiteada (y subida a un remoto, salvo
   ``sin_ancla`` en pruebas), que la etiqueta no haya cambiado y la frase de paso de
   Marco. Repite la precomprobación ANTES de ``apertura_iniciada`` (si falla, la solicitud
   sigue pendiente). Ejecuta el evaluador dentro del contexto aislado (único sitio donde el
   cargador permite la caja) y registra solo el informe agregado.

Solo ``apertura_resultado`` consume la apertura. Si la evaluación falla por un error técnico
SIN producir informe, se registra ``apertura_fallida`` solo con el tipo de excepción y su
ubicación (nunca el mensaje: podría llevar valores), no se muestra nada más y la MISMA
solicitud (mismo candidato, commit, árbol, evaluador y hash del evaluador) puede
reintentarse. Cada intento queda en ``vault_log.jsonl``. La solicitud fija además las
``huellas`` del evaluador (árbol del candidato, manifiesto de entradas, semilla secreta con
sal, perfil y ``requirements.lock``): un reintento con huellas distintas no se ejecuta.

Nada se escribe en disco antes de consumir la apertura: el evaluador devuelve el informe (y
sus archivos) en memoria, ``apertura_resultado`` se añade al log con el informe completo (la
fuente de verdad) y solo DESPUÉS se publican los archivos. Si esa escritura falla, ``marea
vault recuperar`` los regenera (restauración o re-ejecución determinista con el mismo
sha256) sin contar como apertura.

La frase de paso no se guarda: solo su hash scrypt con sal en ``vault_key.json``.
"""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import secrets
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from marea.data.loader import DataLoader, MemoryBackend, _isolated_vault_access
from marea.errors import ProtocolError, VaultBudgetExhausted
from marea.protocol import caja, gitutil
from marea.protocol.registry import VAULT_BUDGET, Registry, bloqueo, canonical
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


#: Huellas que fija la solicitud y que reintentos y recuperación deben repetir. Reciben la
#: sal de la semilla de la solicitud (``None`` al solicitar: se genera una nueva).
Huellas = Callable[["VaultContext", str, "str | None"], Mapping]
HUELLAS: dict[str, Huellas] = {
    caja.NOMBRE: lambda vctx, etiqueta, sal: caja.huellas_apertura(vctx, etiqueta, sal),
}


def huellas_distintas(ctx: VaultContext, datos: Mapping) -> list[str]:
    """Claves de ``huellas`` que ya no coinciden con las de la solicitud (solo nombres)."""
    fn = HUELLAS.get(datos["evaluador"])
    if fn is None:
        return []
    fijadas = datos.get("huellas")
    if fijadas is None:
        raise ProtocolError("La solicitud no fijó las huellas del evaluador")
    actuales = dict(fn(ctx, datos["candidato"], fijadas["semilla"]["sal"]))
    return sorted(k for k in fijadas if canonical(fijadas[k]) != canonical(actuales.get(k)))


def comprobar_huellas(ctx: VaultContext, datos: Mapping) -> None:
    """Las huellas actuales deben ser las de la solicitud (sin mostrar cuál difiere de valor)."""
    distintas = huellas_distintas(ctx, datos)
    if distintas:
        raise ProtocolError("Las entradas han cambiado desde la solicitud: " + ", ".join(distintas))


def huella_evaluador(nombre: str) -> str:
    """SHA-256 del código del evaluador (su módulo y los archivos que declare)."""
    fn = EVALUADORES[nombre]
    mod = inspect.getmodule(fn)
    archivos = getattr(mod, "ARCHIVOS_EVALUADOR", None) or (inspect.getsourcefile(fn),)
    h = hashlib.sha256()
    for path in archivos:
        h.update(Path(path).name.encode("utf-8") + b"\0")
        h.update(Path(path).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _ubicacion(exc: BaseException) -> str:
    """``archivo:función:línea`` del marco más interno (sin mensaje ni valores)."""
    tb = traceback.extract_tb(exc.__traceback__)
    if not tb:
        return "desconocida"
    f = tb[-1]
    return f"{Path(f.filename).name}:{f.name}:{f.lineno}"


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
    """Última solicitud sin ``apertura_resultado`` ni ``solicitud_cancelada`` (los intentos
    fallidos no la cierran)."""
    pending = None
    for entry in registry.vault_log.entries():
        if entry["tipo"] == "apertura_solicitada":
            pending = entry
        elif entry["tipo"] in ("apertura_resultado", "solicitud_cancelada"):
            pending = None
    return pending


def operacion_caja(registry: Registry):
    """Cerrojo de la caja durante TODA una operación (solicitar, ejecutar, cancelar,
    recuperar, cerrar un intento interrumpido): mientras una evaluación corre, ninguna otra
    operación puede empezar. El estado se revalida siempre dentro del cerrojo."""
    return bloqueo(registry.root / "caja_operacion")


def intento_huerfano(registry: Registry, solicitud: str) -> dict | None:
    """Último ``apertura_iniciada`` de la solicitud sin ``apertura_fallida`` ni resultado.

    Con el cerrojo de operación tomado, ninguna evaluación está en marcha: un intento así
    quedó interrumpido (proceso matado, corte de luz...)."""
    iniciado, cerrados = None, set()
    for e in registry.vault_log.entries():
        d = e["datos"]
        if e["tipo"] == "apertura_iniciada" and d.get("solicitud") == solicitud:
            iniciado = e
        elif e["tipo"] == "apertura_fallida" and d.get("solicitud") == solicitud:
            cerrados.add(d.get("intento"))
        elif e["tipo"] == "apertura_resultado" and d.get("solicitud") == solicitud:
            return None
    if iniciado is None or iniciado["datos"]["intento"] in cerrados:
        return None
    return iniciado


def _cerrar_interrumpido(ctx: VaultContext, *, now: pd.Timestamp | None = None) -> dict | None:
    reg = ctx.registry
    request = pending_request(reg)
    if request is None:
        return None
    huerfano = intento_huerfano(reg, request["hash"])
    if huerfano is None:
        return None
    return reg.vault_log.append(
        "apertura_fallida",
        {
            "solicitud": request["hash"],
            "intento": huerfano["datos"]["intento"],
            "error_tipo": "interrumpido",
            "ubicacion": "desconocida",
        },
        now=now,
    )


def intentos(registry: Registry, solicitud: str) -> int:
    return sum(
        e["tipo"] == "apertura_iniciada" and e["datos"].get("solicitud") == solicitud
        for e in registry.vault_log.entries()
    )


def _cancel_request(ctx: VaultContext, *, motivo: str, now: pd.Timestamp | None = None) -> dict:
    """Cancela la solicitud pendiente (sin ``apertura_resultado``) y libera la reserva.

    No consume la apertura: ningún intento fallido expone cifras de la caja (solo tipo y
    ubicación del error). Registra ``solicitud_cancelada`` con el motivo y los intentos.
    """
    reg = ctx.registry
    if not motivo.strip():
        raise ProtocolError("El motivo de la cancelación es obligatorio")
    with reg.vault_log.bloqueo():
        reg.require_valid()
        request = pending_request(reg)
        if request is None:
            raise ProtocolError("No hay ninguna solicitud pendiente que cancelar")
        if intento_huerfano(reg, request["hash"]) is not None:
            raise ProtocolError(
                "El último intento está iniciado y sin terminar: registra antes su fallo con "
                "`marea vault interrumpido` (o `marea vault open`)"
            )
        entries = reg.vault_log.entries()
        iniciadas = {
            e["hash"]: e["datos"]["intento"]
            for e in entries
            if e["tipo"] == "apertura_iniciada" and e["datos"].get("solicitud") == request["hash"]
        }
        fallos = {
            e["datos"]["intento"]: e
            for e in entries
            if e["tipo"] == "apertura_fallida" and e["datos"].get("solicitud") == request["hash"]
        }
        lista = []
        for h, n in iniciadas.items():
            f = fallos.get(n)
            lista.append(
                {
                    "intento": n,
                    "iniciada": h,
                    "fallida": f["hash"] if f else None,
                    "error_tipo": f["datos"]["error_tipo"] if f else None,
                }
            )
        entry = reg.vault_log.append(
            "solicitud_cancelada",
            {
                "solicitud": request["hash"],
                "candidato": request["datos"]["candidato"],
                "motivo": motivo.strip(),
                "intentos": lista,
            },
            now=now,
        )
    reg.write_leaderboard()
    return entry


def _request_opening(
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
    if pending_request(reg) is not None:
        raise VaultBudgetExhausted(
            "La apertura está reservada por una solicitud pendiente: solo puede ejecutarse o "
            "reintentarse"
        )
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
    fn_huellas = HUELLAS.get(evaluador)
    huellas = dict(fn_huellas(ctx, candidato, None)) if fn_huellas is not None else None
    datos = {
        "numero": reg.vault_openings() + 1,
        "presupuesto": VAULT_BUDGET,
        "candidato": candidato,
        "commit": commit,
        "arbol": gitutil.tag_tree(ctx.repo, candidato),
        "motivo": motivo.strip(),
        "evaluador": evaluador,
        "evaluador_sha256": huella_evaluador(evaluador),
        "zonas_sha256": zonas_sha,
        "n_global": reg.n_global(),
        "ancla_externa": not sin_ancla,
    }
    if precomprobacion is not None:
        datos["precomprobacion"] = precomprobacion
    if huellas is not None:
        datos["huellas"] = huellas
    entry = reg.vault_log.append("apertura_solicitada", datos, now=now)
    reg.write_leaderboard()
    return entry


def _execute_opening(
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

    # Un intento anterior matado a mitad queda cerrado como ``interrumpido`` (no hay otra
    # evaluación en marcha: tenemos el cerrojo de la caja).
    _cerrar_interrumpido(ctx, now=now)

    # El candidato no puede haber cambiado desde la solicitud.
    candidato = datos["candidato"]
    commit = gitutil.tag_commit(ctx.repo, candidato)
    arbol = gitutil.tag_tree(ctx.repo, candidato) if commit else None
    if commit != datos["commit"] or arbol != datos["arbol"]:
        reg.vault_log.append("candidato_alterado", {"solicitud": request["hash"]}, now=now)
        raise ProtocolError(f"La etiqueta {candidato!r} ha cambiado desde la solicitud")

    if huella_evaluador(datos["evaluador"]) != datos["evaluador_sha256"]:
        raise ProtocolError("El código del evaluador ha cambiado desde la solicitud")
    comprobar_huellas(ctx, datos)

    # Antes de iniciar: datos completos y candidato ejecutable (la solicitud sigue pendiente).
    pre = PRECOMPROBACIONES.get(datos["evaluador"])
    if pre is not None:
        pre(ctx, candidato)

    if not check_key(reg.root, frase):
        reg.vault_log.append("frase_incorrecta", {"solicitud": request["hash"]}, now=now)
        raise ProtocolError("Frase de paso incorrecta")

    intento = intentos(reg, request["hash"]) + 1
    started = reg.vault_log.append(
        "apertura_iniciada",
        {"solicitud": request["hash"], "ancla_externa": not sin_ancla, "intento": intento},
        now=now,
    )
    evaluator = EVALUADORES[datos["evaluador"]]
    eval_ctx = EvalContext(load_zones(ctx.zones_path), candidato, datos["commit"], datos["arbol"])
    publicar = None
    try:
        with _isolated_vault_access(started["hash"]):
            salida = evaluator(eval_ctx)
        if isinstance(salida, caja.Evaluacion):
            informe, publicar = dict(salida.informe), salida.publicar
        else:
            informe = dict(salida)
        informe_txt = canonical(informe, finito=True)  # sin NaN ni ±inf
    except Exception as exc:
        # Ni mensaje ni repr: podrían llevar valores de la caja. Solo tipo y ubicación.
        tipo, donde = type(exc).__name__, _ubicacion(exc)
        reg.vault_log.append(
            "apertura_fallida",
            {
                "solicitud": request["hash"],
                "intento": intento,
                "error_tipo": tipo,
                "ubicacion": donde,
            },
            now=now,
        )
        reg.write_leaderboard()
        raise ProtocolError(
            f"La evaluación falló ({tipo} en {donde}); no hay informe. La solicitud sigue "
            "pendiente y puede reintentarse."
        ) from None
    # Las entradas no pueden haber cambiado DURANTE la evaluación (p. ej. una ingesta).
    distintas = huellas_distintas(ctx, datos)
    if distintas:
        reg.vault_log.append(
            "apertura_fallida",
            {
                "solicitud": request["hash"],
                "intento": intento,
                "error_tipo": "entradas_cambiadas",
                "ubicacion": "huellas:" + ",".join(distintas),
            },
            now=now,
        )
        reg.write_leaderboard()
        raise ProtocolError(
            "Las entradas cambiaron durante la evaluación (" + ", ".join(distintas) + "); no "
            "se registra ningún resultado. La solicitud sigue pendiente."
        )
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
    # La apertura ya está consumida y el informe está en el log: ahora, y solo ahora, disco.
    if publicar is not None:
        _publicar(reg, result, publicar, now=now)
    return result


def _publicar(reg: Registry, result: dict, publicar: Callable, *, now) -> None:
    try:
        publicar(result["datos"]["informe"])
    except Exception as exc:
        tipo, donde = type(exc).__name__, _ubicacion(exc)
        reg.vault_log.append(
            "publicacion_fallida",
            {"resultado": result["hash"], "error_tipo": tipo, "ubicacion": donde},
            now=now,
        )
        raise ProtocolError(
            f"Apertura CONSUMIDA y registrada, pero no se pudieron escribir los archivos ({tipo} "
            f"en {donde}). El informe está en vault_log; usa `marea vault recuperar`."
        ) from None


def ultimo_resultado(registry: Registry) -> tuple[dict, dict] | None:
    """(solicitud, resultado) de la última apertura consumida."""
    entries = registry.vault_log.entries()
    por_hash = {e["hash"]: e for e in entries}
    for e in reversed(entries):
        if e["tipo"] == "apertura_resultado":
            return por_hash[e["datos"]["solicitud"]], e
    return None


def _recover_opening(
    ctx: VaultContext,
    *,
    frase: str | None = None,
    informes: Path | None = None,
    now: pd.Timestamp | None = None,
) -> dict:
    """Regenera los archivos de la última apertura SIN contar como apertura.

    1. Restauración: si ``dias.parquet`` ya está con el sha256 registrado, solo reescribe
       ``informe.json`` desde el log (no lee la caja; no hace falta la frase).
    2. Re-ejecución: con la frase de paso y las MISMAS huellas y código del evaluador, repite
       la evaluación; solo publica si ``dias.parquet`` da el sha256 registrado. El informe
       publicado es siempre el del log.
    Cada recuperación queda en ``vault_log`` como ``apertura_recuperada``.
    """
    reg = ctx.registry
    reg.require_valid()
    par = ultimo_resultado(reg)
    if par is None:
        raise ProtocolError("No hay ninguna apertura consumida que recuperar")
    request, result = par
    datos = request["datos"]
    if datos["evaluador"] != caja.NOMBRE:
        raise ProtocolError(f"El evaluador {datos['evaluador']!r} no publica archivos")
    informe = result["datos"]["informe"]
    informes = Path(informes) if informes is not None else caja.REPORTS_DIR
    base = {"resultado": result["hash"], "dias_sha256": informe["dias_sha256"]}
    if caja.dias_publicados(informes, informe):
        caja.publicar(informes, informe)
        entry = reg.vault_log.append(
            "apertura_recuperada", {**base, "modo": "restauracion"}, now=now
        )
        return entry
    if frase is None:
        raise ProtocolError("Hay que re-ejecutar la evaluación: hace falta la frase de paso")
    if huella_evaluador(datos["evaluador"]) != datos["evaluador_sha256"]:
        raise ProtocolError("El código del evaluador ha cambiado desde la solicitud")
    comprobar_huellas(ctx, datos)
    if not check_key(reg.root, frase):
        reg.vault_log.append("frase_incorrecta", {"resultado": result["hash"]}, now=now)
        raise ProtocolError("Frase de paso incorrecta")
    eval_ctx = EvalContext(
        load_zones(ctx.zones_path), datos["candidato"], datos["commit"], datos["arbol"]
    )
    try:
        with _isolated_vault_access(result["hash"]):
            salida = EVALUADORES[datos["evaluador"]](eval_ctx)
        coincide = salida.informe["dias_sha256"] == informe["dias_sha256"]
        if coincide:
            salida.publicar(informe)
    except Exception as exc:
        tipo, donde = type(exc).__name__, _ubicacion(exc)
        reg.vault_log.append(
            "recuperacion_fallida", {**base, "error_tipo": tipo, "ubicacion": donde}, now=now
        )
        raise ProtocolError(f"La recuperación falló ({tipo} en {donde})") from None
    entry = reg.vault_log.append(
        "apertura_recuperada", {**base, "modo": "reejecucion", "coincide": coincide}, now=now
    )
    if not coincide:
        raise ProtocolError("La re-ejecución NO reproduce el sha256 registrado: no se publica nada")
    return entry


# --- Operaciones públicas: todas con el cerrojo de la caja ------------------------------------


def request_opening(ctx: VaultContext, **kw) -> dict:
    """Paso 1 (ver ``_request_opening``), con el cerrojo de la caja."""
    with operacion_caja(ctx.registry):
        return _request_opening(ctx, **kw)


def execute_opening(ctx: VaultContext, **kw) -> dict:
    """Paso 2 (ver ``_execute_opening``), con el cerrojo de la caja toda la evaluación."""
    with operacion_caja(ctx.registry):
        return _execute_opening(ctx, **kw)


def cancel_request(ctx: VaultContext, **kw) -> dict:
    """Cancela la solicitud pendiente (ver ``_cancel_request``), con el cerrojo de la caja."""
    with operacion_caja(ctx.registry):
        return _cancel_request(ctx, **kw)


def recover_opening(ctx: VaultContext, **kw) -> dict:
    """Regenera los archivos (ver ``_recover_opening``), con el cerrojo de la caja."""
    with operacion_caja(ctx.registry):
        return _recover_opening(ctx, **kw)


def close_interrupted(ctx: VaultContext, *, now: pd.Timestamp | None = None) -> dict | None:
    """Registra como ``interrumpido`` el intento sin terminar de la solicitud pendiente."""
    with operacion_caja(ctx.registry):
        ctx.registry.require_valid()
        return _cerrar_interrumpido(ctx, now=now)
