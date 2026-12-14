"""Valor terminal del planificador: media (por defecto) y cuantil."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from marea.optim.milp import ValorTerminal


def test_media_por_defecto_y_cuantil():
    ent = SimpleNamespace(p_compra=np.r_[np.full(96, 9.0), np.arange(96, dtype=float)])
    assert ValorTerminal().precio(ent) == pytest.approx(47.5)  # solo el último día
    assert ValorTerminal(modo="cuantil", q=0.75).precio(ent) == pytest.approx(
        np.quantile(np.arange(96), 0.75)
    )
    assert ValorTerminal(modo="cuantil", q=0.5, factor=0.5).precio(ent) == pytest.approx(23.75)


def test_parametros_invalidos():
    with pytest.raises(ValueError):
        ValorTerminal(modo="maximo")
    with pytest.raises(ValueError):
        ValorTerminal(modo="cuantil", q=1.5)
