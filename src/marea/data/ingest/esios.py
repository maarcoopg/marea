"""Previsiones de REE (ESIOS) de demanda, eólica y fotovoltaica peninsulares a D+1.

Indicadores (API ``api.esios.ree.es``, token propio):

- 1775 "Previsión diaria D+1 demanda" -> ``esios_prev_demanda_d1``
- 1777 "Previsión diaria D+1 eólica" -> ``esios_prev_eolica_d1``
- 1779 "Previsión diaria D+1 fotovoltaica" -> ``esios_prev_fv_d1``

Son previsiones de horizonte FIJO: la de un día D se hace el día D-1 (no se sobrescriben
como las previsiones rodantes 460/541/542, cuya última versión histórica sería una fuga).

**Disponibilidad (``available_at``), regla conservadora.** La API no da la hora a la que
se publicó cada valor histórico. Lo único demostrable por la definición del indicador
("D+1") es que la previsión de D existe antes de que empiece D. Regla: ``available_at`` =
00:00 Europe/Madrid del día de entrega. Consecuencia: a las 14:00 de D-1 (decisión)
estas series NO están disponibles ni para D ni para D+1; solo sirven como historia.
Si en vivo se mide la hora real de publicación (descarga antes de D), se podrá
adelantar con evidencia; hasta entonces se declara así.

**Token.** ``MAREA_ESIOS_TOKEN`` o ``~/.marea/esios_token``. Nunca se escribe en el
repositorio, los registros ni los mensajes de error.

**Caché.** Un JSON por indicador y mes local en ``<datos>/raw/esios/<id>/AAAA-MM.json``.
Un mes completo y cerrado (terminó hace más de 2 días) no se vuelve a pedir.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from marea.config import RAW_ROOT, TZ_LOCAL
from marea.data.ingest import http
from marea.timeutils import now_utc

log = logging.getLogger(__name__)

URL = "https://api.esios.ree.es/indicators/{id}"
INDICADORES = {
    "esios_prev_demanda_d1": 1775,
    "esios_prev_eolica_d1": 1777,
    "esios_prev_fv_d1": 1779,
}
COLUMNAS = ["ts_utc", "available_at", "valor_mw", "resolucion_min", "indicador"]


class ErrorEsios(RuntimeError):
    pass


def token() -> str:
    """Token de ESIOS (variable de entorno o archivo del usuario). Nunca se registra."""
    valor = os.environ.get("MAREA_ESIOS_TOKEN")
    if not valor:
        path = Path.home() / ".marea" / "esios_token"
        if not path.is_file():
            raise ErrorEsios("Falta el token de ESIOS (MAREA_ESIOS_TOKEN o ~/.marea/esios_token)")
        valor = path.read_text(encoding="utf-8").strip()
    if not valor:
        raise ErrorEsios("El token de ESIOS está vacío")
    return valor


def _cabeceras() -> dict:
    return {
        "x-api-key": token(),
        "Accept": "application/json; application/vnd.esios-api-v1+json",
    }


def meses(desde: date, hasta: date) -> list[date]:
    """Primer día de cada mes local que toca [desde, hasta]."""
    out, m = [], date(desde.year, desde.month, 1)
    while m <= hasta:
        out.append(m)
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return out


def _fin_mes(m: date) -> date:
    return date(m.year + (m.month == 12), m.month % 12 + 1, 1) - timedelta(days=1)


def _ruta(raiz: Path, indicador: int, mes: date) -> Path:
    return raiz / "esios" / str(indicador) / f"{mes:%Y-%m}.json"


def descargar_mes(indicador: int, mes: date, *, raiz: Path = RAW_ROOT, hoy: date | None = None):
    """Valores crudos del mes (desde la caché si el mes está cerrado)."""
    hoy = hoy or now_utc().tz_convert(TZ_LOCAL).date()
    path = _ruta(raiz, indicador, mes)
    cerrado = _fin_mes(mes) < hoy - timedelta(days=2)
    if path.is_file() and cerrado:
        return json.loads(path.read_text(encoding="utf-8"))
    ini = pd.Timestamp(mes, tz=TZ_LOCAL)
    fin = pd.Timestamp(_fin_mes(mes) + timedelta(days=1), tz=TZ_LOCAL) - pd.Timedelta("1s")
    params = {
        "start_date": ini.isoformat(),
        "end_date": fin.isoformat(),
        "geo_ids[]": 8741,  # Península
    }
    resp = http.get(URL.format(id=indicador), headers=_cabeceras(), params=params)
    if resp.status_code != 200:
        # Sin cabeceras ni URL completa en el error: nunca exponer el token.
        raise ErrorEsios(f"ESIOS {indicador} {mes:%Y-%m}: HTTP {resp.status_code}")
    valores = resp.json()["indicator"]["values"]
    datos = {"indicador": indicador, "mes": f"{mes:%Y-%m}", "values": valores}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return datos


def a_tabla(datos: dict) -> pd.DataFrame:
    """Filas del almacén: ``available_at`` = 00:00 local del día de entrega (conservadora)."""
    vals = [v for v in datos["values"] if v.get("geo_id") in (None, 8741)]
    if not vals:
        return pd.DataFrame(columns=COLUMNAS)
    df = pd.DataFrame(vals)
    ts = pd.to_datetime(df["datetime_utc"], utc=True)
    dia = ts.dt.tz_convert(TZ_LOCAL).dt.normalize()
    out = pd.DataFrame(
        {
            "ts_utc": ts,
            "available_at": dia.dt.tz_convert("UTC"),
            "valor_mw": df["value"].astype(float),
        }
    ).sort_values("ts_utc")
    paso = out["ts_utc"].diff().dt.total_seconds().div(60)
    out["resolucion_min"] = paso.where(paso > 0).bfill().ffill().fillna(60).astype(int)
    out["indicador"] = int(datos["indicador"])
    return out.drop_duplicates("ts_utc", keep="last").reset_index(drop=True)[COLUMNAS]


def descargar(
    serie: str, desde: date, hasta: date, *, raiz: Path = RAW_ROOT, hoy: date | None = None
) -> pd.DataFrame:
    indicador = INDICADORES[serie]
    partes = []
    for m in meses(desde, hasta):
        partes.append(a_tabla(descargar_mes(indicador, m, raiz=raiz, hoy=hoy)))
        log.info("ESIOS %s %s: %d filas", serie, f"{m:%Y-%m}", len(partes[-1]))
    df = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame(columns=COLUMNAS)
    dia = df["ts_utc"].dt.tz_convert(TZ_LOCAL).dt.date
    return df[(dia >= desde) & (dia <= hasta)].reset_index(drop=True)
