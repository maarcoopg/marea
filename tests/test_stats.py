"""Regla de promoción y SPA con casos sintéticos de resultado conocido."""

from __future__ import annotations

import numpy as np

from marea.protocol.stats import (
    ParametrosPromocion,
    bootstrap_medias,
    indices_bloques,
    regla_promocion,
    spa_hansen,
)

P = ParametrosPromocion(remuestreos=500)
N = 400
A = np.arange(N) < 200
B = ~A


def _ar1(n, phi, sigma, rng):
    x = np.empty(n)
    x[0] = rng.normal(0, sigma)
    for t in range(1, n):
        x[t] = phi * x[t - 1] + rng.normal(0, sigma)
    return x


def regla(d, **kw):
    base = {"ahorro_campeon_dia": 10.0, "sesgo_fv_candidato": 0.0, "sesgo_fv_campeon": 0.0}
    return regla_promocion(d, A, B, p=P, **(base | kw))


def test_mejora_clara_se_promueve():
    rng = np.random.default_rng(1)
    r = regla(2.0 + _ar1(N, 0.5, 1.0, rng))
    assert r["aceptada"], r["motivos"]
    assert all(v > 0 for v in r["limite_inferior"].values())


def test_ruido_sin_mejora_se_rechaza():
    rng = np.random.default_rng(2)
    r = regla(_ar1(N, 0.5, 1.0, rng))
    assert not r["aceptada"]
    assert any("límite inferior" in m for m in r["motivos"])


def test_efecto_minimo():
    rng = np.random.default_rng(3)
    # Significativa pero de 0,3 EUR/día: por debajo de 0,5 EUR/día.
    r = regla(0.3 + 0.05 * rng.standard_normal(N))
    assert all(v > 0 for v in r["limite_inferior"].values())
    assert not r["aceptada"] and any("efecto" in m for m in r["motivos"])
    # Con un campeón que ahorra 100 EUR/día, el mínimo es 1 EUR/día.
    r = regla(0.8 + 0.05 * rng.standard_normal(N), ahorro_campeon_dia=100.0)
    assert r["umbral_eur_dia"] == 1.0 and not r["aceptada"]
    # Ahorro del campeón negativo: manda el mínimo absoluto.
    assert regla(np.full(N, 2.0), ahorro_campeon_dia=-50.0)["umbral_eur_dia"] == 0.5


def test_debe_mejorar_en_dev_a_y_dev_b():
    d = np.where(A, 5.0, -0.5) + 0.01 * np.random.default_rng(4).standard_normal(N)
    r = regla(d)
    assert not r["aceptada"]
    assert any("Dev-B" in m for m in r["motivos"])


def test_guarda_de_sesgo_fv():
    r = regla(np.full(N, 3.0), sesgo_fv_candidato=0.10, sesgo_fv_campeon=0.05)
    assert not r["aceptada"] and any("sesgo FV" in m for m in r["motivos"])
    assert regla(np.full(N, 3.0), sesgo_fv_candidato=-0.06, sesgo_fv_campeon=0.05)["aceptada"]


def test_bloques_mas_largos_dan_intervalos_mas_anchos_con_autocorrelacion():
    rng = np.random.default_rng(5)
    d = _ar1(2000, 0.9, 1.0, rng)
    ancho = {}
    for b in (1, 14):
        m = bootstrap_medias(d, b, 400, 0)[:, 0]
        ancho[b] = np.quantile(m, 0.975) - np.quantile(m, 0.025)
    assert ancho[14] > 2 * ancho[1]


def test_remuestreo_conjunto():
    x = np.random.default_rng(6).standard_normal((100, 1))
    m = bootstrap_medias(np.hstack([x, x, 2 * x]), 7, 50, 0)
    np.testing.assert_allclose(m[:, 0], m[:, 1])
    np.testing.assert_allclose(m[:, 2], 2 * m[:, 0])
    idx = indices_bloques(100, 7, np.random.default_rng(0))
    assert len(idx) == 100 and idx.min() >= 0 and idx.max() < 100


def test_spa():
    rng = np.random.default_rng(7)
    nulos = rng.standard_normal((N, 5))
    assert spa_hansen(nulos - 0.2, remuestreos=500)["p_valor"] > 0.2
    bueno = np.column_stack([nulos[:, :4], 0.5 + rng.standard_normal(N)])
    assert spa_hansen(bueno, remuestreos=500)["p_valor"] < 0.05


def test_spa_publica_excedencias_y_resolucion():
    rng = np.random.default_rng(3)
    bueno = 2.0 + 0.1 * rng.standard_normal((N, 1))
    r = spa_hansen(bueno, remuestreos=400)
    assert r["excedencias"] == 0 and r["remuestreos"] == 400
    assert r["p_texto"].startswith("p < 1/400")
    nulo = spa_hansen(rng.standard_normal((N, 2)) - 0.1, remuestreos=400)
    assert nulo["p_texto"] == f"p = {nulo['excedencias']}/400 = {nulo['p_valor']:.4f}"


def test_spa_columnas_sin_dispersion_segun_el_signo():
    rng = np.random.default_rng(5)
    ruido = rng.standard_normal((N, 1)) - 0.3
    # Constante positiva: mejora segura (p mínimo), aunque el resto sea ruido.
    r = spa_hansen(np.column_stack([ruido, np.full(N, 0.4)]), remuestreos=300)
    assert r["columnas_sin_dispersion"] == 1 and r["excedencias"] == 0
    assert r["estadistico"] == np.inf
    # Constante negativa o nula: no aporta nada (igual que sin esa columna).
    for c in (-0.4, 0.0):
        con = spa_hansen(np.column_stack([ruido, np.full(N, c)]), remuestreos=300)
        sin = spa_hansen(ruido, remuestreos=300)
        assert con["estadistico"] == sin["estadistico"]
        assert con["p_valor"] == sin["p_valor"]
