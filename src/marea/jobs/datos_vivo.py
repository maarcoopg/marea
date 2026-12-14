"""Descarga incremental del vivo y consumo del cliente simulado (semilla secreta).

Solo se descarga desde el inicio del puente (nunca la caja): OMIE día a día (sin el zip
anual, que traería toda la caja), Open-Meteo Previous Runs (meteo prevista) y ERA5
(meteo real, ~6 días de retraso, para puntuar). ESIOS no hace falta todavía; si un
previsor lo necesitara, el token sale de ``marea.jobs.secretos`` y nunca se registra.

Los datos van al almacén (``data/``, fuera de git): OMIE no se redistribuye, se publican
el código y los resultados. En Actions, ``data/`` se conserva entre ejecuciones con la
caché de Actions; si se pierde, se vuelve a descargar desde el puente.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import pandas as pd

from marea import consumo
from marea.config import DATA_ROOT
from marea.data import almacen
from marea.data.loader import LIBRE_DIR
from marea.jobs import nucleo
from marea.timeutils import local_midnight_utc

log = logging.getLogger(__name__)
DIAS_ATRAS = 25  # ventana de re-descarga (cubre revisiones y huecos de días anteriores)


HISTORIA_DIAS = 400  # historia para entrenar previsores (vivo_entrenamiento: incluye la caja)


def ventana(modo: nucleo.Modo, dia: date, hoy: date) -> tuple[date, date]:
    """Días [desde, hasta] a re-descargar: desde el puente, como mucho ``DIAS_ATRAS`` atrás."""
    inicio = modo.zones.zonas["puente"].inicio
    return max(inicio, min(dia, hoy) - timedelta(days=DIAS_ATRAS)), dia


def inicio_historia(modo: nucleo.Modo, dia: date) -> date:
    return max(modo.zones.zonas["pre_entrenamiento"].inicio, dia - timedelta(days=HISTORIA_DIAS))


def _tiene_mes(serie: str, d: date) -> bool:
    mes = f"{d:%Y-%m}.parquet"
    return any((DATA_ROOT / sub / serie / mes).is_file() for sub in (LIBRE_DIR, "vault"))


def descargar_historia(modo: nucleo.Modo, dia: date, hoy: date) -> dict:
    """Una vez (después la conserva la caché de Actions): historia de precios y meteo desde
    ``HISTORIA_DIAS`` atrás hasta el puente, para ENTRENAR previsores del vivo."""
    from marea.data.ingest import omie
    from marea.data.ingest import openmeteo as om

    desde = inicio_historia(modo, dia)
    hasta = modo.zones.zonas["puente"].inicio - timedelta(days=1)
    if hasta < desde or (
        _tiene_mes(omie.SERIE, desde) and _tiene_mes(om.serie_real(om.NAVE.nombre), desde)
    ):
        return {}
    res = omie.download_range(desde, hasta)
    almacen.write_series(omie.SERIE, res.data, key=("ts_utc",))
    return {
        "historia": [str(desde), str(hasta)],
        "omie_filas": len(res.data),
        "meteo_filas": descargar_meteo(desde, hasta, hoy),
    }


def descargar_omie(desde: date, hasta: date) -> int:
    from marea.data.ingest import omie

    frames, faltan = [], []
    d = desde
    while d <= hasta:
        try:
            frames.append(omie.fetch_day(d))
        except omie.OmieNotPublishedError:
            faltan.append(d)
        d += timedelta(days=1)
    if faltan:
        log.info("OMIE sin publicar: %s", [str(x) for x in faltan])
    if not frames:
        return 0
    data = pd.concat(frames, ignore_index=True)
    data["descargado_utc"] = pd.Timestamp.now(tz="UTC").floor("s")
    almacen.write_series(omie.SERIE, data[omie.COLUMNS], key=("ts_utc",))
    return len(data)


def descargar_meteo(desde: date, hasta: date, hoy: date) -> dict[str, int]:
    from marea.data.ingest import openmeteo as om

    out = {}
    nave = om.NAVE
    trabajos = [(nave, om.MODELO_PRINCIPAL), (nave, om.MODELO_SECUNDARIO)]
    trabajos += [(p, om.MODELO_PRINCIPAL) for p in om.PUNTOS_EXTRA]
    for punto, modelo in trabajos:
        df = om.fetch_previous_runs(punto, modelo, desde, hasta)
        name = om.serie_prev(modelo, punto.nombre)
        out[name] = sum(almacen.write_series(name, df, key=("ts_utc", "plazo_dias")).values())
    fin_real = min(hasta, hoy - timedelta(days=1))
    # Aunque ERA5 aún no tenga nada del puente, la serie debe existir (vacía) en el almacén.
    (DATA_ROOT / LIBRE_DIR / om.serie_real(nave.nombre)).mkdir(parents=True, exist_ok=True)
    if fin_real >= desde:
        df = om.fetch_real(nave, desde, fin_real)
        name = om.serie_real(nave.nombre)
        out[name] = sum(almacen.write_series(name, df).values())
    return out


def generar_consumo_vivo(modo: nucleo.Modo, hasta: date) -> int:
    """Consumo del cliente simulado (semilla vivo) desde ``HISTORIA_DIAS`` atrás (historia para
    entrenar, vivo_entrenamiento) hasta ``hasta`` + 3 días.

    Determinista por día: regenerarlo da lo mismo. ``available_at`` = cuarto + 15 min, así que
    las vistas ``as_of`` solo ven lo ya medido. Solo dentro del permiso del vivo.
    """
    with modo.permiso():
        inicio = local_midnight_utc(inicio_historia(modo, hasta))
        df = consumo.generar_consumo(
            inicio, local_midnight_utc(hasta + timedelta(days=3)), semilla="vivo"
        )
        cuenta = almacen.write_series(nucleo.SERIE_CONSUMO_VIVO, df, zones=modo.zones)
    return sum(cuenta.values())


def actualizar(modo: nucleo.Modo, dia: date, hoy: date) -> dict:
    """Descarga incremental para planificar ``dia`` y puntuar lo pendiente (modo vivo)."""
    modo = modo.para_entrenar()
    desde, hasta = ventana(modo, dia, hoy)
    resumen = {"ventana": [str(desde), str(hasta)], **descargar_historia(modo, dia, hoy)}
    resumen["omie_filas"] = descargar_omie(desde, hasta)
    resumen["meteo_filas"] = descargar_meteo(desde, hasta, hoy)
    resumen["consumo_filas"] = generar_consumo_vivo(modo, hasta)
    return resumen
