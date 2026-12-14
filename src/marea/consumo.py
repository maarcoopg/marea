"""Consumo base sintético de la nave ("cliente simulado").

1. **Perfiles** (``ajustar_perfiles``): forma normalizada (media 1) por tipo de día
   (laborable, sábado, festivo/domingo), mes y cuarto de hora local, a partir de cargas
   reales de empresas: KIT (pymes industriales alemanas, 15 min) y GoiEner (contadores
   españoles no residenciales, horario). Cada sitio se normaliza por su media y los
   tipos de día se asignan con el calendario de festivos de su país.
2. **Generador** (``generar_consumo``): perfil del calendario español (festivos
   nacionales y de Aragón) x factor diario lognormal x ruido AR(1) intradía, con una
   perturbación de la forma (escala estacional y desfase de horario) sorteada por rol.

Semillas por rol: ``dev`` se usa en desarrollo; ``caja`` y ``vivo`` derivan de un secreto
fuera del repositorio (variable ``MAREA_SEMILLA_SECRETA``) y solo se generan dentro de
una apertura de la caja o del proceso en vivo. La aleatoriedad se siembra por día, así
que generar un rango más corto da exactamente los mismos valores (y nunca depende del
futuro). Las cargas flexibles (VE, frío) no están aquí: las modela el simulador.

Unidades: ``consumo_pu``, potencia media del cuarto en "por unidad" de la media anual.
El banco fija los kW reales al escalar.
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

import holidays
import numpy as np
import pandas as pd

from marea.config import DATA_ROOT, TZ_LOCAL
from marea.errors import ProtocolError
from marea.timeutils import to_utc

SERIE_DEV = "consumo_base_dev"
TIPOS_DIA = ("laborable", "sabado", "festivo")
DIAS_POR_ANIO = {"laborable": 250, "sabado": 52, "festivo": 63}  # aproximado, para normalizar
ROLES = ("dev", "caja", "vivo")
ENTROPIA_DEV = 20261214  # pública: el rol dev no tiene nada que ocultar
PESO_GOIENER = 0.5  # mezcla de fuentes (parámetro del banco)
SIGMA_DIA = 0.08  # dispersión lognormal del nivel diario
PHI_AR = 0.85  # persistencia del ruido entre cuartos
SIGMA_AR = 0.06
PERFIL_PATH = DATA_ROOT / "perfiles" / "perfil_consumo.parquet"


# --- calendario -------------------------------------------------------------------


@lru_cache(maxsize=8)
def _festivos(pais: str, subdiv: str | None, anios: tuple[int, ...]) -> frozenset:
    cal = holidays.country_holidays(pais, subdiv=subdiv, years=list(anios))
    return frozenset(cal.keys())


def tipo_dia(dias: pd.Series | pd.DatetimeIndex, pais: str = "ES", subdiv: str | None = "AR"):
    """``laborable``/``sabado``/``festivo`` (domingo o festivo) por día local."""
    d = pd.DatetimeIndex(pd.to_datetime(pd.Series(dias)).to_numpy())
    anios = tuple(sorted(set(d.year)))
    fest = _festivos(pais, subdiv, anios)
    es_festivo = np.array([x.date() in fest for x in d]) | (d.day_of_week == 6)
    out = np.where(d.day_of_week == 5, "sabado", "laborable")
    return np.where(es_festivo, "festivo", out)


# --- perfiles ------------------------------------------------------------------------


def _perfil_fuente(df: pd.DataFrame, pais: str, subdiv: str | None) -> pd.DataFrame:
    """``df``: sitio, ts_local (inicio, ingenuo), kw. Devuelve media normalizada por celda."""
    df = df.dropna(subset=["kw"]).copy()
    medias = df.groupby("sitio")["kw"].transform("mean")
    df = df[medias > 0]
    df["pu"] = df["kw"] / medias[medias > 0]
    ts = pd.DatetimeIndex(df["ts_local"])
    df["tipo_dia"] = tipo_dia(ts.normalize(), pais, subdiv)
    df["mes"] = ts.month
    df["cuarto"] = ts.hour * 4 + ts.minute // 15
    # Primero por sitio (cada sitio pesa igual), luego media entre sitios.
    por_sitio = df.groupby(["sitio", "tipo_dia", "mes", "cuarto"])["pu"].mean()
    return por_sitio.groupby(["tipo_dia", "mes", "cuarto"]).mean().rename("pu").reset_index()


def ajustar_perfiles(kit: pd.DataFrame, goiener: pd.DataFrame | None) -> pd.DataFrame:
    """Perfil final: columnas tipo_dia, mes, cuarto (0..95), pu (media global 1)."""
    p_kit = _perfil_fuente(kit, "DE", None)
    if goiener is not None and not goiener.empty:
        p_goi = _perfil_fuente(goiener, "ES", "PV")
        m = p_kit.merge(p_goi, on=["tipo_dia", "mes", "cuarto"], how="outer", suffixes=("_k", "_g"))
        m["pu"] = (1 - PESO_GOIENER) * m["pu_k"].fillna(m["pu_g"]) + PESO_GOIENER * m[
            "pu_g"
        ].fillna(m["pu_k"])
        perfil = m[["tipo_dia", "mes", "cuarto", "pu"]]
    else:
        perfil = p_kit
    completo = pd.MultiIndex.from_product(
        [TIPOS_DIA, range(1, 13), range(96)], names=["tipo_dia", "mes", "cuarto"]
    )
    perfil = perfil.set_index(["tipo_dia", "mes", "cuarto"])["pu"].reindex(completo)
    perfil = perfil.groupby(level=["tipo_dia", "cuarto"]).transform(lambda s: s.fillna(s.mean()))
    # Media 1 en un año típico: cada tipo de día pesa según su frecuencia.
    pesos = perfil.index.get_level_values("tipo_dia").map(DIAS_POR_ANIO).to_numpy(float)
    perfil = perfil / np.average(perfil.to_numpy(), weights=pesos)
    return perfil.reset_index()


def guardar_perfil(perfil: pd.DataFrame, path: Path | None = None) -> Path:
    path = Path(path) if path is not None else PERFIL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    perfil.to_parquet(path, index=False)
    return path


def cargar_perfil(path: Path | None = None) -> pd.DataFrame:
    return pd.read_parquet(Path(path) if path is not None else PERFIL_PATH)


# --- semillas -----------------------------------------------------------------------


def _entropia(semilla: str) -> int:
    if semilla not in ROLES:
        raise ValueError(f"Semilla {semilla!r} no válida: {ROLES}")
    if semilla == "dev":
        return ENTROPIA_DEV
    from marea.data.loader import live_access_granted, vault_access_granted

    permitido = vault_access_granted() if semilla == "caja" else live_access_granted()
    if not permitido:
        raise ProtocolError(
            f"La semilla {semilla!r} solo se usa dentro de "
            f"{'una apertura de la caja' if semilla == 'caja' else 'el proceso en vivo'}."
        )
    secreto = os.environ.get("MAREA_SEMILLA_SECRETA")
    if not secreto:
        raise ProtocolError("Falta MAREA_SEMILLA_SECRETA (secreto fuera del repositorio).")
    return int.from_bytes(hashlib.sha256(f"{semilla}:{secreto}".encode()).digest()[:8], "big")


def _rng(entropia: int, *clave: int) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence(entropia, spawn_key=clave))


# --- generador ----------------------------------------------------------------------


def generar_consumo(
    inicio: object,
    fin: object,
    *,
    semilla: str = "dev",
    perfil: pd.DataFrame | None = None,
    base: float = 1.0,
) -> pd.DataFrame:
    """Consumo base en [inicio, fin), cuartos de hora en UTC. Determinista por día."""
    perfil = perfil if perfil is not None else cargar_perfil()
    entropia = _entropia(semilla)
    pert = _rng(entropia, 0)
    escala_estacional = pert.uniform(0.85, 1.15)
    desfase = int(pert.integers(-2, 3))  # cuartos
    tabla = perfil.set_index(["tipo_dia", "mes", "cuarto"])["pu"]
    media_mes = tabla.groupby(level="mes").transform("mean")
    tabla = 1.0 + (tabla - 1.0) + (media_mes - 1.0) * (escala_estacional - 1.0)

    start, end = to_utc(inicio), to_utc(fin)
    idx = pd.date_range(start, end, freq="15min", inclusive="left")
    if len(idx) == 0:
        return pd.DataFrame(columns=["ts_utc", "available_at", "consumo_pu"])
    local = idx.tz_convert(TZ_LOCAL)
    cuarto = ((local.hour * 4 + local.minute // 15) - desfase) % 96
    dias = local.normalize().tz_localize(None)
    tipos = tipo_dia(dias)
    base_perfil = tabla.reindex(pd.MultiIndex.from_arrays([tipos, local.month, cuarto])).to_numpy()

    valores = np.empty(len(idx))
    dia_ord = np.array([d.toordinal() for d in dias.date])
    for d in np.unique(dia_ord):
        pos = np.flatnonzero(dia_ord == d)
        rng = _rng(entropia, 1, int(d))
        nivel = rng.lognormal(-(SIGMA_DIA**2) / 2, SIGMA_DIA)
        # Siempre 100 sorteos (máximo de cuartos de un día): el resultado no depende
        # de cuántos cuartos del día entren en el rango pedido.
        eps = rng.normal(0.0, SIGMA_AR, size=100)
        ar = np.empty(100)
        ar[0] = eps[0] / np.sqrt(1 - PHI_AR**2)
        for k in range(1, 100):
            ar[k] = PHI_AR * ar[k - 1] + eps[k]
        # Posición del cuarto dentro de su día local (no dentro del rango).
        ini_dia = pd.Timestamp(pd.Timestamp.fromordinal(int(d)), tz=TZ_LOCAL).tz_convert("UTC")
        k = ((idx[pos] - ini_dia) // pd.Timedelta("15min")).astype(int)
        valores[pos] = base_perfil[pos] * nivel * (1.0 + ar[k])
    out = pd.DataFrame({"ts_utc": idx, "consumo_pu": np.clip(valores, 0.0, None) * base})
    out["available_at"] = out["ts_utc"] + pd.Timedelta("15min")
    return out[["ts_utc", "available_at", "consumo_pu"]]
