"""Cargas reales de empresas para ajustar la forma del consumo sintético.

- **KIT** (Zenodo 3899018, CC BY 4.0, Braeuer et al.): 50 plantas industriales alemanas,
  15 min, 2016 (20) y 2017 (30). Marca temporal = fin del cuarto, hora local alemana. El
  archivo de 2017 tiene el fin de semana en viernes-sábado: se corrige con
  ``desfase_semanal`` (+1 día) y se declara.
- **GoiEner** (Zenodo 7362093, licencia a aclarar: CC BY 4.0 en el registro, CC BY-SA en
  la descripción; se trata como BY-SA): contadores españoles horarios. Se usa el archivo
  imputado post-pandemia (``imp-post``) y solo clientes no residenciales: tarifa de
  empresa (3.0TD/3.0A/6.xTD) y CNAE de industria, comercio o transporte/almacén.
  Supuesto declarado: la marca temporal es el inicio de la hora en hora local.

Se devuelven en formato largo: ``fuente``, ``sitio``, ``ts_local`` (inicio del intervalo,
ingenuo), ``kw`` (potencia media del intervalo).
"""

from __future__ import annotations

import logging
import tarfile
from pathlib import Path

import pandas as pd

from marea.config import RAW_ROOT
from marea.data.ingest import http

log = logging.getLogger(__name__)

KIT_URL = "https://zenodo.org/api/records/3899018/files/{name}/content"
KIT_FILES = ("LoadProfile_20IPs_2016.csv", "LoadProfile_30IPs_2017.csv")
GOIENER_URL = "https://zenodo.org/api/records/7362094/files/{name}/content"
GOIENER_ARCHIVO = "imp-post.tzst"
TARIFAS_EMPRESA = ("3.0TD", "3.0A", "3.1A", "6.1TD", "6.1A", "6.2TD")
# Divisiones CNAE: industria (10-33), comercio (45-47), transporte y almacenamiento (49-53).
CNAE_DIVISIONES = (*range(10, 34), 45, 46, 47, 49, 50, 51, 52, 53)
MIN_DIAS = 300


def raw_dir(fuente: str) -> Path:
    return RAW_ROOT / fuente


def descargar_kit() -> list[Path]:
    return [http.download_file(KIT_URL.format(name=n), raw_dir("kit") / n) for n in KIT_FILES]


def parse_kit(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, sep=";", skiprows=1, decimal=".")
    raw = df.pop("Time stamp").astype(str).str.strip()
    # La hora repetida del cambio de hora de octubre viene marcada "a"/"b": se deja "a".
    keep = ~raw.str.endswith(" b")
    df, raw = df[keep.to_numpy()], raw[keep].str.replace(r" [ab]$", "", regex=True)
    ts = pd.to_datetime(raw, format="%d.%m.%Y %H:%M:%S")
    df.index = pd.DatetimeIndex(ts.to_numpy()) - pd.Timedelta("15min")
    largo = (
        df.rename_axis("ts_local")
        .reset_index()
        .melt(id_vars="ts_local", var_name="sitio", value_name="kw")
    )
    largo["sitio"] = path.stem + ":" + largo["sitio"].astype(str)
    largo["kw"] = pd.to_numeric(largo["kw"], errors="coerce")
    desfase = desfase_semanal(largo)
    if desfase:
        log.warning(
            "KIT %s: fechas desplazadas %+d día(s) para alinear el fin de semana",
            path.name,
            desfase,
        )
        largo["ts_local"] = largo["ts_local"] + pd.Timedelta(days=desfase)
    largo["fuente"] = "kit"
    return largo[["fuente", "sitio", "ts_local", "kw"]]


def desfase_semanal(largo: pd.DataFrame) -> int:
    """Días a sumar a las fechas para que sábado y domingo sean los días de menor carga.

    El archivo de 2017 de KIT tiene el mínimo semanal en viernes y sábado (su calendario
    parece desplazado un día); con esta corrección empírica se alinea con el de 2016.
    """
    pu = largo["kw"] / largo.groupby("sitio")["kw"].transform("mean")
    diario = pu.groupby(largo["ts_local"].dt.normalize()).mean()
    dow = diario.index.day_of_week
    mejor = min(range(-3, 4), key=lambda s: diario[((dow + s) % 7) >= 5].mean())
    return int(mejor)


def cargar_kit() -> pd.DataFrame:
    return pd.concat([parse_kit(p) for p in descargar_kit()], ignore_index=True)


def clientes_goiener(metadata: pd.DataFrame) -> pd.DataFrame:
    """Filtra los contadores no residenciales de interés (tarifa de empresa + CNAE)."""
    cnae = pd.to_numeric(metadata["cnae"], errors="coerce")
    division = cnae // 100
    mask = (
        metadata["contracted_tariff"].isin(TARIFAS_EMPRESA)
        & division.isin(CNAE_DIVISIONES)
        & (metadata["length_days"] >= MIN_DIAS)
    )
    return metadata[mask]


def cargar_goiener() -> pd.DataFrame:
    """Descarga (si falta) y extrae en streaming solo los clientes filtrados."""
    import zstandard

    meta_path = http.download_file(
        GOIENER_URL.format(name="metadata.csv"), raw_dir("goiener") / "metadata.csv"
    )
    elegidos = set(clientes_goiener(pd.read_csv(meta_path))["user"])
    cache = raw_dir("goiener") / "no_residenciales.parquet"
    if cache.exists():
        df = pd.read_parquet(cache)
        if set(df["sitio"].unique()) <= elegidos:
            return df
    archivo = http.download_file(
        GOIENER_URL.format(name=GOIENER_ARCHIVO), raw_dir("goiener") / GOIENER_ARCHIVO
    )
    frames = []
    with archivo.open("rb") as fh:
        reader = zstandard.ZstdDecompressor().stream_reader(fh)
        with tarfile.open(fileobj=reader, mode="r|") as tf:
            for member in tf:
                if not member.isfile() or not member.name.endswith(".csv"):
                    continue
                user = Path(member.name).stem
                if user not in elegidos:
                    continue
                f = tf.extractfile(member)
                if f is None:
                    continue
                d = pd.read_csv(f)
                frames.append(
                    pd.DataFrame(
                        {
                            "fuente": "goiener",
                            "sitio": user,
                            "ts_local": pd.to_datetime(d["timestamp"]),
                            "kw": pd.to_numeric(d["kWh"], errors="coerce"),  # kWh en 1 h = kW
                        }
                    )
                )
    log.info("GoiEner: %d clientes no residenciales extraídos", len(frames))
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if not df.empty:
        # Cuartos de hora a partir de la hora (potencia constante): misma rejilla que KIT.
        df = df.loc[df.index.repeat(4)].reset_index(drop=True)
        df["ts_local"] = df["ts_local"] + pd.to_timedelta((df.index % 4) * 15, unit="min")
        cache.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache, index=False)
    return df
