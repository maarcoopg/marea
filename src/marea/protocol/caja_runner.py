"""Ejecución de un candidato congelado sobre un tramo (caja o Desarrollo). Evaluador ``caja_v1``.

Este archivo se ejecuta de dos formas, con EL MISMO código:

- **Subproceso** (la apertura real y el ensayo sobre Desarrollo): ``marea.protocol.caja``
  crea un ``git worktree`` del commit del candidato y lanza ``python -c <este archivo>`` con
  ``PYTHONPATH=<worktree>/src``. Todo lo que se importa de ``marea`` es entonces el código
  CONGELADO del candidato (previsores, planificador, simulador, banco, líneas). Por eso aquí
  solo se usan API que ya existen en las etiquetas congeladas.
- **En proceso** (pruebas con datos sintéticos): ``ejecutar_tramo`` con un ``backend``.

Mismo camino que un experimento de Desarrollo (``experimentos._ejecutar``): tau = 14:00 de
D-1 (Madrid), vistas ``as_of``, walk-forward con la cadencia de la configuración y solo
datos anteriores a tau, banco del candidato, simulación continua del estado y liquidación
final al terminar el tramo. Líneas A, B, C, C2, E (reglas y oráculo) y D (el candidato).

Diferencias declaradas con Desarrollo (PROTOCOLO §6, «Evaluador caja_v1»):

- El cliente (consumo base y flota) usa la semilla del ROL del tramo: ``dev`` en
  Desarrollo, ``caja`` (secreta) en la caja. El consumo se genera en memoria para todo el
  histórico [pre-entrenamiento, fin del tramo) y se sirve con el nombre de la serie de
  consumo, así que el candidato ve un único cliente coherente.
- Los modelos se ajustan en memoria (no se escriben artefactos de la caja).
- Si la guarda de procedencia del candidato es la de las etiquetas (comprobado por hash),
  se instala un adaptador de hash fijo que solo permite entrenar EN MEMORIA dentro de la
  apertura; se declara en ``parches`` con ambos hashes. Una guarda desconocida es un error.
  El adaptador se instala también en el ensayo sobre Desarrollo (allí no cambia nada).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import inspect
import io
import json
import os
import sys
import time
import traceback
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

LINEAS_FIJAS = ("A", "B", "C", "C2", "E")
LINEAS = (*LINEAS_FIJAS, "D")
#: Último día que puntúa el examen (PROTOCOLO §6, «Enmienda 1», declarada antes de abrir). La
#: zona bloqueada no cambia: los días posteriores siguen cerrados y el evaluador no los usa.
FIN_EXAMEN = date(2026, 12, 9)
SERIE_CONSUMO = "consumo_base_dev"  # nombre con el que el candidato lee el consumo base


# --- backend: memoria del tramo + consumo del rol ---------------------------------------


class BackendTramo:
    """Lee cada serie una vez para [desde, hasta) y recorta en memoria.

    ``extra``: series servidas desde memoria (el consumo del rol). Vive solo en este proceso:
    el cargador sigue comprobando zonas y ``as_of`` en cada lectura.
    """

    def __init__(self, base, desde: pd.Timestamp, hasta: pd.Timestamp, extra: dict) -> None:
        self.base, self.desde, self.hasta = base, desde, hasta
        self.extra = dict(extra)
        self._memo: dict[str, pd.DataFrame] = {}

    def read(self, serie: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        if serie in self.extra:
            df = self.extra[serie]
        elif start >= self.desde and end <= self.hasta:
            if serie not in self._memo:
                self._memo[serie] = self.base.read(serie, self.desde, self.hasta)
            df = self._memo[serie]
        else:
            return self.base.read(serie, start, end)
        ts = pd.to_datetime(df["ts_utc"], utc=True)
        return df[(ts >= start) & (ts < end)].copy()


def consumo_rol(desde: pd.Timestamp, hasta: pd.Timestamp, rol: str, perfil=None) -> pd.DataFrame:
    """Consumo base del cliente del rol en [desde, hasta), por años (determinista por día)."""
    from marea import consumo

    perfil = perfil if perfil is not None else consumo.cargar_perfil()
    partes, t = [], desde
    while t < hasta:
        local = t.tz_convert("Europe/Madrid")
        sig = pd.Timestamp(local.year + 1, 1, 1, tz="Europe/Madrid").tz_convert("UTC")
        fin = min(sig, hasta)
        partes.append(consumo.generar_consumo(t, fin, semilla=rol, perfil=perfil))
        t = fin
    return pd.concat(partes, ignore_index=True)


# --- guarda de entrenamiento en memoria dentro de la apertura --------------------------------

#: Guarda de procedencia tal como está en las etiquetas congeladas (``vivo-E7``): bloquea
#: entrenar con la caja salvo con ``vivo_entrenamiento``, también dentro de una apertura.
GUARDA_ETIQUETAS_FUENTE = '''def range_problems(
    inicio: object, fin: object, zones: Zones, *, entrenamiento_vivo: bool = False
) -> list[str]:
    """Problemas del rango de un artefacto. ``entrenamiento_vivo``: un modelo ajustado EN
    MEMORIA por el proceso en vivo puede usar la caja si el permiso ``vivo_entrenamiento``
    está activo (nunca un manifiesto escrito: ``write_manifest`` sigue siendo estricto)."""
    from marea.data.loader import live_training_granted

    try:
        start, end = to_utc(inicio), to_utc(fin)
    except Exception as exc:
        return [f"rango no válido: {exc}"]
    if end <= start:
        return [f"rango vacío o invertido: [{start}, {end})"]
    if zones.overlaps_vault(start, end) and not (entrenamiento_vivo and live_training_granted()):
        return [f"el rango [{start}, {end}) toca la caja fuerte"]
    return []
'''
GUARDA_ETIQUETAS_SHA256 = "22f78f81fa5f52e76f8efa75c0a63eb5ec73c5f19eeab2c460e7b83fa7165369"
#: Guarda del código vigente: ya permite entrenar en memoria dentro de la apertura.
GUARDA_VIGENTE_SHA256 = "a564ffb7322978cf6e6679503d8c9ee988781538ecdf4973624ecc3cca5c6ac5"
#: Adaptador: solo cambia el PERMISO de rango (dentro de la apertura, modelos en memoria y
#: nunca más allá del fin de la caja); en cualquier otro caso delega en la guarda original.
ADAPTADOR_FUENTE = """def range_problems(inicio, fin, zones, *, entrenamiento_vivo=False):
    if entrenamiento_vivo and _vault_access_granted():
        start, end = _to_utc(inicio), _to_utc(fin)
        if start < end and zones.overlaps_vault(start, end):
            if end > zones.vault.end_utc:
                return [f"el rango [{start}, {end}) pasa del fin de la caja"]
            return []
    return _original(inicio, fin, zones, entrenamiento_vivo=entrenamiento_vivo)
"""
ADAPTADOR_SHA256 = "61605428de1a2abafe14610b1ca4ae20ba101d228124ed15eff30c4294a02f6b"


def sha_fuente(texto: str) -> str:
    return hashlib.sha256(texto.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def permitir_entrenamiento_en_apertura() -> list[dict]:
    """Instala el adaptador si la guarda del candidato es la de las etiquetas (por hash).

    Guarda vigente: nada que hacer. Guarda desconocida: error (no se adivina).
    """
    from marea.data import loader as ld
    from marea.protocol import provenance
    from marea.timeutils import to_utc

    original = provenance.range_problems
    if getattr(original, "_adaptador_caja", False):
        return [original._parche]
    sha = sha_fuente(inspect.getsource(original))
    if sha == GUARDA_VIGENTE_SHA256:
        return []
    if sha != GUARDA_ETIQUETAS_SHA256 or sha_fuente(ADAPTADOR_FUENTE) != ADAPTADOR_SHA256:
        raise RuntimeError(f"Guarda de procedencia desconocida en el candidato ({sha[:12]})")
    ns = {
        "_vault_access_granted": ld.vault_access_granted,
        "_to_utc": to_utc,
        "_original": original,
    }
    exec(ADAPTADOR_FUENTE, ns)  # fuente fija con hash comprobado
    adaptador = ns["range_problems"]
    parche = {
        "objetivo": "marea.protocol.provenance.range_problems",
        "original_sha256": sha,
        "adaptador_sha256": ADAPTADOR_SHA256,
    }
    adaptador._adaptador_caja, adaptador._parche = True, parche
    provenance.range_problems = adaptador
    return [parche]


# --- tramo ----------------------------------------------------------------------------------


def examen(zones):
    """Tramo de la caja que se examina: la zona bloqueada, recortada a ``FIN_EXAMEN``."""
    v = zones.vault
    return replace(v, fin=FIN_EXAMEN) if v.inicio <= FIN_EXAMEN < v.fin else v


def limite_tramo(zones, desde: date, hasta: date) -> tuple[str, pd.Timestamp]:
    """Zona del tramo (``desarrollo`` o ``caja``) y su fin (las vistas no pasan de ahí)."""
    for nombre, z in (("desarrollo", zones.zonas["desarrollo"]), ("caja", examen(zones))):
        if z.inicio <= desde <= hasta <= z.fin:
            return nombre, z.end_utc
    raise ValueError(f"El tramo {desde}..{hasta} debe estar entero en Desarrollo o en la caja")


def ejecutar_tramo(
    cfg: dict,
    *,
    zones,
    desde: date,
    hasta: date,
    rol: str,
    backend=None,
    perfil=None,
    consumo_generado: bool = True,
    banco=None,
    raiz: Path | None = None,
) -> dict:
    """Costes diarios de A, B, C, C2, E y D en [desde, hasta] (días locales, incluidos).

    Devuelve ``{"dias": DataFrame(dia, A, B, C, C2, E, D), "resumen": dict}``. En la caja exige
    el permiso de la apertura (lo concede ``marea.protocol.vault`` o el subproceso).
    """
    from marea.backtest.datos import FuenteDatos
    from marea.banco import load_banco
    from marea.data.loader import DataLoader, StoreBackend, vault_access_granted
    from marea.forecast.base import Contexto
    from marea.forecast.combinado import PrevisorExperimento
    from marea.lines.lineas import correr, correr_optimizador
    from marea.optim.milp import ValorTerminal
    from marea.timeutils import local_midnight_utc

    zona, limite = limite_tramo(zones, desde, hasta)
    if zona == "caja" and not vault_access_granted():
        raise PermissionError("La caja solo se evalúa dentro de una apertura registrada")
    parches = permitir_entrenamiento_en_apertura()
    t0 = time.perf_counter()
    banco = banco or load_banco(cfg.get("cliente", "mixto"))
    r0 = zones.zonas["pre_entrenamiento"].start_utc
    extra = {}
    if consumo_generado:
        extra[SERIE_CONSUMO] = consumo_rol(r0, limite, rol, perfil)
    memo = BackendTramo(backend if backend is not None else StoreBackend(), r0, limite, extra)
    loader = DataLoader(memo, zones, cache=True)
    ini, fin = local_midnight_utc(desde), local_midnight_utc(hasta + timedelta(days=1))
    fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, limite=limite, semilla=rol)
    kw = {"repo": raiz} if raiz is not None else {}
    ctx = Contexto(banco, fuente, loader, zones, artefactos_dir=None, **kw)

    cols, segundos, con_liq = {}, {}, {}
    for linea in LINEAS_FIJAS:
        r = correr(linea, banco, fuente, desde, hasta)
        cols[linea] = r.dias.set_index("dia")["coste"]
        segundos[linea] = round(r.segundos, 1)
        con_liq[linea] = float(r.coste.total)
    previsor = PrevisorExperimento.desde_config(cfg.get("nombre", "candidato"), cfg, ctx)
    vt = cfg.get("valor_terminal")
    res = correr_optimizador(
        "D",
        banco,
        fuente,
        previsor,
        desde,
        hasta,
        valor_terminal=ValorTerminal(**vt) if vt else None,
    )
    cols["D"] = res.dias.set_index("dia")["coste"]
    segundos["D"] = round(res.segundos, 1)
    con_liq["D"] = float(res.coste.total)
    dias = pd.DataFrame(cols)[list(LINEAS)].reset_index(names="dia")
    if dias[list(LINEAS)].isna().any().any():
        raise ValueError("Hay días sin coste en alguna línea")
    resumen = {
        "zona": zona,
        "rango": [str(desde), str(hasta)],
        "rol_cliente": rol,
        "consumo_generado": consumo_generado,
        "banco_sha256": banco.sha256,
        "coste_total_con_liquidacion_eur": con_liq,
        "respaldos": previsor.resumen_respaldos(),
        "ajustes_modelo": len(previsor.artefactos()),
        "ve_incumplida_kwh": float(res.ve_incumplida_kwh),
        "datos_sha256": fuente.huella_datos()["sha256"],
        "parches": parches,
        "segundos": {**segundos, "total": round(time.perf_counter() - t0, 1)},
        "memoria_pico_mb": memoria_pico_mb(),
    }
    return {"dias": dias, "resumen": resumen}


def memoria_pico_mb() -> float | None:
    """Pico de memoria del proceso (MB): conjunto de trabajo en Windows, maxrss en Unix."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            k32 = ctypes.WinDLL("kernel32")
            psapi = ctypes.WinDLL("psapi")
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PMC),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
            return round(pmc.PeakWorkingSetSize / 2**20, 1)
        import resource

        kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(kb / (2**20 if sys.platform == "darwin" else 2**10), 1)
    except Exception:
        return None


# --- subproceso -------------------------------------------------------------------------------


def _comprobar_origen(src: Path) -> str:
    import marea

    origen = Path(marea.__file__).resolve()
    if src.resolve() not in origen.parents:
        raise RuntimeError(f"marea se importa de {origen}, no del candidato ({src})")
    return str(origen)


MARCA = "@@marea-caja-runner@@"


def empaquetar(dias: pd.DataFrame, resumen: dict) -> str:
    """Resultado para el padre: una línea ``MARCA`` + JSON con el resumen y los bytes del
    Parquet de días en base64. Nunca toca el disco."""
    buf = io.BytesIO()
    dias.to_parquet(buf, index=False)
    datos = {"resumen": resumen, "dias_parquet_b64": base64.b64encode(buf.getvalue()).decode()}
    return MARCA + json.dumps(datos, allow_nan=False)


def desempaquetar(stdout: str) -> tuple[bytes, dict]:
    lineas = [x for x in stdout.splitlines() if x.startswith(MARCA)]
    if len(lineas) != 1:
        raise RuntimeError("El subproceso no devolvió un resultado")
    datos = json.loads(lineas[0][len(MARCA) :])
    return base64.b64decode(datos["dias_parquet_b64"]), datos["resumen"]


def _ejecutar(a) -> str:
    origen = _comprobar_origen(a.src)
    from marea.data.loader import _isolated_vault_access
    from marea.forecast.combinado import validar
    from marea.protocol.zones import load_zones

    raw = a.config.read_bytes().replace(b"\r\n", b"\n")
    cfg = yaml.safe_load(raw.decode("utf-8")) or {}
    validar(cfg)
    if a.comprobar:
        # Todo lo que usará la ejecución existe en el código del candidato.
        from marea.backtest.datos import FuenteDatos  # noqa: F401
        from marea.consumo import generar_consumo  # noqa: F401
        from marea.forecast.base import Contexto  # noqa: F401
        from marea.lines.lineas import correr, correr_optimizador  # noqa: F401
        from marea.protocol import provenance

        inspect.getsource(provenance.range_problems)
        parches = permitir_entrenamiento_en_apertura()  # guarda conocida por hash
        return json.dumps({"origen": origen, "config": cfg.get("nombre"), "parches": parches})

    zones = load_zones()
    desde, hasta = date.fromisoformat(a.desde), date.fromisoformat(a.hasta)
    if a.apertura:
        with _isolated_vault_access(a.apertura):
            out = ejecutar_tramo(cfg, zones=zones, desde=desde, hasta=hasta, rol=a.rol)
    else:
        out = ejecutar_tramo(cfg, zones=zones, desde=desde, hasta=hasta, rol=a.rol)
    return empaquetar(out["dias"], {**out["resumen"], "origen_codigo": origen})


def main(argv: list[str] | None = None) -> int:
    """Todo en memoria; el resultado sale al final por la salida estándar (tubería del padre)
    en una línea con ``MARCA``. El padre ignora cualquier otra línea (p. ej. del resolvedor) y
    nunca la muestra. No se redirigen descriptores: pyomo captura los suyos y se bloquearía.
    Con ``--apertura``, un error solo deja en la salida de errores el tipo y la ubicación
    (nunca el mensaje)."""
    p = argparse.ArgumentParser(prog="caja_runner")
    p.add_argument("--src", required=True, type=Path)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--desde")
    p.add_argument("--hasta")
    p.add_argument("--rol", default="dev")
    p.add_argument("--apertura", default=None, help="Hash de la apertura (solo en la caja).")
    p.add_argument("--comprobar", action="store_true", help="Solo importa y valida.")
    a = p.parse_args(argv)

    try:
        linea = _ejecutar(a)
    except BaseException as exc:
        if not a.apertura:
            raise
        tb = traceback.extract_tb(exc.__traceback__)
        donde = f"{Path(tb[-1].filename).name}:{tb[-1].name}:{tb[-1].lineno}" if tb else "?"
        os.write(2, f"{type(exc).__name__} en {donde}\n".encode())
        os._exit(3)
    sys.stdout.write("\n" + linea + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
