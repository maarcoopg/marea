"""Métricas de decisión (PROTOCOLO §0.8 y §0.14).

ahorro(X) = coste(C*) - coste(X), con C* = la mejor (más barata) de C y C2 en el periodo.
fracción capturada = ahorro(D) / ahorro(E). E es el oráculo del horizonte, no un techo
global. Siempre se publica junto a ahorro(D), nunca sola.
"""

from __future__ import annotations

import math


def comparador(costes: dict[str, float]) -> str:
    candidatas = [c for c in ("C", "C2") if c in costes]
    if not candidatas:
        raise ValueError("Hacen falta C y/o C2 para definir el comparador C*")
    return min(candidatas, key=lambda c: costes[c])


def resumen_metricas(costes: dict[str, float]) -> dict:
    ref = comparador(costes)
    ahorro = {k: costes[ref] - v for k, v in costes.items()}
    fraccion = None
    if "D" in ahorro and "E" in ahorro and not math.isclose(ahorro["E"], 0.0, abs_tol=1e-9):
        fraccion = ahorro["D"] / ahorro["E"]
    return {"comparador": ref, "ahorro": ahorro, "fraccion_D_sobre_E": fraccion}
