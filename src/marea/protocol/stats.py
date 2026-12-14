"""Regla de promoción de campeón en Desarrollo (PROTOCOLO §0.2 y §6). Exploratoria.

Entrada: diferencia diaria emparejada ``d_t = coste(campeón)_t - coste(candidato)_t`` en EUR
(positiva = el candidato ahorra). El candidato se promueve solo si se cumple TODO:

1. Bootstrap por bloques circulares de 7 y de 14 días (remuestreo conjunto: los mismos
   índices para todas las series que se remuestrean juntas): el límite inferior del
   intervalo al 95 % de la media de ``d`` es > 0 con AMBOS tamaños de bloque.
2. Media de ``d`` > 0 en Dev-A y en Dev-B por separado.
3. Efecto mínimo: media de ``d`` > max(1 % del ahorro medio diario del campeón frente a C*,
   suelo absoluto) (parametrizable). Suelo: 0,5 EUR/día en la regla v1; sin suelo en la v2.

Versiones de la regla (``REGLAS``): cada candidato se evalúa con la versión vigente cuando
se REGISTRÓ (entrada ``cambio_protocolo`` del registro anterior a su ``experimento``).
- v1 (Fase 3): suelo de 0,5 EUR/día.
- v2 (15/12/2026, aprobada por Marco): sin suelo, solo el 1 % del ahorro del campeón. Motivo:
  los oráculos parciales mostraron que una sola mejora de previsión libera como mucho
  ~0,7 EUR/día, así que 0,5 EUR/día era casi inalcanzable.
4. Guarda de calibración FV: |sesgo FV del candidato| <= |sesgo del campeón| + margen.

SPA de Hansen (2005) sobre la familia de candidatos frente al campeón: se calcula y se
publica como DESCRIPTIVO (no es puerta). N siempre visible en el registro.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np


@dataclass(frozen=True)
class ParametrosPromocion:
    bloques: tuple[int, ...] = (7, 14)
    remuestreos: int = 2000
    alfa: float = 0.05
    efecto_relativo: float = 0.01
    efecto_absoluto_eur_dia: float = 0.5
    margen_sesgo_fv: float = 0.02
    semilla: int = 20261214
    version: str = "v1"

    def como_dict(self) -> dict:
        return {**asdict(self), "bloques": list(self.bloques)}


REGLAS: dict[str, ParametrosPromocion] = {
    "v1": ParametrosPromocion(),
    "v2": ParametrosPromocion(efecto_absoluto_eur_dia=0.0, version="v2"),
}


def indices_bloques(n: int, bloque: int, rng: np.random.Generator) -> np.ndarray:
    """Índices de un remuestreo por bloques circulares (longitud ``n``)."""
    k = -(-n // bloque)
    inicios = rng.integers(0, n, size=k)
    return ((inicios[:, None] + np.arange(bloque)[None, :]) % n).ravel()[:n]


def bootstrap_medias(x: np.ndarray, bloque: int, remuestreos: int, semilla: int) -> np.ndarray:
    """Medias remuestreadas (B, k) de las columnas de ``x`` (n, k) con índices comunes."""
    x = np.asarray(x, dtype=float)
    if x.ndim == 1:
        x = x[:, None]
    rng = np.random.default_rng(semilla)
    out = np.empty((remuestreos, x.shape[1]))
    for b in range(remuestreos):
        out[b] = x[indices_bloques(len(x), bloque, rng)].mean(axis=0)
    return out


def limite_inferior(d: np.ndarray, bloque: int, p: ParametrosPromocion) -> float:
    medias = bootstrap_medias(d, bloque, p.remuestreos, p.semilla + bloque)[:, 0]
    return float(np.quantile(medias, p.alfa / 2))


def intervalo(d: np.ndarray, bloque: int, p: ParametrosPromocion) -> tuple[float, float]:
    """IC (1 - alfa) de la media de ``d``: los mismos remuestreos que ``limite_inferior``."""
    medias = bootstrap_medias(d, bloque, p.remuestreos, p.semilla + bloque)[:, 0]
    lo, hi = np.quantile(medias, [p.alfa / 2, 1 - p.alfa / 2])
    return float(lo), float(hi)


def regla_promocion(
    d: np.ndarray,
    en_a: np.ndarray,
    en_b: np.ndarray,
    *,
    ahorro_campeon_dia: float,
    sesgo_fv_candidato: float | None,
    sesgo_fv_campeon: float | None,
    p: ParametrosPromocion | None = None,
) -> dict:
    """Aplica la regla. ``en_a``/``en_b``: máscaras booleanas de Dev-A y Dev-B."""
    p = p or ParametrosPromocion()
    d = np.asarray(d, dtype=float)
    en_a, en_b = np.asarray(en_a, bool), np.asarray(en_b, bool)
    if len(d) == 0 or not np.isfinite(d).all():
        raise ValueError("Diferencias diarias vacías o con NaN")
    motivos = []
    li = {b: limite_inferior(d, b, p) for b in p.bloques}
    for b, v in li.items():
        if not v > 0:
            motivos.append(f"IC95 bloque {b} d: límite inferior {v:.3f} <= 0")
    media_a = float(d[en_a].mean()) if en_a.any() else float("nan")
    media_b = float(d[en_b].mean()) if en_b.any() else float("nan")
    if not media_a > 0:
        motivos.append(f"mejora media en Dev-A {media_a:.3f} <= 0")
    if not media_b > 0:
        motivos.append(f"mejora media en Dev-B {media_b:.3f} <= 0")
    umbral = max(p.efecto_relativo * ahorro_campeon_dia, p.efecto_absoluto_eur_dia)
    media = float(d.mean())
    if not media > umbral:
        motivos.append(f"efecto {media:.3f} EUR/día <= mínimo {umbral:.3f}")
    if sesgo_fv_candidato is not None and sesgo_fv_campeon is not None:
        tope = abs(sesgo_fv_campeon) + p.margen_sesgo_fv
        if abs(sesgo_fv_candidato) > tope:
            motivos.append(f"sesgo FV {sesgo_fv_candidato:+.3f} peor que {tope:.3f} permitido")
    return {
        "aceptada": not motivos,
        "motivos": motivos,
        "media_eur_dia": media,
        "media_dev_a": media_a,
        "media_dev_b": media_b,
        "limite_inferior": {str(b): v for b, v in li.items()},
        "umbral_eur_dia": umbral,
        "dias": len(d),
        "parametros": p.como_dict(),
    }


def indices_estacionario(n: int, media_bloque: float, rng: np.random.Generator) -> np.ndarray:
    """Bootstrap estacionario de Politis-Romano (bloques de longitud geométrica)."""
    idx = np.empty(n, dtype=int)
    idx[0] = rng.integers(n)
    nuevo = rng.random(n) < 1.0 / media_bloque
    saltos = rng.integers(0, n, size=n)
    for t in range(1, n):
        idx[t] = saltos[t] if nuevo[t] else (idx[t - 1] + 1) % n
    return idx


def spa_hansen(
    dif: np.ndarray, *, media_bloque: float = 7.0, remuestreos: int = 2000, semilla: int = 0
) -> dict:
    """Test SPA (Hansen 2005, versión consistente) de H0: ningún candidato mejora al campeón.

    ``dif`` (n, k): ``coste(campeón) - coste(candidato k)`` por día (positivo = mejor).
    Devuelve el estadístico y el p-valor (pequeño = algún candidato es superior).
    """
    x = np.asarray(dif, dtype=float)
    if x.ndim == 1:
        x = x[:, None]
    n, k = x.shape
    rng = np.random.default_rng(semilla)
    media = x.mean(axis=0)
    boot = np.empty((remuestreos, k))
    for b in range(remuestreos):
        boot[b] = x[indices_estacionario(n, media_bloque, rng)].mean(axis=0)
    omega = np.sqrt(n) * boot.std(axis=0, ddof=0)
    # Columnas sin dispersión (d constante): no hay incertidumbre, cuenta el signo de la
    # media. Positiva -> mejora segura (estadístico +inf); nula o negativa -> no aporta.
    plana = (np.ptp(x, axis=0) == 0) | ~(omega > 0)
    seguro = plana & (media > 0)
    om = np.where(plana, 1.0, omega)
    t_cols = np.where(plana, np.where(seguro, np.inf, -np.inf), np.sqrt(n) * media / om)
    t_obs = max(float(np.max(t_cols)), 0.0)
    umbral = -np.sqrt(2 * np.log(np.log(n))) if n > 15 else -np.inf
    g = np.where(t_cols >= umbral, media, 0.0)
    z = np.sqrt(n) * (boot - g) / om  # centrado: media 0 salvo los muy negativos
    z[:, plana] = 0.0  # sin variación remuestreada
    t_boot = np.maximum(z.max(axis=1), 0.0)
    excedencias = int(np.sum(t_boot >= t_obs))
    return {
        "estadistico": t_obs,
        "p_valor": excedencias / remuestreos,
        "excedencias": excedencias,
        "remuestreos": remuestreos,
        "p_texto": p_texto(excedencias, remuestreos),
        "columnas_sin_dispersion": int(plana.sum()),
        "candidatos": k,
        "dias": n,
        "media_bloque": media_bloque,
    }


def p_texto(excedencias: int, remuestreos: int) -> str:
    """p-valor bootstrap con su resolución: nunca "0.000", sino "p < 1/B"."""
    if excedencias == 0:
        return f"p < 1/{remuestreos} (0/{remuestreos} excedencias)"
    return f"p = {excedencias}/{remuestreos} = {excedencias / remuestreos:.4f}"
