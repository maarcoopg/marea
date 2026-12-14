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


def ventana(modo: nucleo.Modo, dia: date, hoy: date) -> tuple[date, date]:
    """Días [desde, hasta] a descargar: desde el puente, como mucho ``DIAS_ATRAS`` atrás."""
    inicio = modo.inicio.tz_convert(nucleo.TZ_LOCAL).date()
    return max(inicio, min(dia, hoy) - timedelta(days=DIAS_ATRAS)), dia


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
    """Consumo del cliente simulado desde el puente hasta ``hasta`` + 3 días (semilla vivo).

    Determinista por día: regenerarlo da lo mismo. ``available_at`` = cuarto + 15 min, así que
    las vistas ``as_of`` solo ven lo ya medido. Solo dentro del permiso del vivo.
    """
    with modo.permiso():
        df = consumo.generar_consumo(
            modo.inicio, local_midnight_utc(hasta + timedelta(days=3)), semilla="vivo"
        )
        cuenta = almacen.write_series(nucleo.SERIE_CONSUMO_VIVO, df, zones=modo.zones)
    return sum(cuenta.values())


def actualizar(modo: nucleo.Modo, dia: date, hoy: date) -> dict:
    """Descarga incremental para planificar ``dia`` y puntuar lo pendiente (modo vivo)."""
    desde, hasta = ventana(modo, dia, hoy)
    resumen = {"ventana": [str(desde), str(hasta)]}
    resumen["omie_filas"] = descargar_omie(desde, hasta)
    resumen["meteo_filas"] = descargar_meteo(desde, hasta, hoy)
    resumen["consumo_filas"] = generar_consumo_vivo(modo, hasta)
    return resumen
