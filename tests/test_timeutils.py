from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from marea.errors import NaiveTimestampError
from marea.timeutils import day_bounds_utc, quarter_hours_utc, to_utc, utc_index


@pytest.mark.parametrize(
    ("dia", "cuartos"),
    [
        (date(2024, 3, 31), 92),  # cambio a horario de verano: día de 23 h
        (date(2024, 10, 27), 100),  # vuelta a horario de invierno: día de 25 h
        (date(2025, 3, 30), 92),
        (date(2025, 10, 26), 100),
        (date(2024, 6, 1), 96),
    ],
)
def test_cuartos_de_hora_en_dias_de_cambio_horario(dia, cuartos):
    idx = quarter_hours_utc(dia)
    assert len(idx) == cuartos
    start, end = day_bounds_utc(dia)
    assert (end - start) == pd.Timedelta(minutes=15 * cuartos)
    assert idx[0] == start and idx.tz is not None


def test_fecha_y_cadena_de_fecha_son_medianoche_local():
    esperado = pd.Timestamp("2025-12-31 23:00", tz="UTC")
    assert to_utc(date(2026, 1, 1)) == esperado
    assert to_utc("2026-01-01") == esperado
    assert to_utc(" 2026-01-01 ") == esperado


def test_instantes_con_zona_se_convierten_a_utc():
    madrid = datetime(2026, 1, 1, 0, 30, tzinfo=ZoneInfo("Europe/Madrid"))
    assert to_utc(madrid) == pd.Timestamp("2025-12-31 23:30", tz="UTC")
    assert to_utc("2026-01-01T00:30+01:00") == pd.Timestamp("2025-12-31 23:30", tz="UTC")
    assert to_utc("2025-12-31T23:30Z") == pd.Timestamp("2025-12-31 23:30", tz="UTC")


@pytest.mark.parametrize(
    "valor",
    [
        datetime(2026, 1, 1),
        pd.Timestamp("2026-01-01 00:00"),
        "2026-01-01 00:00",
        "2026-01-01T12:00:00",
        np.datetime64("2026-01-01T00:00"),
    ],
)
def test_instantes_ingenuos_se_rechazan(valor):
    with pytest.raises(NaiveTimestampError):
        to_utc(valor)


def test_tipos_no_admitidos():
    with pytest.raises(TypeError):
        to_utc(20260101)
    with pytest.raises(ValueError):
        to_utc(pd.NaT)


def test_indice_ingenuo_se_rechaza():
    with pytest.raises(NaiveTimestampError):
        utc_index(pd.date_range("2025-01-01", periods=3, freq="h"))
