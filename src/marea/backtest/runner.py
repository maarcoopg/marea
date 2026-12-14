"""Runner de backtest sobre un rango de Desarrollo (exploratorio, PROTOCOLO §0.1).

Solo lee datos con ``marea.data.loader`` (las decisiones, con ``as_of``); se niega a
salir de la zona de Desarrollo y recorta la ventana del planificador al final de ella, así
que nunca toca la caja. Salida: Parquet por cuarto, por día y por plan, y un resumen
(JSON + Markdown) con costes desglosados, métricas y tiempos. Cliente SIMULADO.
"""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from marea.backtest.datos import FuenteDatos
from marea.banco import Banco, load_banco
from marea.banco.bloqueo import verify_lock
from marea.data.loader import DataLoader, almacen, exigir_sin_entrenamiento_vivo
from marea.errors import ProtocolError
from marea.lines.lineas import LINEAS, ResultadoLinea, correr
from marea.lines.metricas import resumen_metricas
from marea.protocol.zones import Zones, load_zones
from marea.timeutils import iso_utc, local_midnight_utc, now_utc


def comprobar_rango(desde: date, hasta: date, zones: Zones) -> pd.Timestamp:
    """Exige [desde, hasta] dentro de Desarrollo; devuelve el fin de Desarrollo (UTC)."""
    dev = zones.zonas["desarrollo"]
    if hasta < desde:
        raise ValueError("Rango invertido")
    ini, fin = local_midnight_utc(desde), local_midnight_utc(hasta + timedelta(days=1))
    if ini < dev.start_utc or fin > dev.end_utc:
        raise ProtocolError(
            f"El backtest solo corre en Desarrollo ({dev.inicio} a {dev.fin}); "
            f"pedido {desde} a {hasta}."
        )
    return dev.end_utc


def ejecutar(
    desde: date,
    hasta: date,
    *,
    lineas: tuple[str, ...] = LINEAS,
    cliente: str = "mixto",
    salida: Path | None = None,
    loader: DataLoader | None = None,
    banco: Banco | None = None,
    zones: Zones | None = None,
    series: dict | None = None,
) -> dict:
    exigir_sin_entrenamiento_vivo("backtest")
    zones = zones or load_zones()
    limite = comprobar_rango(desde, hasta, zones)
    banco = banco or load_banco(cliente)
    loader = loader or almacen(zones=zones, cache=True)
    ini, fin = local_midnight_utc(desde), local_midnight_utc(hasta + timedelta(days=1))
    fuente = FuenteDatos(banco, loader, inicio=ini, fin=fin, limite=limite, series=series)
    t0 = time.perf_counter()
    res: dict[str, ResultadoLinea] = {}
    for nombre in lineas:
        res[nombre] = correr(nombre, banco, fuente, desde, hasta)
    resumen = _resumen(res, banco, desde, hasta, time.perf_counter() - t0)
    if salida is not None:
        _guardar(Path(salida), res, resumen)
    return {"resumen": resumen, "resultados": res}


def _resumen(res: dict, banco: Banco, desde: date, hasta: date, segundos: float) -> dict:
    costes = {k: r.coste.total for k, r in res.items()}
    out = {
        "aviso": "Cliente HIPOTÉTICO y SIMULADO. Resultado exploratorio de Desarrollo.",
        "generado_utc": iso_utc(now_utc()),
        "rango": [str(desde), str(hasta)],
        "cliente": banco.cliente.nombre,
        "banco": {
            "version": banco.version,
            "sha256": banco.sha256,
            "bloqueado": verify_lock() is not None,
            "escenario": banco.escenario,
            "cambios": banco.cambios,
        },
        "segundos_total": round(segundos, 2),
        "lineas": {},
    }
    for k, r in res.items():
        info = {
            "coste_eur": round(r.coste.total, 2),
            "desglose": {
                a: round(b, 2) if isinstance(b, float) else b
                for a, b in r.coste.como_dict().items()
            },
            "segundos": round(r.segundos, 2),
            "ve_incumplida_kwh": round(r.ve_incumplida_kwh, 3),
            "cuartos_con_exceso": int((r.registros["exceso_kw"] > 1e-6).sum()),
            "imp_kwh": round(float(r.dias["imp_kwh"].sum()), 1),
            "exp_kwh": round(float(r.dias["exp_kwh"].sum()), 1),
        }
        if r.planes:
            seg = np.array([p["segundos"] for p in r.planes])
            info["plan_segundos_medio"] = round(float(seg.mean()), 3)
            info["plan_segundos_max"] = round(float(seg.max()), 3)
            info["plan_holguras_max"] = round(max(p["holguras"] for p in r.planes), 4)
            info["plan_simultaneidad_kwh"] = round(sum(p["simultaneidad_kwh"] for p in r.planes), 4)
        out["lineas"][k] = info
    if any(c in costes for c in ("C", "C2")):
        m = resumen_metricas(costes)
        out["metricas"] = {
            "comparador": m["comparador"],
            "ahorro_eur": {k: round(float(v), 2) for k, v in m["ahorro"].items()},
            "fraccion_D_sobre_E": None
            if m["fraccion_D_sobre_E"] is None
            else round(float(m["fraccion_D_sobre_E"]), 4),
        }
    return out


def _guardar(salida: Path, res: dict, resumen: dict) -> None:
    salida.mkdir(parents=True, exist_ok=True)
    pd.concat([r.registros.assign(linea=k) for k, r in res.items()]).to_parquet(
        salida / "cuartos.parquet", index=False
    )
    pd.concat([r.dias.assign(linea=k) for k, r in res.items()]).to_parquet(
        salida / "dias.parquet", index=False
    )
    planes = [dict(p, linea=k) for k, r in res.items() for p in r.planes]
    if planes:
        pd.DataFrame(planes).to_parquet(salida / "planes.parquet", index=False)
    (salida / "resumen.json").write_text(
        json.dumps(resumen, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    lineas = [
        f"# Backtest {resumen['rango'][0]} a {resumen['rango'][1]} ({resumen['cliente']})",
        "",
        resumen["aviso"],
        f"Banco {resumen['banco']['version']} {resumen['banco']['sha256'][:12]} "
        f"(bloqueado: {resumen['banco']['bloqueado']}). EUR sin impuestos.",
        "",
        "| Línea | Coste EUR | Energía | Peajes | Excedentes | Desgaste | Liquidación | Seg. |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k, v in resumen["lineas"].items():
        d = v["desglose"]
        lineas.append(
            f"| {k} | {v['coste_eur']:.2f} | {d['energia']:.2f} | {d['peajes']:.2f} | "
            f"{d['excedentes']:.2f} | {d['desgaste']:.2f} | {d['liquidacion']:.2f} | "
            f"{v['segundos']:.1f} |"
        )
    if "metricas" in resumen:
        m = resumen["metricas"]
        lineas += [
            "",
            f"Comparador C* = {m['comparador']}. Ahorro frente a C*: {m['ahorro_eur']}.",
            f"Fracción capturada D/E: {m['fraccion_D_sobre_E']}",
        ]
    (salida / "resumen.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
