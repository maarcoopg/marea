# Marea

Optimizador diario de batería y cargas flexibles para una **nave hipotética y simulada** en Zaragoza, con tarifa 3.0TD y contrato indexado al mercado diario (OMIE). Cada día decide cómo cargar y descargar una batería y cuándo desplazar cargas flexibles (furgonetas eléctricas y cámara de frío). Se evalúa en euros con precios, meteorología y producción solar reales.

Lo que distingue al proyecto es su protocolo de evaluación. Separa tres tipos de datos: un periodo de **desarrollo** exploratorio, en el que se cuenta cada candidato probado; una **caja fuerte** que solo puede abrirse con un registro explícito; y un **periodo en vivo** con planes sellados antes de conocer el resultado. El objetivo es que un buen resultado signifique que el modelo es bueno y no que se ha ajustado a unos días concretos.

> **Aviso.** El cliente es hipotético, el consumo es sintético y todas las cifras son de simulación. No es asesoramiento energético ni financiero.

## Resultado principal

Campeón vigente en desarrollo: **E7** (EXP-0008). Tabla generada por `marea registry leaderboard` a partir del registro (`registry/LEADERBOARD.md`). El ahorro se mide frente a **C\***, la mejor de las dos reglas simples C y C2 en cada periodo. Son euros por día, sin impuestos ni término de potencia.

| ID | Candidato | Ahorro Dev-A (EUR/día) | Ahorro Dev-B (EUR/día) | Fracción vs E | Promoción |
|---|---|---:|---:|---:|---|
| EXP-0001 | E0 · persistencia | 5,92 | 6,83 | 63,0 % | campeón inicial |
| EXP-0002 | E1 · meteo prevista | 7,52 | 8,68 | 79,9 % | sí |
| EXP-0003 | E2 · perfil de consumo | 7,61 | 8,72 | 80,6 % | no |
| EXP-0004 | E3 · precio D+1 con LightGBM | 7,87 | 8,88 | 82,6 % | no |
| EXP-0005 | E4 · corrección LightGBM de FV | 7,83 | 8,84 | 82,2 % | no |
| EXP-0006 | E5 · consumo con LightGBM | 7,85 | 8,86 | 82,4 % | no |
| EXP-0007 | E6 · valor terminal por cuantil | 7,83 | 8,79 | 82,0 % | no |
| **EXP-0008** | **E7 · E3 + consumo con LightGBM** | **7,88** | **8,92** | **82,9 %** | **sí (campeón)** |
| EXP-0009 | E8 · E7 + más puntos eólicos | 7,93 | 9,01 | 83,6 % | no |

Situación del registro:

- **N = 9**: candidatos evaluados desde que se bloquearon las zonas. El contador no se reinicia y aparece en cada tabla.
- **Caja fuerte: 1 de 1 aperturas usadas.** E7 ahorra 14,10 EUR/día frente a C\* en 343 días de 2026 (IC 95 %: 11,4 a 16,8 con bloques de 14 días). Cumple el criterio pre-registrado. Los resultados de desarrollo siguen siendo exploratorios.
- **Periodo en vivo:** pendiente. Empieza con el primer día sellado (objetivo: 4 de enero de 2027).
- **Fracción vs E.** E es el oráculo del horizonte: la previsión perfecta. Es una referencia de techo dentro de este diseño, no un máximo global.
- **Regla de promoción.** E7 se promovió con la regla v2, que sustituyó a la v1 tras registrarse el diagnóstico de oráculos. Los veredictos anteriores no cambian. Detalle en [docs/protocolo.md](docs/protocolo.md).

## Qué no afirma este proyecto

- No predice el precio de la electricidad. La previsión de precio sirve para valorar la energía que queda en la batería al final del día, y las cargas que cruzan la medianoche.
- No garantiza ningún ahorro ni calcula un periodo de recuperación de la inversión.
- No describe a un cliente real. La nave, el consumo, la batería y los precios del contrato son supuestos declarados en el banco de simulación.
- No atribuye al optimizador el ahorro frente a la línea A (sin FV ni batería). Ese ahorro mezcla el efecto de la FV, de la batería y del optimizador. La comparación que mide al optimizador es D frente a C\*.
- No incluye impuestos, término de potencia ni otros cargos en los euros.
- No presenta el oráculo como resultado. E y los oráculos parciales son diagnóstico.

## Cómo reproducir

Requisitos: Python 3.11 o superior y conexión a internet para `marea data fetch`. Los comandos son para PowerShell en Windows. En Linux o macOS, la activación del entorno es `source .venv/bin/activate`.

```powershell
# 1. Crear y activar el entorno virtual
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar el paquete con las dependencias de desarrollo
python -m pip install -e ".[dev]"

# 3. Comprobar la integridad de las zonas y del banco congelado
marea zones verify
marea banco verify

# 4. Comprobar las cadenas de hashes del registro
marea registry verify

# 5. Descargar las fuentes públicas a data/ (fuera de git)
marea data fetch todo

# 6. Re-ejecutar el campeón y comparar con lo registrado (no cuenta en N)
marea exp verify EXP-0008 --config experimentos/E7.yaml

# 7. Pruebas
pytest
```

Otros comandos útiles:

| Comando | Función |
|---|---|
| `marea zones show` | Muestra las zonas de datos en hora de España y en UTC |
| `marea data audit` | Informe de cobertura en `reports/auditoria_datos.md` (la caja solo aporta metadatos) |
| `marea backtest run --desde AAAA-MM-DD --hasta AAAA-MM-DD` | Backtest exploratorio, dentro de desarrollo |
| `marea exp verify EXP-XXXX --config experimentos/EX.yaml` | Re-ejecuta un experimento ya registrado y compara sus cifras |
| `marea provenance check` | Falla si algún manifiesto de procedencia es inválido o toca la caja |
| `marea vault status` | Aperturas consumidas de la caja y solicitud pendiente, si la hay |

La apertura de la caja fuerte (`marea vault open`) requiere la frase de paso y un proceso en dos pasos descrito en [docs/protocolo.md](docs/protocolo.md). Los datos de la caja no están en el repositorio.

## Arquitectura

| Carpeta | Contenido |
|---|---|
| `src/marea/data/` | Acceso único a los datos. Filtra por zona y por `available_at`; bloquea la caja. Ingesta de OMIE, Open-Meteo y perfiles de consumo |
| `src/marea/protocol/` | Zonas y su bloqueo, registro encadenado por hash, experimentos, regla de promoción, caja fuerte y manifiestos de procedencia |
| `src/marea/banco/` | Banco congelado `banco-v1`: tarifa, calendario, clientes, batería, reglas C y C2, liquidación |
| `src/marea/sim/` | Simulador de ejecución: batería, frío, flota, tarifa y liquidación final |
| `src/marea/optim/` | Planificador MILP en Pyomo, resuelto con HiGHS |
| `src/marea/forecast/` | Previsores de precio (LightGBM), FV (pvlib), meteorología y consumo |
| `src/marea/lines/` | Líneas A, B, C, C2, D y E; oráculos parciales; comparador C\* |
| `src/marea/backtest/`, `src/marea/jobs/`, `src/marea/api/` | Walk-forward, proceso diario sellado y puntuación del vivo, API FastAPI |
| `experimentos/` | Configuración de los candidatos E0 a E8 |
| `registry/` | Registro de experimentos (`experiments.jsonl`), tabla generada (`LEADERBOARD.md`) y registros de sellos y caja |
| `web/` | Interfaz web (React y Vite) |
| `docs/` | Protocolo, metodología y limitaciones |

## Documentación

- [docs/protocolo.md](docs/protocolo.md): zonas de datos, reglas de promoción, caja fuerte, periodo en vivo y sellos.
- [docs/metodologia.md](docs/metodologia.md): el problema en lenguaje sencillo, líneas de referencia, simulador, planificador, previsores y diagnóstico de oráculos.
- [docs/limitaciones.md](docs/limitaciones.md): limitaciones declaradas y atribución de datos.
- [DATA_SOURCES.md](DATA_SOURCES.md): fuentes de datos, licencias y cómo citarlas.

## Autor

Marco Padilla Gómez · https://www.linkedin.com/in/marco-padilla-gomez
