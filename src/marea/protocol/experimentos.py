"""Flujo de experimentos registrados en Desarrollo (exploratorio, PROTOCOLO §0.1, §0.2, §6).

1. ``marea exp new --hipotesis "..."``: registra la hipótesis ANTES de ejecutar (con commit).
2. ``marea exp run <id> --config <yaml>``: exige que el código y la configuración estén
   confirmados en el commit registrado (desde entonces solo puede cambiar ``registry/``),
   corre la línea D con los previsores de la configuración sobre todo Desarrollo en
   walk-forward (simulación continua), calcula métricas de nivel 1 (previsión) y nivel 2
   (EUR) y las guarda: Parquet en ``reports/experimentos/<id>/`` (fuera de git) y resumen
   en el registro encadenado. Regenera ``LEADERBOARD.md``. Cada ejecución cuenta en N.
3. ``marea exp promote <id>``: aplica la regla de ``marea.protocol.stats`` frente al campeón
   vigente y registra el resultado (nuevo campeón o rechazo con motivo).

Las líneas fijas (A, B, C, C2, E) no dependen del candidato: se calculan una vez y se
guardan en ``reports/lineas_fijas/<clave>/`` con clave = hash de banco, zonas, cliente,
rango, código de las líneas, datos de entrada y entorno numérico (se verifica al leer).

Cada ejecución guarda el manifiesto de datos (hash de toda serie leída), el origen del
almacén (``MAREA_DATOS``) y la huella del entorno (``requirements.lock``). Además:
``marea exp verify`` re-ejecuta un experimento puntuado con el código actual y compara
(no cuenta en N) y ``marea exp analisis`` corre oráculos parciales de diagnóstico.
Cliente HIPOTÉTICO y SIMULADO.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from marea.backtest.datos import COLUMNAS, FuenteDatos
from marea.banco import Banco, load_banco
from marea.config import REPORTS_DIR
from marea.data.loader import DataLoader, StoreBackend, exigir_sin_entrenamiento_vivo
from marea.errors import ProtocolError
from marea.forecast.base import Contexto, dia_local
from marea.forecast.combinado import PrevisorExperimento
from marea.lines.lineas import correr, correr_optimizador
from marea.lines.metricas import comparador
from marea.lines.previsores import PrevisorCompuesto, PrevisorPerfecto
from marea.optim.milp import ValorTerminal
from marea.protocol import gitutil, huella, provenance
from marea.protocol.registry import Registry
from marea.protocol.stats import REGLAS, ParametrosPromocion, regla_promocion, spa_hansen
from marea.protocol.zones import ZONES_PATH, Zones, file_hash, load_zones
from marea.timeutils import local_midnight_utc

LINEAS_FIJAS = ("A", "B", "C", "C2", "E")
PERIODOS = ("dev_a", "dev_b", "total")
AVISO = "Cliente HIPOTÉTICO y SIMULADO. Resultado exploratorio de Desarrollo (no confirmatorio)."


# --- configuración y código -------------------------------------------------------------


def cargar_config(path: Path) -> tuple[dict, str]:
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    cfg = yaml.safe_load(raw.decode("utf-8")) or {}
    return cfg, hashlib.sha256(raw).hexdigest()


def experimento(registry: Registry, exp_id: str) -> dict:
    for e in registry.experiments.entries():
        if e["tipo"] == "experimento" and e["datos"]["id"] == exp_id:
            return e
    raise ProtocolError(f"Experimento {exp_id} no registrado (usa `marea exp new`)")


def entradas(registry: Registry, tipo: str, exp_id: str | None = None) -> list[dict]:
    return [
        e
        for e in registry.experiments.entries()
        if e["tipo"] == tipo and (exp_id is None or e["datos"].get("id") == exp_id)
    ]


def comprobar_codigo(registry: Registry, entrada: dict, config: Path) -> str:
    """Código y configuración confirmados en el commit del registro; devuelve HEAD."""
    d = entrada["datos"]
    if d["estado"] != "ranking" or not d.get("commit"):
        raise ProtocolError(f"{d['id']} es un borrador: regístralo con el árbol git limpio")
    repo = registry.repo
    prefijo = registry._registry_prefix()
    if not gitutil.is_clean(repo, ignore_prefixes=prefijo):
        raise ProtocolError("Árbol git con cambios fuera de registry/: confirma antes de correr")
    cambios = [p for p in gitutil.changed_between(repo, d["commit"]) if not p.startswith(prefijo)]
    if cambios:
        raise ProtocolError(
            f"El código cambió desde el registro de {d['id']} ({d['commit'][:10]}): {cambios[:5]}"
        )
    comprobar_config(repo, d["commit"], config)
    return gitutil.head_commit(repo)


def comprobar_config(repo: Path, commit: str, config: Path) -> None:
    """Los bytes del YAML deben ser idénticos a los del commit registrado (sin exclusiones)."""
    try:
        rel = Path(config).resolve().relative_to(Path(repo).resolve()).as_posix()
    except ValueError as exc:
        raise ProtocolError(f"La configuración {config} está fuera del repositorio") from exc
    registrado = gitutil.file_bytes_at(repo, commit, rel)
    if registrado is None:
        raise ProtocolError(f"La configuración {rel} no existe en el commit {commit[:10]}")
    if Path(config).read_bytes() != registrado:
        raise ProtocolError(
            f"La configuración {rel} no coincide byte a byte con la del commit {commit[:10]}"
        )


# --- grabación de previsiones (nivel 1) ----------------------------------------------------


class Grabadora:
    """Envuelve un previsor y guarda lo que prevé para la ventana D, D+1 de cada decisión."""

    def __init__(self, previsor) -> None:
        self.previsor = previsor
        self.nombre = previsor.nombre
        self.ventanas: list[tuple[pd.Timestamp, pd.DataFrame]] = []

    def series(self, tau, inicio, fin):
        out = self.previsor.series(tau, inicio, fin)
        if inicio > tau:  # la ventana del plan (no el resto de D-1)
            self.ventanas.append((tau, out.copy()))
        return out

    def sesiones(self, tau, inicio, fin):
        return self.previsor.sesiones(tau, inicio, fin)

    def estado_observado(self, tau, foto):
        return self.previsor.estado_observado(tau, foto)


def tabla_nivel1(grab: Grabadora, fuente: FuenteDatos) -> pd.DataFrame:
    partes = []
    for tau, df in grab.ventanas:
        hoy = tau.tz_convert("Europe/Madrid").tz_localize(None).normalize()
        h = (dia_local(df.index) - hoy).dt.days.to_numpy()
        p = df.add_prefix("prev_").reset_index(names="ts_utc")
        p["tau"] = tau
        p["horizonte"] = h
        partes.append(p)
    prev = pd.concat(partes, ignore_index=True)
    ini, fin = prev["ts_utc"].min(), prev["ts_utc"].max() + pd.Timedelta("15min")
    real = fuente.reales(ini, fin)[list(COLUMNAS)].add_prefix("real_")
    return prev.join(real, on="ts_utc")


def metricas_nivel1(t: pd.DataFrame) -> dict:
    h1, h2 = t[t["horizonte"] == 1], t[t["horizonte"] == 2]
    e_p = (h2["prev_omie"] - h2["real_omie"]) * 1000.0
    e_fv = h1["prev_fv_kw"] - h1["real_fv_kw"]
    e_c = h1["prev_base_kw"] - h1["real_base_kw"]
    sum_fv = h1["real_fv_kw"].sum()
    return {
        "precio_d1_mae_eur_mwh": float(e_p.abs().mean()),
        "precio_d1_rmse_eur_mwh": float(np.sqrt((e_p**2).mean())),
        "fv_d_nmae": float(e_fv.abs().sum() / sum_fv),
        "fv_d_sesgo": float(e_fv.sum() / sum_fv),
        "consumo_d_mae_kw": float(e_c.abs().mean()),
        "consumo_d_nmae": float(e_c.abs().sum() / h1["real_base_kw"].sum()),
        "t_ext_d_mae_c": float((h1["prev_t_ext"] - h1["real_t_ext"]).abs().mean()),
    }


# --- nivel 2 ----------------------------------------------------------------------------


def periodo_de(dias: pd.Series, zones: Zones) -> pd.Series:
    a, b = zones.subzonas["dev_a"], zones.subzonas["dev_b"]
    d = pd.to_datetime(dias).dt.date
    return np.where((d >= a.inicio) & (d <= a.fin), "dev_a", np.where(d >= b.inicio, "dev_b", ""))


def metricas_nivel2(dias: pd.DataFrame, zones: Zones) -> dict:
    """``dias``: columnas ``dia`` y una por línea (coste EUR del día, sin liquidación final)."""
    per = periodo_de(dias["dia"], zones)
    out = {}
    for nombre in PERIODOS:
        sel = np.ones(len(dias), bool) if nombre == "total" else per == nombre
        sub = dias[sel]
        n = int(sel.sum())
        if n == 0:
            out[nombre] = {"dias": 0, "ahorro_D_eur": None, "ahorro_D_eur_dia": None}
            out[nombre] |= {"fraccion_D_sobre_E": None}
            continue
        costes = {c: float(sub[c].sum()) for c in dias.columns if c != "dia"}
        ref = comparador(costes)
        ahorro = {k: costes[ref] - v for k, v in costes.items()}
        frac = ahorro["D"] / ahorro["E"] if abs(ahorro.get("E", 0.0)) > 1e-9 else None
        out[nombre] = {
            "dias": n,
            "comparador": ref,
            "coste_eur": {k: round(v, 2) for k, v in costes.items()},
            "ahorro_D_eur": round(ahorro["D"], 2),
            "ahorro_D_eur_dia": round(ahorro["D"] / n, 3),
            "ahorro_E_eur": round(ahorro["E"], 2),
            "fraccion_D_sobre_E": None if frac is None else round(frac, 4),
        }
    return out


def huella_fijas(banco: Banco, fuente: FuenteDatos, desde: date, hasta: date, zonas_sha: str):
    """Todo lo que determina las líneas fijas: banco, zonas, rango, código, datos y entorno.

    Las sensibilidades no cambian el hash del banco: sus cambios y el escenario entran en la
    huella (solo si no son los de base, para no invalidar las cachés existentes).
    """
    extra = {}
    if banco.cambios:
        extra["cambios"] = json.dumps(banco.cambios, sort_keys=True)
    if banco.escenario != "base":
        extra["escenario"] = banco.escenario
    return extra | {
        "banco_sha256": banco.sha256,
        "zonas_sha256": zonas_sha,
        "cliente": banco.cliente.nombre,
        "rango": [str(desde), str(hasta)],
        "codigo_sha256": huella.hash_codigo(huella.CODIGO_LINEAS_FIJAS),
        "datos_sha256": fuente.huella_datos()["sha256"],
        "entorno_sha256": huella.entorno()["numerico_sha256"],
    }


def _clave_fijas(h: dict) -> str:
    base = "|".join(f"{k}={h[k]}" for k in sorted(h))
    return hashlib.sha256(base.encode()).hexdigest()[:16]


def lineas_fijas(
    banco: Banco,
    fuente: FuenteDatos,
    desde: date,
    hasta: date,
    *,
    carpeta: Path | None,
    zonas_sha: str,
) -> tuple[pd.DataFrame, dict]:
    """Costes diarios (columnas por línea) y totales de A, B, C, C2 y E (con caché).

    La clave de la caché incluye el hash del código de las líneas, de los datos de entrada y
    del entorno numérico; al leer la caché se comprueba el hash del Parquet guardado.
    """
    destino = None
    h = huella_fijas(banco, fuente, desde, hasta, zonas_sha)
    if carpeta is not None:
        destino = carpeta / _clave_fijas(h)
        if (destino / "dias.parquet").is_file():
            info = json.loads((destino / "resumen.json").read_text(encoding="utf-8"))
            if info.get("huella") != h:
                raise ProtocolError(f"Caché de líneas fijas {destino.name}: huella distinta")
            sha = provenance.file_sha256(destino / "dias.parquet")
            if sha != info.get("dias_sha256"):
                raise ProtocolError(f"Caché de líneas fijas {destino.name}: Parquet alterado")
            return pd.read_parquet(destino / "dias.parquet"), info
    t0 = time.perf_counter()
    cols, info = {}, {"segundos": {}, "coste_total_eur": {}}
    for linea in LINEAS_FIJAS:
        r = correr(linea, banco, fuente, desde, hasta)
        cols[linea] = r.dias.set_index("dia")["coste"]
        info["segundos"][linea] = round(r.segundos, 1)
        info["coste_total_eur"][linea] = round(r.coste.total, 2)
    dias = pd.DataFrame(cols).reset_index(names="dia")
    info |= {
        **h,
        "huella": h,
        "segundos_total": round(time.perf_counter() - t0, 1),
    }
    if destino is not None:
        destino.mkdir(parents=True, exist_ok=True)
        dias.to_parquet(destino / "dias.parquet", index=False)
        info["dias_sha256"] = provenance.file_sha256(destino / "dias.parquet")
        (destino / "resumen.json").write_text(
            json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return dias, info


# --- ejecución ----------------------------------------------------------------------------


def rango_desarrollo(zones: Zones) -> tuple[date, date]:
    dev = zones.zonas["desarrollo"]
    return dev.inicio, dev.fin


def _ejecutar(
    cfg: dict,
    nombre: str,
    *,
    zones: Zones,
    zones_path: Path,
    loader: DataLoader | None,
    banco: Banco | None,
    desde: date | None,
    hasta: date | None,
    informes: Path | None,
    salida: Path | None,
    repo: Path,
    series: dict | None,
    oraculo: tuple[str, ...] = (),
) -> dict:
    """Corre D (y las líneas fijas, con caché) sin tocar el registro.

    ``oraculo``: columnas que se toman de la verdad (oráculos parciales del diagnóstico).
    Toda lectura de datos pasa por un ``BackendRegistrado`` (manifiesto de datos).
    """
    d0, d1 = rango_desarrollo(zones)
    desde, hasta = desde or d0, hasta or d1
    if desde < d0 or hasta > d1:
        raise ProtocolError(f"Los experimentos corren solo en Desarrollo ({d0} a {d1})")
    banco = banco or load_banco(cfg.get("cliente", "mixto"))
    base = loader.backend if loader is not None else StoreBackend()
    registrado = huella.BackendRegistrado(base)
    loader = DataLoader(registrado, zones, cache=True)
    limite = zones.zonas["desarrollo"].end_utc
    ini, fin = local_midnight_utc(desde), local_midnight_utc(hasta + timedelta(days=1))
    fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, limite=limite, series=series)
    ctx = Contexto(
        banco,
        fuente,
        loader,
        zones,
        artefactos_dir=salida / "artefactos" if salida else None,
        repo=repo,
    )
    zonas_sha = file_hash(zones_path)
    t0 = time.perf_counter()
    fijas, info_fijas = lineas_fijas(
        banco,
        fuente,
        desde,
        hasta,
        carpeta=informes / "lineas_fijas" if informes is not None else None,
        zonas_sha=zonas_sha,
    )
    t_fijas = time.perf_counter() - t0
    previsor = PrevisorExperimento.desde_config(nombre, cfg, ctx)
    plan_prev = previsor
    if oraculo:
        perfecto = PrevisorPerfecto(fuente)
        plan_prev = PrevisorCompuesto(f"{nombre}+{'+'.join(oraculo)}", previsor, perfecto, oraculo)
    grab = Grabadora(plan_prev)
    t1 = time.perf_counter()
    vt = cfg.get("valor_terminal")
    valor_terminal = ValorTerminal(**vt) if vt else None
    res = correr_optimizador("D", banco, fuente, grab, desde, hasta, valor_terminal=valor_terminal)
    t_d = time.perf_counter() - t1
    dias = fijas.merge(
        res.dias.set_index("dia")["coste"].rename("D").reset_index(), on="dia", how="inner"
    )
    if len(dias) != len(fijas):
        raise ProtocolError("Los días de D no coinciden con los de las líneas fijas")
    n1 = tabla_nivel1(grab, fuente)
    manifiesto = registrado.manifiesto()
    resumen = {
        "nombre": cfg.get("nombre"),
        "rango": [str(desde), str(hasta)],
        "banco_sha256": banco.sha256,
        "zonas_sha256": zonas_sha,
        "nivel1": metricas_nivel1(n1),
        "nivel2": metricas_nivel2(dias, zones),
        "coste_total_D_con_liquidacion_eur": round(res.coste.total, 2),
        "respaldos": previsor.resumen_respaldos(),
        "artefactos": len(previsor.artefactos()),
        "segundos": {
            "lineas_fijas": round(t_fijas, 1),
            "lineas_fijas_cacheadas": info_fijas.get("segundos_total"),
            "D": round(t_d, 1),
        },
        "ve_incumplida_kwh": round(res.ve_incumplida_kwh, 3),
        "lineas_fijas_huella": info_fijas.get("huella"),
        "datos": {
            "manifiesto_sha256": manifiesto["sha256"],
            "series": manifiesto["series"],
            **huella.origen_datos(),
        },
        "entorno": huella.entorno(repo),
    }
    if oraculo:
        resumen["oraculo"] = list(oraculo)
    if salida is not None:
        salida.mkdir(parents=True, exist_ok=True)
        dias.to_parquet(salida / "dias.parquet", index=False)
        n1.to_parquet(salida / "nivel1.parquet", index=False)
        _json(salida / "artefactos.json", previsor.artefactos())
        _json(salida / "datos_manifiesto.json", manifiesto)
        resumen["dias_sha256"] = provenance.file_sha256(salida / "dias.parquet")
        resumen["informe"] = salida.relative_to(informes.parent).as_posix()
    return {"resumen": resumen, "dias": dias, "nivel1": n1, "previsor": previsor}


def _json(path: Path, obj) -> None:
    path.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )


def _comprobar_entorno(repo: Path) -> None:
    e = huella.entorno(repo)
    if not e["lock_coincide"]:
        raise ProtocolError(
            f"El entorno no coincide con {huella.LOCKFILE}: {list(e['lock_diferencias'])[:5]}"
        )


def correr_experimento(
    exp_id: str,
    config: Path,
    *,
    registry: Registry,
    zones: Zones | None = None,
    zones_path: Path = ZONES_PATH,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    informes: Path | None = REPORTS_DIR,
    comprobar_git: bool = True,
    series: dict | None = None,
) -> dict:
    exigir_sin_entrenamiento_vivo("exp run")
    zones = zones or load_zones(zones_path)
    entrada = experimento(registry, exp_id)
    if entradas(registry, "resultado", exp_id):
        raise ProtocolError(f"{exp_id} ya tiene resultado: un experimento se corre una vez")
    cfg, cfg_sha = cargar_config(config)
    commit = None
    if comprobar_git:
        commit = comprobar_codigo(registry, entrada, config)
        _comprobar_entorno(registry.repo)
    salida = informes / "experimentos" / exp_id if informes is not None else None
    out = _ejecutar(
        cfg,
        cfg.get("nombre", exp_id),
        zones=zones,
        zones_path=zones_path,
        loader=loader,
        banco=banco,
        desde=desde,
        hasta=hasta,
        informes=informes,
        salida=salida,
        repo=registry.repo,
        series=series,
    )
    resumen = {
        "id": exp_id,
        "commit": commit,
        "config": Path(config).name,
        "config_sha256": cfg_sha,
        **out["resumen"],
    }
    if salida is not None:
        _json(salida / "resumen.json", {"aviso": AVISO, **resumen})
    registry.experiments.append("resultado", resumen)
    registry.write_leaderboard()
    out["resumen"] = resumen
    return out


# --- verificación y análisis (no cuentan en N) --------------------------------------------

#: Tolerancia de la verificación: EUR por día (redondeo del solver y de coma flotante).
TOLERANCIA_EUR_DIA = 0.01


def comparar_dias(nuevo: pd.DataFrame, viejo: pd.DataFrame) -> dict:
    a, b = nuevo.set_index("dia"), viejo.set_index("dia")
    if not a.index.equals(b.index):
        return {"mismos_dias": False}
    cols = [c for c in b.columns if c in a.columns]
    dif = {c: float((a[c] - b[c]).abs().max()) for c in cols}
    return {"mismos_dias": True, "max_dif_eur_dia": dif, "columnas": cols}


def comparar_registrado(nuevo: pd.DataFrame, previo: dict) -> dict:
    """Sin el Parquet original: diferencia de coste medio diario por línea frente al registro."""
    tot = previo["nivel2"]["total"]
    n = tot["dias"]
    if len(nuevo) != n:
        return {"mismos_dias": False, "sin_original": True}
    cols = [c for c in tot["coste_eur"] if c in nuevo.columns]
    dif = {c: abs(float(nuevo[c].sum()) - tot["coste_eur"][c]) / n for c in cols}
    return {"mismos_dias": True, "max_dif_eur_dia": dif, "columnas": cols, "sin_original": True}


def verificar_experimento(
    exp_id: str,
    config: Path,
    *,
    registry: Registry,
    raiz: Path,
    zones: Zones | None = None,
    zones_path: Path = ZONES_PATH,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    informes: Path | None = REPORTS_DIR,
    comprobar_git: bool = True,
    series: dict | None = None,
    restaurar: bool = False,
) -> dict:
    """Re-ejecuta un experimento ya puntuado con el código ACTUAL y compara sus cifras.

    No crea resultado ni cuenta en N: registra una entrada ``verificacion``. La
    configuración debe ser byte a byte la del commit con el que se registró.

    ``restaurar``: si faltan los artefactos del experimento (``reports/`` está fuera de git),
    compara con lo registrado (hash de ``dias.parquet`` y costes de nivel 2) y, solo si el
    Parquet nuevo es idéntico byte a byte al registrado, copia la re-ejecución a la carpeta
    del experimento (con su ``resumen.json`` registrado).
    """
    zones = zones or load_zones(zones_path)
    entrada = experimento(registry, exp_id)
    previo = _resultado(registry, exp_id)
    cfg, cfg_sha = cargar_config(config)
    if cfg_sha != previo["config_sha256"]:
        raise ProtocolError(f"{exp_id}: la configuración no es la del resultado registrado")
    commit = None
    if comprobar_git:
        if not gitutil.is_clean(registry.repo, ignore_prefixes=registry._registry_prefix()):
            raise ProtocolError("Árbol git con cambios fuera de registry/: confirma antes")
        comprobar_config(registry.repo, entrada["datos"]["commit"], config)
        _comprobar_entorno(registry.repo)
        commit = gitutil.head_commit(registry.repo)
    salida = informes / "verificacion" / exp_id if informes is not None else None
    out = _ejecutar(
        cfg,
        cfg.get("nombre", exp_id),
        zones=zones,
        zones_path=zones_path,
        loader=loader,
        banco=banco,
        desde=desde,
        hasta=hasta,
        informes=informes,
        salida=salida,
        repo=registry.repo,
        series=series,
    )
    r = out["resumen"]
    original = raiz / previo["informe"] / "dias.parquet"
    falta = not original.is_file()
    if falta and not restaurar:
        raise ProtocolError(f"Falta {original}: usa --restaurar para regenerarlo")
    if falta:
        cmp = comparar_registrado(out["dias"], previo)
    else:
        cmp = comparar_dias(out["dias"], _dias(registry, exp_id, raiz).reset_index())
    n1_dif = {
        k: abs(r["nivel1"][k] - previo["nivel1"][k]) for k in previo["nivel1"] if k in r["nivel1"]
    }
    coincide = cmp.get("mismos_dias", False) and all(
        v <= TOLERANCIA_EUR_DIA for v in cmp["max_dif_eur_dia"].values()
    )
    datos = {
        "id": exp_id,
        "commit": commit,
        "commit_registrado": entrada["datos"]["commit"],
        "coincide": bool(coincide),
        "tolerancia_eur_dia": TOLERANCIA_EUR_DIA,
        **cmp,
        "nivel1_dif_abs": n1_dif,
        "ahorro_D_eur_dia": {
            p: [previo["nivel2"][p]["ahorro_D_eur_dia"], r["nivel2"][p]["ahorro_D_eur_dia"]]
            for p in PERIODOS
        },
        "fraccion_D_sobre_E": [
            previo["nivel2"]["total"]["fraccion_D_sobre_E"],
            r["nivel2"]["total"]["fraccion_D_sobre_E"],
        ],
        "datos_manifiesto_sha256": r["datos"]["manifiesto_sha256"],
        "entorno_lock_sha256": r["entorno"]["lock_sha256"],
        "informe": r.get("informe"),
    }
    if falta:
        nuevo_sha = r.get("dias_sha256")
        datos["dias_sha256_coincide"] = nuevo_sha == previo.get("dias_sha256")
        datos["coincide"] = bool(coincide and datos["dias_sha256_coincide"])
        datos["restaurado"] = False
        if datos["coincide"] and salida is not None:
            destino = raiz / previo["informe"]
            shutil.copytree(salida, destino, dirs_exist_ok=True)
            _json(destino / "resumen.json", {"aviso": AVISO, **previo})
            datos["restaurado"] = provenance.file_sha256(destino / "dias.parquet") == nuevo_sha
    if salida is not None:
        _json(salida / "verificacion.json", {"aviso": AVISO, **datos, "resumen": r})
    registry.experiments.append("verificacion", datos)
    registry.write_leaderboard()
    return {"verificacion": datos, **out}


ORACULOS = {
    "fv": ("fv_kw",),
    "precio": ("omie",),
    "consumo": ("base_kw",),
    "series": ("omie", "fv_kw", "base_kw", "t_ext"),
}


def analisis_oraculo(
    nombre: str,
    config: Path,
    variante: str,
    *,
    registry: Registry,
    zones: Zones | None = None,
    zones_path: Path = ZONES_PATH,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    informes: Path | None = REPORTS_DIR,
    comprobar_git: bool = True,
    series: dict | None = None,
) -> dict:
    """Diagnóstico (no es candidato): D con la configuración y la columna ``variante`` perfecta.

    Sirve para descomponer el hueco campeón -> E. Registra una entrada ``analisis``.
    """
    if variante not in ORACULOS:
        raise ProtocolError(f"Variante {variante!r} desconocida: {list(ORACULOS)}")
    zones = zones or load_zones(zones_path)
    cfg, cfg_sha = cargar_config(config)
    commit = None
    if comprobar_git:
        if not gitutil.is_clean(registry.repo, ignore_prefixes=registry._registry_prefix()):
            raise ProtocolError("Árbol git con cambios fuera de registry/: confirma antes")
        commit = gitutil.head_commit(registry.repo)
        comprobar_config(registry.repo, commit, config)
    salida = informes / "analisis" / nombre / variante if informes is not None else None
    out = _ejecutar(
        cfg,
        f"{cfg.get('nombre', nombre)}+{variante}",
        zones=zones,
        zones_path=zones_path,
        loader=loader,
        banco=banco,
        desde=desde,
        hasta=hasta,
        informes=informes,
        salida=salida,
        repo=registry.repo,
        series=series,
        oraculo=ORACULOS[variante],
    )
    r = out["resumen"]
    datos = {
        "analisis": nombre,
        "variante": variante,
        "commit": commit,
        "config": Path(config).name,
        "config_sha256": cfg_sha,
        "oraculo": list(ORACULOS[variante]),
        "nivel2": r["nivel2"],
        "nivel1": r["nivel1"],
        "datos_manifiesto_sha256": r["datos"]["manifiesto_sha256"],
        "informe": r.get("informe"),
    }
    if salida is not None:
        _json(salida / "resumen.json", {"aviso": AVISO, **datos, "resumen": r})
    registry.experiments.append("analisis", datos)
    registry.write_leaderboard()
    return {"analisis": datos, **out}


# --- promoción ----------------------------------------------------------------------------


def campeon(registry: Registry) -> str | None:
    c = entradas(registry, "campeon")
    return c[-1]["datos"]["id"] if c else None


def _resultado(registry: Registry, exp_id: str) -> dict:
    r = entradas(registry, "resultado", exp_id)
    if not r:
        raise ProtocolError(f"{exp_id} no tiene resultado (usa `marea exp run`)")
    return r[-1]["datos"]


def _dias(registry: Registry, exp_id: str, raiz: Path) -> pd.DataFrame:
    r = _resultado(registry, exp_id)
    path = raiz / r["informe"] / "dias.parquet"
    if not path.is_file():
        raise ProtocolError(f"Falta {path}: no se puede promover sin los costes diarios")
    if provenance.file_sha256(path) != r["dias_sha256"]:
        raise ProtocolError(f"{path} no coincide con el hash registrado")
    return pd.read_parquet(path).set_index("dia")


def version_regla(registry: Registry, exp_id: str) -> str:
    """Versión de la regla vigente cuando se registró ``exp_id`` (v1 si no hubo cambios)."""
    n = experimento(registry, exp_id)["n"]
    cambios = [e for e in cambios_regla(registry) if e["n"] < n]
    return cambios[-1]["datos"]["version_regla"] if cambios else "v1"


def cambios_regla(registry: Registry) -> list[dict]:
    """Entradas ``cambio_protocolo`` que cambian la regla de PROMOCIÓN (otras, como los
    permisos del vivo, no llevan ``version_regla`` y no la afectan)."""
    return [
        e
        for e in registry.experiments.entries()
        if e["tipo"] == "cambio_protocolo" and "version_regla" in e["datos"]
    ]


def registrar_cambio_regla(
    registry: Registry, version: str, *, motivo: str, aprobado_por: str
) -> dict:
    """Entrada ``cambio_protocolo``: la regla ``version`` rige para lo registrado después."""
    if version not in REGLAS:
        raise ProtocolError(f"Versión de regla desconocida {version!r}: {list(REGLAS)}")
    if not motivo.strip() or not aprobado_por.strip():
        raise ProtocolError("El cambio de regla necesita motivo y quién lo aprueba")
    vigente = cambios_regla(registry)
    actual = vigente[-1]["datos"]["version_regla"] if vigente else "v1"
    if version == actual:
        raise ProtocolError(f"La regla {version} ya está vigente")
    datos = {
        "version_regla": version,
        "version_anterior": actual,
        "parametros": REGLAS[version].como_dict(),
        "motivo": motivo.strip(),
        "aprobado_por": aprobado_por.strip(),
        "aplica_a": "experimentos registrados después de esta entrada; los anteriores "
        "conservan su veredicto",
        "n_global_al_cambiar": registry.n_global(),
    }
    entry = registry.experiments.append("cambio_protocolo", datos)
    registry.write_leaderboard()
    return entry


def promover(
    exp_id: str,
    *,
    registry: Registry,
    raiz: Path,
    zones: Zones | None = None,
    parametros: ParametrosPromocion | None = None,
) -> dict:
    zones = zones or load_zones()
    p = parametros or REGLAS[version_regla(registry, exp_id)]
    if entradas(registry, "promocion", exp_id):
        raise ProtocolError(f"{exp_id} ya pasó por la regla de promoción")
    cand = _resultado(registry, exp_id)
    actual = campeon(registry)
    if actual is None:
        datos = {
            "id": exp_id,
            "campeon_anterior": None,
            "aceptada": True,
            "motivos": ["campeón inicial (D con previsores triviales)"],
        }
        entry = registry.experiments.append("promocion", datos)
        registry.experiments.append("campeon", {"id": exp_id, "desde_promocion": entry["hash"]})
        registry.write_leaderboard()
        return datos
    camp = _resultado(registry, actual)
    dc, dk = _dias(registry, exp_id, raiz), _dias(registry, actual, raiz)
    if not dc.index.equals(dk.index):
        raise ProtocolError("Candidato y campeón no tienen los mismos días")
    d = (dk["D"] - dc["D"]).to_numpy()
    per = periodo_de(pd.Series(dc.index), zones)
    total = metricas_nivel2(dk.reset_index(), zones)["total"]
    regla = regla_promocion(
        d,
        per == "dev_a",
        per == "dev_b",
        ahorro_campeon_dia=total["ahorro_D_eur_dia"],
        sesgo_fv_candidato=cand["nivel1"]["fv_d_sesgo"],
        sesgo_fv_campeon=camp["nivel1"]["fv_d_sesgo"],
        p=p,
    )
    familia = [
        e["datos"]["id"] for e in entradas(registry, "resultado") if e["datos"]["id"] != actual
    ]
    mat = np.column_stack([(dk["D"] - _dias(registry, k, raiz)["D"]).to_numpy() for k in familia])
    spa = spa_hansen(mat, remuestreos=p.remuestreos, semilla=p.semilla)
    datos = {
        "id": exp_id,
        "campeon_anterior": actual,
        "version_regla": p.version,
        **regla,
        "spa_descriptivo": {**spa, "familia": familia},
        "n_global": registry.n_global(),
    }
    entry = registry.experiments.append("promocion", datos)
    if regla["aceptada"]:
        registry.experiments.append("campeon", {"id": exp_id, "desde_promocion": entry["hash"]})
    registry.write_leaderboard()
    return datos
