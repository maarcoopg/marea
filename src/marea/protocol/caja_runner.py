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
- Si el código del candidato no permite entrenar en memoria con datos de la caja dentro de
  la apertura, se instala ese permiso (``provenance.range_problems``) y se declara en
  ``parches``. No cambia ningún cálculo del modelo: solo deja pasar la guarda.
"""

from __future__ import annotations

import argparse
import inspect
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

LINEAS_FIJAS = ("A", "B", "C", "C2", "E")
LINEAS = (*LINEAS_FIJAS, "D")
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


def permitir_entrenamiento_en_apertura() -> list[str]:
    """Si la guarda del candidato no lo permite, deja entrenar EN MEMORIA dentro de la apertura.

    Con el permiso de la apertura activo y ``entrenamiento_vivo=True`` (modelo en memoria, sin
    manifiesto escrito), un rango que toca la caja es válido si no pasa del fin de la caja.
    Fuera de la apertura la guarda original decide igual que siempre.
    """
    from marea.data import loader as ld
    from marea.protocol import provenance
    from marea.timeutils import to_utc

    original = provenance.range_problems
    if "vault_access_granted" in inspect.getsource(original):
        return []  # el candidato ya lo contempla

    def range_problems(inicio, fin, zones, *, entrenamiento_vivo=False):
        if entrenamiento_vivo and ld.vault_access_granted():
            start, end = to_utc(inicio), to_utc(fin)
            if start < end and zones.overlaps_vault(start, end):
                if end > zones.vault.end_utc:
                    return [f"el rango [{start}, {end}) pasa del fin de la caja"]
                return []
        return original(inicio, fin, zones, entrenamiento_vivo=entrenamiento_vivo)

    provenance.range_problems = range_problems
    return ["provenance.range_problems: entrenamiento en memoria permitido dentro de la apertura"]


# --- tramo ----------------------------------------------------------------------------------


def limite_tramo(zones, desde: date, hasta: date) -> tuple[str, pd.Timestamp]:
    """Zona del tramo (``desarrollo`` o ``caja``) y su fin (las vistas no pasan de ahí)."""
    for nombre in ("desarrollo", "caja"):
        z = zones.zonas[nombre]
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
    parches = permitir_entrenamiento_en_apertura() if zona == "caja" else []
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
    }
    return {"dias": dias, "resumen": resumen}


# --- subproceso -------------------------------------------------------------------------------


def _comprobar_origen(src: Path) -> str:
    import marea

    origen = Path(marea.__file__).resolve()
    if src.resolve() not in origen.parents:
        raise RuntimeError(f"marea se importa de {origen}, no del candidato ({src})")
    return str(origen)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="caja_runner")
    p.add_argument("--src", required=True, type=Path)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--desde")
    p.add_argument("--hasta")
    p.add_argument("--rol", default="dev")
    p.add_argument("--apertura", default=None, help="Hash de la apertura (solo en la caja).")
    p.add_argument("--salida", type=Path)
    p.add_argument("--comprobar", action="store_true", help="Solo importa y valida.")
    a = p.parse_args(argv)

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
        print(json.dumps({"origen": origen, "config": cfg.get("nombre")}))
        return 0

    zones = load_zones()
    desde, hasta = date.fromisoformat(a.desde), date.fromisoformat(a.hasta)
    if a.apertura:
        with _isolated_vault_access(a.apertura):
            out = ejecutar_tramo(cfg, zones=zones, desde=desde, hasta=hasta, rol=a.rol)
    else:
        out = ejecutar_tramo(cfg, zones=zones, desde=desde, hasta=hasta, rol=a.rol)
    a.salida.mkdir(parents=True, exist_ok=True)
    out["dias"].to_parquet(a.salida / "dias.parquet", index=False)
    resumen = {**out["resumen"], "origen_codigo": origen}
    (a.salida / "resumen.json").write_text(json.dumps(resumen, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
