"""Ingesta ESIOS sin red: tabla, disponibilidad conservadora, caché y token."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from marea.data.ingest import esios


def _valores(dia: str, horas: int = 24) -> list[dict]:
    t0 = pd.Timestamp(dia, tz="Europe/Madrid").tz_convert("UTC")
    return [
        {"datetime_utc": (t0 + pd.Timedelta(hours=h)).isoformat(), "value": h, "geo_id": 8741}
        for h in range(horas)
    ] + [{"datetime_utc": t0.isoformat(), "value": -1, "geo_id": 3}]  # otra zona: fuera


def test_tabla_y_disponibilidad_conservadora():
    df = esios.a_tabla({"indicador": 1777, "values": _valores("2024-03-31", 23)})
    assert len(df) == 23 and (df["valor_mw"] >= 0).all()
    inicio_dia = pd.Timestamp("2024-03-31", tz="Europe/Madrid").tz_convert("UTC")
    assert (df["available_at"] == inicio_dia).all()  # 00:00 local del día de entrega
    assert set(df["resolucion_min"]) == {60}
    # A las 14:00 de D-1 nada de D está disponible.
    tau = pd.Timestamp("2024-03-30 14:00", tz="Europe/Madrid").tz_convert("UTC")
    assert (df["available_at"] > tau).all()


def test_meses():
    assert esios.meses(date(2024, 11, 20), date(2025, 1, 3)) == [
        date(2024, 11, 1),
        date(2024, 12, 1),
        date(2025, 1, 1),
    ]


def test_mes_cerrado_sale_de_la_cache_sin_red(tmp_path, monkeypatch):
    path = tmp_path / "esios" / "1775" / "2024-03.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"indicador": 1775, "values": _valores("2024-03-05")}))

    def sin_red(*a, **k):
        raise AssertionError("no debe pedir a la red")

    monkeypatch.setattr(esios.http, "get", sin_red)
    df = esios.descargar(
        "esios_prev_demanda_d1", date(2024, 3, 1), date(2024, 3, 31), raiz=tmp_path
    )
    assert len(df) == 24


def test_token_nunca_en_el_error(tmp_path, monkeypatch):
    monkeypatch.setenv("MAREA_ESIOS_TOKEN", "secreto-de-prueba")

    class Resp:
        status_code = 403

    monkeypatch.setattr(esios.http, "get", lambda *a, **k: Resp())
    with pytest.raises(esios.ErrorEsios) as exc:
        esios.descargar_mes(1777, date(2024, 3, 1), raiz=tmp_path, hoy=date(2024, 3, 10))
    assert "secreto" not in str(exc.value)
    monkeypatch.delenv("MAREA_ESIOS_TOKEN")
    monkeypatch.setattr(esios.Path, "home", lambda: tmp_path)
    with pytest.raises(esios.ErrorEsios, match="Falta el token"):
        esios.token()
