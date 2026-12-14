"""Registro encadenado por hash (JSONL) y tabla de resultados.

Cada línea es un JSON canónico con ``n`` (posición), ``prev`` (hash de la anterior),
``tipo``, ``ts_utc``, ``datos`` y ``hash`` (SHA-256 del resto). Editar, borrar o
reordenar una línea rompe la verificación.

Cadenas: ``experiments.jsonl`` (experimentos y eventos del protocolo),
``vault_log.jsonl`` (caja fuerte) y ``seals.jsonl`` (sellos del vivo).
El contador N global se deriva de la cadena de experimentos: no se puede reiniciar
sin romperla.

Leer la última entrada y escribir la nueva se hace bajo un bloqueo de archivo entre
procesos (``bloqueo``): dos comandos a la vez (p. ej. ``exp sensibilidades`` y ``exp
verify``) no pueden escribir el mismo ``n``/``prev``. El cerrojo vive en la carpeta
temporal del sistema (no ensucia el repositorio ni la rama ``sellos``) y lo libera el
sistema operativo si el proceso muere.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

from marea.errors import ChainBroken, ProtocolError
from marea.protocol import gitutil
from marea.protocol.stats import p_texto
from marea.protocol.zones import ZONES_PATH, file_hash, verify_lock
from marea.timeutils import iso_utc, now_utc

GENESIS = "0" * 64
CHAIN_NAMES = ("experiments", "vault_log", "seals")
LEADERBOARD = "LEADERBOARD.md"
VAULT_BUDGET = 1
ESPERA_BLOQUEO_S = 120.0

_locales: dict[str, threading.RLock] = {}
_profundidad: dict[str, int] = {}
_guarda = threading.Lock()


def _ruta_cerrojo(path: Path) -> Path:
    clave = hashlib.sha256(str(Path(path).resolve()).lower().encode("utf-8")).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / "marea-cerrojos" / f"{clave}.lock"


def _intentar(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _soltar(fh) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def bloqueo(path: Path, *, espera_s: float = ESPERA_BLOQUEO_S) -> Iterator[None]:
    """Bloqueo exclusivo entre procesos (y hilos) sobre la cadena ``path``. Reentrante."""
    clave = str(_ruta_cerrojo(path))
    with _guarda:
        rlock = _locales.setdefault(clave, threading.RLock())
    with rlock:
        if _profundidad.get(clave, 0):
            _profundidad[clave] += 1
            try:
                yield
            finally:
                _profundidad[clave] -= 1
            return
        cerrojo = Path(clave)
        cerrojo.parent.mkdir(parents=True, exist_ok=True)
        with cerrojo.open("a+b") as fh:
            limite = time.monotonic() + espera_s
            while not _intentar(fh):
                if time.monotonic() > limite:
                    raise ProtocolError(
                        f"{Path(path).name}: otro proceso tiene la cadena bloqueada "
                        f"más de {espera_s:.0f} s ({cerrojo})"
                    )
                time.sleep(0.02)
            _profundidad[clave] = 1
            try:
                yield
            finally:
                _profundidad[clave] = 0
                _soltar(fh)


#: Cadenas que solo admiten JSON estricto (sin NaN ni ±inf). ``experiments`` conserva el
#: comportamiento previo para no cambiar cómo se escriben ni verifican sus entradas.
CADENAS_FINITAS = frozenset({"vault_log"})


def canonical(obj: object, *, finito: bool = False) -> str:
    """JSON canónico. ``finito``: NaN o ±inf son error (los números finitos no cambian)."""
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=not finito
    )


def entry_hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


class Chain:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        out = []
        for i, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ChainBroken(f"{self.path.name}:{i}: JSON inválido") from exc
        return out

    def verify(self) -> list[str]:
        """Lista de problemas (vacía si la cadena es válida)."""
        try:
            entries = self.entries()
        except ChainBroken as exc:
            return [str(exc)]
        problems = []
        prev = GENESIS
        for i, entry in enumerate(entries, start=1):
            where = f"{self.path.name}:{i}"
            if entry.get("n") != i:
                problems.append(f"{where}: posición {entry.get('n')} (esperada {i})")
            if entry.get("prev") != prev:
                problems.append(f"{where}: no enlaza con la entrada anterior")
            if entry.get("hash") != entry_hash(entry):
                problems.append(f"{where}: el contenido no coincide con su hash")
            prev = entry.get("hash", "")
        return problems

    def bloqueo(self) -> contextlib.AbstractContextManager[None]:
        return bloqueo(self.path)

    def append(self, tipo: str, datos: dict, *, now: pd.Timestamp | None = None) -> dict:
        with self.bloqueo():
            return self._append(tipo, datos, now=now)

    def _append(self, tipo: str, datos: dict, *, now: pd.Timestamp | None) -> dict:
        problems = self.verify()
        if problems:
            raise ChainBroken("; ".join(problems))
        entries = self.entries()
        entry = {
            "n": len(entries) + 1,
            "prev": entries[-1]["hash"] if entries else GENESIS,
            "tipo": tipo,
            "ts_utc": iso_utc(now if now is not None else now_utc()),
            "datos": datos,
        }
        entry["hash"] = entry_hash(entry)
        texto = canonical(entry, finito=self.path.stem in CADENAS_FINITAS)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(texto + "\n")
        return entry


class Registry:
    def __init__(self, root: Path, repo: Path | None = None) -> None:
        self.root = Path(root)
        self.repo = Path(repo) if repo is not None else self.root.parent
        self.chains = {name: Chain(self.root / f"{name}.jsonl") for name in CHAIN_NAMES}

    @property
    def experiments(self) -> Chain:
        return self.chains["experiments"]

    @property
    def vault_log(self) -> Chain:
        return self.chains["vault_log"]

    @property
    def seals(self) -> Chain:
        return self.chains["seals"]

    def init(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for chain in self.chains.values():
            chain.path.touch(exist_ok=True)

    def verify_all(self) -> dict[str, list[str]]:
        return {name: chain.verify() for name, chain in self.chains.items()}

    def require_valid(self) -> None:
        problems = [p for ps in self.verify_all().values() for p in ps]
        if problems:
            raise ChainBroken("; ".join(problems))

    # --- Contadores -------------------------------------------------------------
    def n_global(self) -> int:
        """Candidatos registrados en total (incluye borradores). No se reinicia."""
        return sum(e["tipo"] == "experimento" for e in self.experiments.entries())

    def vault_openings(self) -> int:
        """Aperturas consumidas: solo las que producen ``apertura_resultado``.

        Una solicitud reserva la apertura (no se admite otra mientras esté pendiente); un fallo
        técnico sin informe no la consume y la misma solicitud puede reintentarse.
        """
        return sum(e["tipo"] == "apertura_resultado" for e in self.vault_log.entries())

    # --- Experimentos -------------------------------------------------------------
    def new_experiment(
        self,
        hipotesis: str,
        *,
        zones_path: Path | None = None,
        now: pd.Timestamp | None = None,
    ) -> dict:
        """Registra un experimento. Entra en el ranking solo con árbol git limpio."""
        hipotesis = hipotesis.strip()
        if not hipotesis:
            raise ProtocolError("La hipótesis es obligatoria y debe escribirse antes de ejecutar")
        with self.experiments.bloqueo():
            entry = self._new_experiment(hipotesis, zones_path=zones_path, now=now)
        self.write_leaderboard()
        return entry

    def _new_experiment(
        self, hipotesis: str, *, zones_path: Path | None, now: pd.Timestamp | None
    ) -> dict:
        self.require_valid()
        zones_path = zones_path or ZONES_PATH
        commit = gitutil.head_commit(self.repo) if gitutil.is_repo(self.repo) else None
        # Los cambios pendientes del propio registro no cuentan como código sucio.
        ignore = self._registry_prefix()
        limpio = commit is not None and gitutil.is_clean(self.repo, ignore_prefixes=ignore)
        n = self.n_global() + 1
        datos = {
            "id": f"EXP-{n:04d}",
            "n_global": n,
            "hipotesis": hipotesis,
            "commit": commit,
            "arbol_limpio": limpio,
            "estado": "ranking" if limpio else "borrador",
            "zonas_sha256": file_hash(zones_path),
            "zonas_bloqueadas": verify_lock(zones_path) is not None,
        }
        return self.experiments.append("experimento", datos, now=now)

    def _registry_prefix(self) -> tuple[str, ...]:
        try:
            rel = self.root.resolve().relative_to(self.repo.resolve()).as_posix()
        except ValueError:
            return ()
        return (rel.rstrip("/") + "/",)

    # --- Tabla de resultados --------------------------------------------------------
    def write_leaderboard(self) -> Path:
        exps = [e for e in self.experiments.entries() if e["tipo"] == "experimento"]
        ranking = [e for e in exps if e["datos"]["estado"] == "ranking"]
        lines = [
            "# Tabla de experimentos",
            "",
            "Generado por `marea` a partir de `registry/experiments.jsonl`. No editar a mano.",
            "",
            f"- Candidatos evaluados (N global, no reiniciable): **{len(exps)}**",
            f"- En el ranking (árbol limpio): {len(ranking)}; "
            f"borradores: {len(exps) - len(ranking)}",
            f"- Caja fuerte: abierta **{self.vault_openings()}/{VAULT_BUDGET}** veces",
            "",
            "| ID | Fecha (UTC) | Estado | Commit | Hipótesis |",
            "|---|---|---|---|---|",
        ]
        for e in exps:
            d = e["datos"]
            commit = (d.get("commit") or "-")[:10]
            hip = d["hipotesis"].replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {d['id']} | {e['ts_utc']} | {d['estado']} | {commit} | {hip} |")
        if not exps:
            lines.append("| - | - | - | - | Sin experimentos todavía |")
        lines += self._tabla_resultados()
        path = self.root / LEADERBOARD
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        return path

    def _tabla_resultados(self) -> list[str]:
        entries = self.experiments.entries()
        res = {e["datos"]["id"]: e["datos"] for e in entries if e["tipo"] == "resultado"}
        if not res:
            return []
        promo = {e["datos"]["id"]: e["datos"] for e in entries if e["tipo"] == "promocion"}
        campeones = [e["datos"]["id"] for e in entries if e["tipo"] == "campeon"]
        nombres = {
            e["datos"]["id"]: e["datos"]["hipotesis"].split(":")[0]
            for e in entries
            if e["tipo"] == "experimento"
        }
        lines = [
            "",
            "## Resultados en Desarrollo (exploratorio; cliente HIPOTÉTICO y SIMULADO)",
            "",
            f"- Experimentos con resultado: **{len(res)}** (de N = {self.n_global()})",
            f"- Campeón vigente: **{campeones[-1] if campeones else 'ninguno'}**",
            "- Ahorro = coste(C*) - coste(D), C* = la mejor de C y C2 en cada periodo; EUR sin "
            "impuestos ni término de potencia. Fracción = ahorro(D) / ahorro(E) (E = oráculo "
            "del horizonte, no es un techo global).",
            "",
            "| ID | Nombre | Ahorro Dev-A EUR/día | Ahorro Dev-B EUR/día | Ahorro total EUR | "
            "Fracción vs E | MAE precio D+1 EUR/MWh | nMAE FV | Sesgo FV | nMAE consumo | "
            "Regla | Promoción |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
        ]
        for i, r in sorted(res.items()):
            n2, n1 = r["nivel2"], r["nivel1"]
            pr = promo.get(i)
            regla = "-" if pr is None else pr.get("version_regla", "v1")
            if pr is None:
                estado = "pendiente"
            elif pr["aceptada"]:
                estado = "sí" + (" (inicial)" if pr.get("campeon_anterior") is None else "")
            else:
                estado = "no: " + "; ".join(pr["motivos"]).replace("|", "/")
            frac = n2["total"]["fraccion_D_sobre_E"]
            lines.append(
                f"| {i} | {nombres.get(i, '-')} | {_num(n2['dev_a']['ahorro_D_eur_dia'])} | "
                f"{_num(n2['dev_b']['ahorro_D_eur_dia'])} | "
                f"{_num(n2['total']['ahorro_D_eur'], '.0f')} | "
                f"{'-' if frac is None else f'{frac:.1%}'} | "
                f"{n1['precio_d1_mae_eur_mwh']:.1f} | {n1['fv_d_nmae']:.3f} | "
                f"{n1['fv_d_sesgo']:+.3f} | {n1['consumo_d_nmae']:.3f} | {regla} | {estado} |"
            )
        spa = [p for p in promo.values() if "spa_descriptivo" in p]
        if spa:
            u = spa[-1]["spa_descriptivo"]
            b = int(u.get("remuestreos") or spa[-1]["parametros"]["remuestreos"])
            exc = u.get("excedencias", round(u["p_valor"] * b))
            lines += [
                "",
                f"SPA de Hansen (descriptivo, no es puerta) en la última promoción: "
                f"{p_texto(exc, b)}, con {u['candidatos']} candidatos frente al campeón.",
            ]
        lines += self._notas_cambios(entries)
        lines += self._tabla_verificaciones(entries) + self._tabla_analisis(entries)
        lines += self._tabla_sensibilidades(entries)
        return lines

    @staticmethod
    def _notas_cambios(entries: list[dict]) -> list[str]:
        cambios = [
            e for e in entries if e["tipo"] == "cambio_protocolo" and "version_regla" in e["datos"]
        ]
        if not cambios:
            return []
        lines = [
            "",
            "**Cambios de la regla de promoción** (cada candidato se evalúa con la "
            "versión vigente cuando se registró; los veredictos anteriores no cambian):",
            "",
        ]
        for e in cambios:
            d = e["datos"]
            lines.append(
                f"- {e['ts_utc']}: regla {d['version_anterior']} -> **{d['version_regla']}** "
                f"(efecto mínimo: max({d['parametros']['efecto_relativo']:.0%} del ahorro del "
                f"campeón, {d['parametros']['efecto_absoluto_eur_dia']} EUR/día)), aprobada por "
                f"{d['aprobado_por']}; desde EXP-{d['n_global_al_cambiar'] + 1:04d}. "
                f"Motivo: {d['motivo']}"
            )
        return lines

    @staticmethod
    def _tabla_verificaciones(entries: list[dict]) -> list[str]:
        ver = [e for e in entries if e["tipo"] == "verificacion"]
        if not ver:
            return []
        lines = [
            "",
            "## Verificaciones (re-ejecución con el código actual; no cuentan en N)",
            "",
            "| ID | Fecha (UTC) | Commit | Coincide | Máx. dif. D EUR/día | "
            "Máx. dif. fijas EUR/día | Ahorro total EUR/día (registrado -> ahora) |",
            "|---|---|---|---|---:|---:|---|",
        ]
        for e in ver:
            d = e["datos"]
            dif = d.get("max_dif_eur_dia") or {}
            fijas = max((v for k, v in dif.items() if k != "D"), default=float("nan"))
            a0, a1 = d["ahorro_D_eur_dia"]["total"]
            lines.append(
                f"| {d['id']} | {e['ts_utc']} | {(d.get('commit') or '-')[:10]} | "
                f"{'sí' if d['coincide'] else 'NO'} | {dif.get('D', float('nan')):.4f} | "
                f"{fijas:.4f} | {a0} -> {a1} |"
            )
        return lines

    @staticmethod
    def _tabla_analisis(entries: list[dict]) -> list[str]:
        an = [e for e in entries if e["tipo"] == "analisis"]
        if not an:
            return []
        lines = [
            "",
            "## Análisis de diagnóstico (no son candidatos; no cuentan en N)",
            "",
            "| Análisis | Variante (perfecta) | Ahorro Dev-A EUR/día | Ahorro Dev-B EUR/día | "
            "Fracción vs E | Commit |",
            "|---|---|---:|---:|---:|---|",
        ]
        for e in an:
            d = e["datos"]
            n2 = d["nivel2"]
            frac = n2["total"]["fraccion_D_sobre_E"]
            lines.append(
                f"| {d['analisis']} | {d['variante']} | {_num(n2['dev_a']['ahorro_D_eur_dia'])} | "
                f"{_num(n2['dev_b']['ahorro_D_eur_dia'])} | "
                f"{'-' if frac is None else f'{frac:.1%}'} | {(d.get('commit') or '-')[:10]} |"
            )
        return lines

    @staticmethod
    def _tabla_sensibilidades(entries: list[dict]) -> list[str]:
        sen = [e for e in entries if e["tipo"] == "analisis_sensibilidad"]
        if not sen:
            return []
        lines = [
            "",
            "## Sensibilidades del banco (análisis sobre el campeón; no cuentan en N)",
            "",
            "Cada punto recalcula todas las líneas con el banco modificado; ahorro frente al "
            "C* de esa variante.",
            "",
            "| Punto | Campeón | Ahorro total EUR/día | Comparador | Fracción vs E | Commit |",
            "|---|---|---:|---|---:|---|",
        ]
        for e in sen:
            d = e["datos"]
            t = d["nivel2"]["total"]
            frac = t["fraccion_D_sobre_E"]
            lines.append(
                f"| {d['punto']} | {d['campeon']} | {_num(t['ahorro_D_eur_dia'])} | "
                f"{t['comparador']} | {'-' if frac is None else f'{frac:.1%}'} | "
                f"{(d.get('commit') or '-')[:10]} |"
            )
        return lines


def _num(v: float | None, fmt: str = ".2f") -> str:
    return "-" if v is None else format(v, fmt)
