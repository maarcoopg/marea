"""Exporta los JSON estáticos de la web pública (``web/public/data``).

Solo lee resultados de Desarrollo ya calculados (``reports/`` y ``registry/``) y, para los
días de ejemplo, re-simula unos pocos días de Desarrollo (nunca la caja) con la
configuración del campeón y las líneas fijas C y C2. Cliente HIPOTÉTICO y SIMULADO.

Archivos que escribe:

- ``escalones.json``: coste A, B, C, C2, D (campeón) y E por periodo (Dev-A, Dev-B, total).
- ``laboratorio.json``: experimentos, resultados, promociones, verificaciones, análisis y
  cualquier otra entrada del registro (p. ej. cambios de regla) tal cual, con N global.
- ``dias.json`` + ``dias/<fecha>.json``: días de ejemplo cuarto a cuarto (D y C*).
- ``sensibilidades.json``: contrato de las sensibilidades del banco; los puntos sin
  calcular van con ``null`` (la web los marca como pendientes).
- ``vivo-ensayo/{vivo,resultados,sellos}.json``: ensayo del formato de ``web-data/`` del
  vivo con días de Desarrollo (marcado ``ensayo``); la web lo usa hasta el 04/01/2027.

Uso: ``python -m marea.web_export --salida web/public/data``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from marea.config import PROJECT_ROOT, REPORTS_DIR, TZ_LOCAL

AVISO_DEV = (
    "Cliente HIPOTÉTICO y SIMULADO. Resultado exploratorio de Desarrollo (no confirmatorio). "
    "EUR sin impuestos ni término de potencia."
)
REGISTRO = PROJECT_ROOT / "registry" / "experiments.jsonl"
SENSIBILIDADES = PROJECT_ROOT / "src" / "marea" / "banco" / "v1" / "sensibilidades.yaml"
DIAS_EJEMPLO = {
    "2024-08-03": "Verano, sábado de mucho sol",
    "2025-04-15": "Primavera, laborable",
    "2025-12-19": "Invierno, laborable",
    "2024-12-29": "Invierno, domingo festivo: D pierde frente a C*",
}
ARRANQUE_DIAS = 7  # días previos simulados para que el estado (SoC, frío) no parta de cero


def _json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _registro() -> list[dict]:
    return [json.loads(x) for x in REGISTRO.read_text(encoding="utf-8").splitlines() if x]


def _r(x, n=3):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return None
    return round(float(x), n)


# --- laboratorio y escalones -------------------------------------------------------------


def laboratorio(reg: list[dict]) -> dict:
    exps: dict[str, dict] = {}
    otros, campeones = [], []
    sens = 0
    for e in reg:
        d, tipo = e["datos"], e["tipo"]
        base = {"n": e["n"], "ts_utc": e["ts_utc"], "hash": e["hash"]}
        if tipo == "experimento":
            exps[d["id"]] = {
                "id": d["id"],
                "registrado_utc": e["ts_utc"],
                "commit": d["commit"],
                "estado": d["estado"],
                "hipotesis": d["hipotesis"],
                "n_global": d["n_global"],
            }
        elif tipo == "resultado":
            n2 = d["nivel2"]
            exps.setdefault(d["id"], {"id": d["id"]})["resultado"] = {
                "nombre": d["nombre"],
                "rango": d["rango"],
                "ahorro_dev_a_eur_dia": n2["dev_a"]["ahorro_D_eur_dia"],
                "ahorro_dev_b_eur_dia": n2["dev_b"]["ahorro_D_eur_dia"],
                "ahorro_total_eur": n2["total"]["ahorro_D_eur"],
                "ahorro_total_eur_dia": n2["total"]["ahorro_D_eur_dia"],
                "fraccion_vs_E": n2["total"]["fraccion_D_sobre_E"],
                "dias": n2["total"]["dias"],
                "comparador": n2["total"]["comparador"],
                "nivel1": {k: _r(v, 4) for k, v in d["nivel1"].items()},
            }
        elif tipo == "promocion":
            exps.setdefault(d["id"], {"id": d["id"]})["promocion"] = {
                "aceptada": d["aceptada"],
                "campeon_anterior": d.get("campeon_anterior"),
                "motivos": d.get("motivos", []),
                "efecto_eur_dia": _r(d.get("media_eur_dia")),
                "limite_inferior": {k: _r(v) for k, v in (d.get("limite_inferior") or {}).items()},
                "umbral_eur_dia": d.get("umbral_eur_dia"),
                "spa_p": (d.get("spa_descriptivo") or {}).get("p_texto"),
                "ts_utc": e["ts_utc"],
            }
        elif tipo == "campeon":
            campeones.append({**base, "id": d["id"]})
        elif tipo == "verificacion":
            exps.setdefault(d["id"], {"id": d["id"]}).setdefault("verificaciones", []).append(
                {"ts_utc": e["ts_utc"], "coincide": d["coincide"], "commit": d["commit"]}
            )
        elif tipo == "analisis":
            otros.append(
                {
                    **base,
                    "tipo": tipo,
                    "analisis": d["analisis"],
                    "variante": d["variante"],
                    "fraccion_vs_E": d["nivel2"]["total"]["fraccion_D_sobre_E"],
                    "ahorro_total_eur_dia": d["nivel2"]["total"]["ahorro_D_eur_dia"],
                }
            )
        elif tipo == "analisis_sensibilidad":
            sens += 1  # se publican en sensibilidades.json
        else:
            # Cualquier otro evento (bloqueos, cambios de regla del umbral...) se publica tal cual.
            otros.append({**base, "tipo": tipo, "datos": d})
    n_global = max((x.get("n_global", 0) for x in exps.values()), default=0)
    return {
        "aviso": AVISO_DEV,
        "n_global": n_global,
        "aperturas_caja": _aperturas_caja(),
        "campeon": campeones[-1]["id"] if campeones else None,
        "historial_campeon": campeones,
        "experimentos": sorted(exps.values(), key=lambda x: x["id"]),
        "eventos": otros,
        "sensibilidades_registradas": sens,
        "registro_entradas": len(reg),
        "registro_ultimo_hash": reg[-1]["hash"] if reg else None,
    }


def _aperturas_caja() -> int:
    p = PROJECT_ROOT / "registry" / "vault_log.jsonl"
    if not p.is_file():
        return 0
    filas = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]
    # Solo un resultado consume la apertura (PROTOCOLO §6).
    return sum(1 for f in filas if f.get("tipo") == "apertura_resultado")


def examen(vault_log: Path | None = None) -> dict | None:
    """Resultado publicado de la caja, leído del registro encadenado (nunca de los datos)."""
    p = vault_log or PROJECT_ROOT / "registry" / "vault_log.jsonl"
    if not p.is_file():
        return None
    filas = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]
    res = [f for f in filas if f["tipo"] == "apertura_resultado"]
    if not res:
        return None
    i = res[-1]["datos"]["informe"]
    claves = (
        "aviso",
        "declaraciones",
        "rango",
        "dias_evaluados",
        "comparador",
        "coste_eur_dia",
        "coste_total_con_liquidacion_eur",
        "ahorro_D_vs_Cstar_eur_dia",
        "ic95_ahorro_D_vs_Cstar_eur_dia",
        "ic_supera_cero_ambos_bloques",
        "fraccion_D_sobre_E",
        "dias_D_peor_que_Cstar",
        "mensual",
        "dias_sha256",
    )
    return {
        "candidato": i["candidato"]["etiqueta"],
        "abierto_utc": res[-1]["ts_utc"],
        "registro_hash": res[-1]["hash"],
        **{k: i[k] for k in claves},
    }


def escalones(lab: dict) -> dict:
    cid = lab["campeon"]
    res = json.loads((REPORTS_DIR / "experimentos" / cid / "resumen.json").read_text("utf-8"))
    periodos = {}
    for k, v in res["nivel2"].items():
        c = v["coste_eur"]
        n = v["dias"]
        periodos[k] = {
            "dias": n,
            "comparador": v["comparador"],
            "coste_eur": c,
            "coste_eur_dia": {x: round(y / n, 3) for x, y in c.items()},
            "ahorro_D_eur_dia": v["ahorro_D_eur_dia"],
            "fraccion_D_sobre_E": v["fraccion_D_sobre_E"],
        }
    dias = pd.read_parquet(REPORTS_DIR / "experimentos" / cid / "dias.parquet")
    dias["cstar"] = dias[["C", "C2"]].min(axis=1)
    ah = (dias["C2"] - dias["D"]).to_numpy()
    hist, bordes = np.histogram(ah, bins=np.arange(-10, 36, 2.5))
    return {
        "aviso": AVISO_DEV,
        "campeon": cid,
        "nombre": res["nombre"],
        "rango": res["rango"],
        "periodos": periodos,
        "dias_D_peor_que_Cstar": int((ah < 0).sum()),
        "histograma_ahorro_dia": {"bordes": bordes.round(2).tolist(), "n": hist.tolist()},
        "notas": [
            "A: sin FV ni batería. B: FV sin batería. C: regla TOU de instalador. "
            "C2: regla con los precios de D ya publicados. C* = la mejor de C y C2 en el periodo.",
            "D: optimizador con las previsiones del campeón. E: oráculo del horizonte "
            "(previsión perfecta de D y D+1); no es un techo global y no es un resultado.",
        ],
    }


# --- días de ejemplo ---------------------------------------------------------------------


def _serie_dia(reg: pd.DataFrame, dia: date) -> pd.DataFrame:
    local = pd.DatetimeIndex(reg["ts_utc"]).tz_convert(TZ_LOCAL)
    return reg[np.asarray(local.date == dia)].reset_index(drop=True)


def _linea(reg: pd.DataFrame, cap: float) -> dict:
    carga_total = reg["base_kw"] + reg["frio_kw"] + reg["ve_kw"]
    return {
        "soc": (reg["e_bat"] / cap).round(4).tolist(),
        "carga_kw": reg["carga_kw"].round(2).tolist(),
        "descarga_kw": reg["descarga_kw"].round(2).tolist(),
        "imp_kw": reg["imp_kw"].round(2).tolist(),
        "exp_kw": reg["exp_kw"].round(2).tolist(),
        "fv_usada_kw": reg["fv_usada_kw"].round(2).tolist(),
        "frio_kw": reg["frio_kw"].round(2).tolist(),
        "t_frio": reg["t_frio"].round(2).tolist(),
        "ve_kw": reg["ve_kw"].round(2).tolist(),
        "consumo_kw": carga_total.round(2).tolist(),
    }


def dias_ejemplo(salida: Path, lab: dict) -> list[dict]:
    from marea.backtest.datos import FuenteDatos
    from marea.banco import load_banco
    from marea.data.loader import almacen
    from marea.forecast.base import Contexto
    from marea.forecast.combinado import PrevisorExperimento
    from marea.lines.lineas import correr, correr_optimizador
    from marea.optim.milp import ValorTerminal
    from marea.protocol.zones import load_zones
    from marea.timeutils import local_midnight_utc

    cid = lab["campeon"]
    res = json.loads((REPORTS_DIR / "experimentos" / cid / "resumen.json").read_text("utf-8"))
    cfg = yaml.safe_load((PROJECT_ROOT / "experimentos" / res["config"]).read_text("utf-8"))
    registrados = pd.read_parquet(REPORTS_DIR / "experimentos" / cid / "dias.parquet")
    registrados["dia"] = registrados["dia"].astype(str)
    zones = load_zones()
    banco = load_banco(cfg.get("cliente", "mixto"))
    cap = banco.cliente.bateria.capacidad_kwh
    loader = almacen(zones=zones, cache=True)
    limite = zones.zonas["desarrollo"].end_utc
    indice = []
    for texto, titulo in DIAS_EJEMPLO.items():
        dia = date.fromisoformat(texto)
        desde = dia - timedelta(days=ARRANQUE_DIAS)
        ini, fin = local_midnight_utc(desde), local_midnight_utc(dia + timedelta(days=1))
        fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, limite=limite)
        ctx = Contexto(banco, fuente, loader, zones, artefactos_dir=None, repo=PROJECT_ROOT)
        previsor = PrevisorExperimento.desde_config(cfg.get("nombre", cid), cfg, ctx)
        vt = cfg.get("valor_terminal")
        rd = correr_optimizador(
            "D",
            banco,
            fuente,
            previsor,
            desde,
            dia,
            valor_terminal=ValorTerminal(**vt) if vt else None,
        )
        reg_d = _serie_dia(rd.registros, dia)
        fila = registrados[registrados["dia"] == texto].iloc[0]
        ref = res["nivel2"]["total"]["comparador"]  # C* del periodo (no se elige por día)
        rc = correr(ref, banco, fuente, desde, dia)
        reg_c = _serie_dia(rc.registros, dia)
        cd = rd.dias.set_index(rd.dias["dia"].astype(str))["coste"]
        cc = rc.dias.set_index(rc.dias["dia"].astype(str))["coste"]
        ts_local = pd.DatetimeIndex(reg_d["ts_utc"]).tz_convert(TZ_LOCAL)
        obj = {
            "aviso": AVISO_DEV,
            "dia": texto,
            "titulo": titulo,
            "campeon": cid,
            "comparador_dia": ref,
            "cuartos": len(reg_d),
            "hora_local": [t.strftime("%H:%M") for t in ts_local],
            "omie_eur_mwh": (reg_d["omie"] * 1000).round(2).tolist(),
            "precio_compra_eur_kwh": (reg_d["p_energia"] + reg_d["peaje"]).round(4).tolist(),
            "precio_venta_eur_kwh": reg_d["p_exc"].round(4).tolist(),
            "periodo": reg_d["periodo"].astype(int).tolist(),
            "fv_kw": reg_d["fv_kw"].round(2).tolist(),
            "base_kw": reg_d["base_kw"].round(2).tolist(),
            "D": _linea(reg_d, cap),
            "Cstar": _linea(reg_c, cap),
            "coste_registrado_eur": {
                k: round(float(fila[k]), 2) for k in ("A", "B", "C", "C2", "D", "E")
            },
            "coste_reproduccion_eur": {
                "D": round(float(cd.get(texto, np.nan)), 2),
                ref: round(float(cc.get(texto, np.nan)), 2),
            },
            "nota": (
                f"Trayectoria re-simulada con {ARRANQUE_DIAS} días de arranque; el coste "
                "registrado (serie completa de Desarrollo) es la cifra oficial."
            ),
        }
        _json(salida / "dias" / f"{texto}.json", obj)
        indice.append(
            {
                "dia": texto,
                "titulo": titulo,
                "ahorro_D_eur": round(float(fila[ref] - fila["D"]), 2),
                "comparador": ref,
            }
        )
        print(
            f"{texto}: D {cd.get(texto):.2f} (registrado {fila['D']:.2f}), "
            f"{ref} {cc.get(texto):.2f}"
        )
    _json(salida / "dias.json", {"aviso": AVISO_DEV, "dias": indice})
    return indice


# --- sensibilidades ----------------------------------------------------------------------


def _resultado_sens(n2_total: dict) -> dict:
    """Contrato de la web: {ahorro_D_eur_dia, fraccion_D_sobre_E, coste_eur_dia, dias}."""
    n = n2_total["dias"]
    return {
        "ahorro_D_eur_dia": n2_total["ahorro_D_eur_dia"],
        "fraccion_D_sobre_E": n2_total["fraccion_D_sobre_E"],
        "coste_eur_dia": {k: round(v / n, 3) for k, v in n2_total["coste_eur"].items()},
        "dias": n,
    }


def _cliente_campeon(cid: str, reg: list[dict] | None) -> str:
    """Cliente del campeón: el de sus sensibilidades registradas o, si no hay, su config."""
    from marea.protocol.sensibilidades import TIPO

    reg = reg or []
    registrados = [
        e["datos"]["cliente"]
        for e in reg
        if e["tipo"] == TIPO
        and e["datos"]["campeon"] == cid
        and e["datos"]["grupo"] == "una_a_una"
        and e["datos"]["clave"] != "cliente"
    ]
    if registrados:
        return registrados[-1]
    res = [e["datos"] for e in reg if e["tipo"] == "resultado" and e["datos"]["id"] == cid]
    if res and res[-1].get("config"):
        path = PROJECT_ROOT / "experimentos" / res[-1]["config"]
        if path.is_file():
            return (yaml.safe_load(path.read_text("utf-8")) or {}).get("cliente", "mixto")
    return "mixto"


def sensibilidades(esc: dict, reg: list[dict] | None = None) -> dict:
    """Sensibilidades del banco con los puntos registrados (``analisis_sensibilidad``).

    Los puntos iguales al banco base llevan el resultado del campeón; los que no se han
    calculado van con ``null``.
    """
    from marea.protocol.sensibilidades import TIPO, puntos

    s = yaml.safe_load(SENSIBILIDADES.read_text("utf-8"))
    base = esc["periodos"]["total"]
    res_base = {
        "ahorro_D_eur_dia": base["ahorro_D_eur_dia"],
        "fraccion_D_sobre_E": base["fraccion_D_sobre_E"],
        "coste_eur_dia": base["coste_eur_dia"],
        "dias": base["dias"],
    }
    hechos = {
        e["datos"]["punto"]: _resultado_sens(e["datos"]["nivel2"]["total"])
        for e in reg or []
        if e["tipo"] == TIPO and e["datos"]["campeon"] == esc["campeon"]
    }
    pts = {p.id: p for p in puntos(_cliente_campeon(esc["campeon"], reg), SENSIBILIDADES)}

    def valor(pid: str):
        if pts[pid].base:
            return res_base
        return hechos.get(pid)

    params = []
    for clave, valores in s["una_a_una"].items():
        params.append(
            {
                "clave": clave,
                "valores": valores,
                "resultados": [valor(f"{clave}[{i}]") for i in range(len(valores))],
            }
        )
    combinadas = {k: {"parametros": v, "resultado": valor(k)} for k, v in s["combinadas"].items()}
    todos = [r for x in params for r in x["resultados"]] + [
        c["resultado"] for c in combinadas.values()
    ]
    calculados = sum(r is not None for r in todos)
    estado = "completo" if calculados == len(todos) else "parcial" if hechos else "pendiente"
    return {
        "aviso": AVISO_DEV,
        "estado": estado,
        "version_banco": s["version"],
        "campeon": esc["campeon"],
        "base": res_base,
        "una_a_una": params,
        "combinadas": combinadas,
        "contrato": (
            "Cada resultado: {ahorro_D_eur_dia, fraccion_D_sobre_E, "
            "coste_eur_dia: {A,B,C,C2,D,E}, dias}; ahorro de D frente al C* de la misma "
            "variante (todas las líneas recalculadas). null = sin calcular."
        ),
    }


# --- ensayo del vivo ---------------------------------------------------------------------


def ensayo_vivo(salida: Path, lab: dict) -> None:
    """Mismo formato que ``score_live.exportar`` con 14 días de Desarrollo (dic. 2025)."""
    cid = lab["campeon"]
    dias = pd.read_parquet(REPORTS_DIR / "experimentos" / cid / "dias.parquet")
    dias["dia"] = dias["dia"].astype(str)
    sub = dias[dias["dia"] >= "2025-12-18"].head(14)
    filas, sellos = [], []
    for n, (_, f) in enumerate(sub.iterrows(), start=1):
        for v, col in (("E1", "D"), ("C", "C"), ("C2", "C2")):
            filas.append(
                {
                    "version": v,
                    "dia": f["dia"],
                    "aplicado": "plan",
                    "motivo": None,
                    "coste": round(float(f[col]), 4),
                    "imp_kwh": None,
                    "exp_kwh": None,
                }
            )
        h = hashlib.sha256(f"ensayo|{f['dia']}|E1".encode()).hexdigest()
        sellos.append(
            {
                "n": n,
                "tipo": "sello",
                "ts_utc": f"{f['dia']}T13:05:00Z",
                "hash": h,
                "dia": f["dia"],
                "version": "E1",
                "plan_sha256": h,
                "a_tiempo": True,
                "ensayo": True,
            }
        )
    tabla = []
    for v, col in (("E1", "D"), ("C", "C"), ("C2", "C2")):
        fila = {
            "version": v,
            "desde": sub["dia"].iloc[0],
            "hasta": sub["dia"].iloc[-1],
            "dias": len(sub),
            "dias_respaldo": 0,
            "coste_eur": round(float(sub[col].sum()), 2),
        }
        if v == "E1":
            ref = "C2" if sub["C2"].sum() <= sub["C"].sum() else "C"
            ah = float(sub[ref].sum() - sub["D"].sum())
            fila |= {
                "comparador": ref,
                "dias_comparados": len(sub),
                "ahorro_eur": round(ah, 2),
                "ahorro_eur_dia": round(ah / len(sub), 3),
            }
        tabla.append(fila)
    resumen = {
        "aviso": "ENSAYO con días de Desarrollo (diciembre de 2025) en el formato del vivo. "
        "No son resultados en vivo. Cliente HIPOTÉTICO y SIMULADO.",
        "ensayo": True,
        "modo": "ensayo",
        "generado_utc": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
        "inicio_vivo": "2027-01-04",
        "clasificacion": tabla,
        "sellos_total": len(sellos),
        "respaldos_total": 0,
    }
    _json(salida / "vivo-ensayo" / "vivo.json", resumen)
    _json(salida / "vivo-ensayo" / "resultados.json", filas)
    _json(salida / "vivo-ensayo" / "sellos.json", sellos)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="marea.web_export")
    p.add_argument("--salida", type=Path, default=PROJECT_ROOT / "web" / "public" / "data")
    p.add_argument("--sin-dias", action="store_true", help="no re-simula los días de ejemplo")
    a = p.parse_args(argv)
    reg = _registro()
    lab = laboratorio(reg)
    esc = escalones(lab)
    _json(a.salida / "laboratorio.json", lab)
    _json(a.salida / "escalones.json", esc)
    if (ex := examen()) is not None:
        _json(a.salida / "examen.json", ex)
    _json(a.salida / "sensibilidades.json", sensibilidades(esc, reg))
    ensayo_vivo(a.salida, lab)
    if not a.sin_dias:
        dias_ejemplo(a.salida, lab)
    print(f"Exportado en {a.salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
