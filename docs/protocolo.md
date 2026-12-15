# Protocolo de evaluación

Este documento describe cómo se evalúa un modelo de Marea: qué datos se usan en cada momento, cómo se elige un campeón, cuándo se abre la caja fuerte y cómo se verifica el periodo en vivo. Las fechas son las del archivo de zonas bloqueado (`zonas-v1`). Las reglas se aplican en código y las comprueba la integración continua.

## 1. Objetivo

Un modelo siempre puede parecer bueno si se prueba muchas veces sobre los mismos datos. El protocolo busca que un resultado bueno sea informativo:

- cada decisión usa solo información disponible en su momento;
- los datos de evaluación no se usan para elegir el modelo, salvo en el periodo de desarrollo, que se declara como exploratorio;
- el número de candidatos probados es visible en todas las tablas;
- los candidatos descartados quedan en el registro;
- los resultados se publican aunque sean negativos o pequeños.

## 2. Zonas de datos

Las fechas son días locales (Europe/Madrid), ambos extremos incluidos.

| Zona | Fechas | Uso | Acceso |
|---|---|---|---|
| Pre-entrenamiento | 2021-01-01 a 2024-03-06 | Solo para entrenar previsores. Nunca se puntúa | Libre |
| Desarrollo | 2024-03-07 a 2025-12-31 | Iterar sin límite y elegir campeón. Exploratorio | Libre |
| · Dev-A | 2024-03-07 a 2024-12-31 | Subzona de desarrollo (300 días) | Libre |
| · Dev-B | 2025-01-01 a 2025-12-31 | Subzona de desarrollo (365 días) | Libre |
| Caja fuerte | 2026-01-01 a 2026-12-13 | Evidencia confirmatoria, una sola apertura | Bloqueada |
| Puente | 2026-12-14 a 2027-01-03 | Solo para que el proceso en vivo entrene (ver §8) | Solo el proceso en vivo |
| Vivo | desde 2027-01-04 | Prueba definitiva: planes sellados cada día | Solo el proceso diario |

Motivos de las fechas:

- **Inicio de desarrollo.** Las previsiones meteorológicas con fecha de emisión (Open-Meteo Previous Runs, modelo ECMWF IFS 0,25°) existen desde 2024-03-06. Antes de esa fecha no se puede evaluar con previsiones reales, así que ese tramo es solo de entrenamiento.
- **Cambio a 15 minutos.** OMIE publica en periodos de 15 minutos desde el 1 de octubre de 2025. Desarrollo mezcla datos horarios y de 15 minutos; la caja y el vivo son enteramente de 15 minutos. El código trabaja con un único paso temporal declarado en configuración.
- **Apagón de abril de 2025.** Desarrollo incluye el apagón del 28 de abril de 2025 y el modo de operación reforzado posterior. Se conserva y se marca como evento a verificar, no se elimina.
- **Crisis de 2022.** Está solo en pre-entrenamiento. Nunca se puntúa ni se presentan cifras de ese año.

## 3. Qué información puede usar una decisión

Cada dato tiene una marca `available_at` (cuándo estaba disponible de verdad). Una decisión para el día D se toma el día D−1 a las 14:00 (hora de España), después de la publicación de precios de OMIE para D. La decisión puede usar:

- precios de D ya publicados;
- la previsión meteorológica con la emisión más reciente disponible a esa hora;
- histórico de precios, FV y consumo hasta D−1;
- previsiones propias para lo que todavía no existe (precio de D+1, FV y consumo de D).

No puede usar nada con `available_at` posterior. El motor de evaluación recorta los datos por esa marca, y hay pruebas que comprueban que eliminar el futuro no cambia ninguna característica.

Las series de precios de previsión de la red eléctrica (ESIOS) se descartaron para las decisiones: la API no informa de la hora de publicación de cada valor histórico. La regla conservadora de disponibilidad (00:00 del día de entrega) impediría usarlas a las 14:00 de D−1. Se pueden incorporar si en el futuro se mide la hora real de publicación.

## 4. Desarrollo

Desarrollo es libre, con condiciones que impone el código:

1. **Hipótesis antes de ejecutar.** Cada experimento se registra con `marea exp new` y una hipótesis escrita.
2. **Árbol limpio.** Un experimento entra en el ranking solo si se ejecuta con el código confirmado en git, con su hash registrado. Con cambios sin confirmar se puede ejecutar como borrador, pero no puntúa.
3. **Se registra todo.** Hipótesis, configuración, métricas de nivel 1 (previsión) y nivel 2 (euros). Los fallos también se guardan.
4. **Contador de candidatos (N).** Cuenta todos los candidatos evaluados desde que se bloquearon las zonas. No se puede reiniciar.
5. **Walk-forward estricto.** Cada día el modelo se reentrena, o reutiliza un modelo reentrenado con la cadencia declarada, usando solo datos anteriores.

Las métricas se dividen en dos niveles:

- **Nivel 1, diagnóstico:** error de precio (MAE, RMSE), error normalizado de la FV y sesgo, error relativo del consumo. Explica por qué un modelo funciona. Nunca decide por sí solo.
- **Nivel 2, decisión:** euros de la factura variable de energía con precios y producción realizados. Es lo que decide.

Un candidato con menor error de previsión pero igual o peor resultado en euros no gana.

## 5. Promoción de un campeón

Un candidato sustituye al campeón vigente solo si cumple todo lo siguiente. Se calcula sobre la diferencia diaria en euros, emparejada por día: `d = coste(campeón) − coste(candidato)`, positiva si el candidato ahorra.

1. **Intervalo de confianza por bootstrap por bloques circulares** de 7 y de 14 días (2.000 remuestreos, alfa 0,05). El límite inferior debe ser mayor que cero con ambos tamaños de bloque, para respetar la correlación entre días.
2. **Consistencia.** La media de `d` debe ser positiva en Dev-A y en Dev-B por separado.
3. **Efecto mínimo.** La media de `d` debe superar un umbral declarado de antemano: el mayor entre un porcentaje del ahorro medio diario del campeón frente a C\* y un suelo absoluto.
4. **Guarda de calibración FV.** El sesgo de la FV del candidato no puede superar en valor absoluto el del campeón más 0,02.

La prueba de superioridad múltiple (SPA de Hansen, 2005) se calcula sobre la familia de candidatos y se publica como **descriptiva**, no como puerta, porque el número N ya está publicado.

### Versiones de la regla

Cada candidato se evalúa con la versión vigente cuando se registró. Un cambio de regla no reescribe veredictos anteriores.

| Versión | Efecto mínimo | Vigencia |
|---|---|---|
| v1 | máximo entre 1 % del ahorro del campeón y **0,5 EUR/día** | desde el inicio hasta EXP-0007 |
| v2 | **1 % del ahorro del campeón**, sin suelo absoluto | desde EXP-0008 |

**Motivo del cambio a v2.** El diagnóstico de oráculos parciales (sección 6 de [metodología](metodologia.md#6-diagnóstico-de-oráculos-parciales)) mostró que una sola mejora de previsión libera como máximo unos 0,7 EUR/día. Con un suelo de 0,5 EUR/día, la regla era casi inalcanzable para cualquier mejora individual. El cambio se registró en el registro encadenado el 14/12/2026, antes de evaluar EXP-0008, y lo aprobó el autor del proyecto. El resto de la regla no cambió.

**Declaración.** El cambio se hizo después de ver los resultados de los candidatos E0 a E6 y del diagnóstico de oráculos. Se declara como una decisión posterior a la observación y no como un diseño previo.

## 6. Caja fuerte

La caja fuerte contiene 2026-01-01 a 2026-12-13. Su acceso está bloqueado por código:

- **Bloqueo en el cargador de datos.** Cualquier petición cuyo rango toque la caja lanza un error de acceso, sea por fechas, por rangos que cruzan el límite o por cachés. Las pruebas intentan saltarse el bloqueo de varias formas.
- **Zonas bloqueadas.** El archivo de zonas tiene su hash en `zones.lock`. `marea zones verify` comprueba que coincide. Cambiarlo exige una entrada explícita en el registro.
- **Presupuesto.** Una sola apertura. Solo la consume un resultado (`apertura_resultado`): la solicitud la reserva para su candidato y no se admite otra. El registro muestra las aperturas usadas (`marea vault status`).
- **Apertura en dos pasos.** Con `marea vault open --candidato <etiqueta-git> --evaluador caja_v1 --motivo "..."`:
  1. La primera llamada registra la solicitud. El candidato debe estar congelado con una etiqueta git inmutable.
  2. Tras confirmar la solicitud en git y publicarla, la segunda llamada pide la frase de paso y ejecuta el evaluador.
- **Qué se evalúa.** Solo el candidato congelado y las líneas de referencia fijas. No se publica la tabla completa de candidatos.
- **Anclaje externo.** La solicitud debe estar en el remoto antes de ejecutarse.
- **Contaminación.** Si se modifica el modelo después de ver un resultado de la caja, esa caja se marca como contaminada para ese modelo.
- **Informe obligatorio.** El resultado se publica sea cual sea.

**Estado actual.** El mecanismo de apertura, su registro y el evaluador real `caja_v1` existen. La caja se abrió el 15/12/2026 (1 de 1) con `vivo-E7`; resultado al final de esta sección.

### Evaluador `caja_v1` (pre-registro)

Esta sección se escribió el 14/12/2026, antes de abrir la caja. Fija qué se ejecuta, qué cifras se publican y cómo se leen. Nada de esto se elige a la vista del resultado.

**Qué se ejecuta.**

- El candidato es una etiqueta git inmutable (previsto: `vivo-E7`, el campeón EXP-0008) con la configuración que le asigna `vivo/versiones.yaml` (`experimentos/E7.yaml`).
- El evaluador crea un `git worktree` del commit de la etiqueta y comprueba que su árbol es el de la solicitud. Después lanza un subproceso que importa **el código congelado del candidato**: previsores, planificador, simulador, banco y líneas.
- El candidato carga sus propias zonas, que deben ser idénticas a las bloqueadas.
- Recorre todos los días del examen (2026-01-01 a 2026-12-09, 343 días; ver «Enmienda 1») con el mismo camino que un experimento de Desarrollo:
  - decisión a las 14:00 de D−1 (hora de Madrid);
  - vistas por `available_at`;
  - reentrenamiento walk-forward con la cadencia de la configuración y solo datos anteriores a la decisión;
  - `banco-v1`;
  - simulación continua del estado (batería, frío, vehículos) desde el estado inicial del banco el 2026-01-01;
  - liquidación final al cerrar la caja.
- Corren las líneas A, B, C, C2, E y D. C\* es la más barata de C y C2 en el total de la caja, igual que en Desarrollo.
- **Cliente de la caja.** El consumo base y la flota usan la semilla secreta del rol `caja`, que solo existe dentro de la apertura (`MAREA_SEMILLA_SECRETA`). El consumo se genera en memoria para todo el histórico (desde 2021) y se sirve con el nombre de la serie de consumo, así que el candidato ve un único cliente coherente. No se guarda.
- **Modelos en memoria.** Los modelos se reentrenan en memoria con días de la caja anteriores a cada decisión. No se escribe ningún artefacto ni manifiesto de la caja.
- **Guarda de entrenamiento.** La guarda de procedencia de las etiquetas congeladas no contemplaba entrenar con la caja dentro de una apertura y habría detenido la evaluación en febrero. El subproceso calcula el hash de la guarda del candidato:
  - si es el de las etiquetas (`22f78f81…`), instala un adaptador de hash fijo (`61605428…`);
  - si es el de la guarda vigente, no instala nada;
  - si es otro, falla, y lo hace ya en la precomprobación.

  El adaptador solo cambia el **permiso** de rango: modelos en memoria, dentro de la apertura y nunca más allá del fin de la caja. En cualquier otro caso delega en la guarda original. Se declara en `parches` con los dos hashes. Una prueba con una caja sintética comprueba que los costes, los respaldos y los reentrenamientos son idénticos con el adaptador, con la guarda vigente y sin ninguna guarda.

**Qué se publica.** El informe se registra en `vault_log.jsonl`, se guarda en `reports/caja/<candidato>/informe.json` y contiene (todas las cifras finitas: `vault_log` rechaza NaN y ±inf):

| Campo | Qué es |
|---|---|
| `dias_evaluados` | Días puntuados. Deben ser los 343 del examen; si no, la evaluación falla |
| `comparador` | C o C2: la más barata en el total de la caja |
| `coste_eur_dia` | Coste medio diario de A, B, C, C2, E, D y C\*, sin liquidación final |
| `coste_total_con_liquidacion_eur` | Coste total de cada línea con la liquidación final |
| `ahorro_D_vs_Cstar_eur_dia` | Media de `d_t = coste(C*)_t − coste(D)_t`. Es la cifra principal |
| `ic95_ahorro_D_vs_Cstar_eur_dia` | IC al 95 % de esa media por bootstrap de bloques circulares de 7 y de 14 días. Usa la misma función, semilla y número de remuestreos (2.000) que la regla de promoción |
| `ahorro_E_vs_Cstar_eur_dia`, `fraccion_D_sobre_E` | Ahorro del oráculo y fracción capturada `ahorro(D)/ahorro(E)` |
| `dias_D_peor_que_Cstar` | Días con `coste(D) > coste(C*)` |
| `mensual` | Las mismas cifras por mes, con el C\* del total |
| `respaldos`, `ajustes_modelo`, `ve_incumplida_kwh` | Diagnóstico: cuartos con previsión de respaldo, reentrenamientos y energía de vehículos no entregada |
| `dias_sha256`, `dias_parquet` | Huella y ruta de `dias.parquet`, con los costes diarios de las seis líneas |
| `candidato`, `evaluador_commit`, `zonas_sha256`, `banco_sha256`, `datos_sha256`, `parches` | Procedencia |

**Cómo se lee.**

1. La cifra principal es `ahorro_D_vs_Cstar_eur_dia` con su IC.
2. El resultado confirma que el optimizador ahorra frente a C\* **solo si** el límite inferior del IC es mayor que cero con los dos tamaños de bloque (`ic_supera_cero_ambos_bloques`).
3. Si no lo es, se publica igual como resultado no concluyente o negativo.
4. La fracción capturada, el desglose mensual y los días peores son descriptivos. No se usan para reinterpretar el resultado principal ni para elegir otro modelo.
5. El cliente es hipotético y simulado. Los modelos del vivo ya entrenaron con 2026 (§8); el candidato evaluado aquí no.

**Fallos técnicos y reintentos (pre-registro).**

- La apertura se consume solo cuando el evaluador produce el informe (`apertura_resultado`).
- Si la evaluación falla por un error técnico **sin** producir informe, `apertura_fallida` registra solo el tipo de excepción y su ubicación (`archivo:función:línea`). Nunca registra el mensaje ni la representación del error, porque podrían llevar valores de la caja. No se muestra nada más.
- La misma solicitud se puede reintentar: mismo candidato, commit, árbol y evaluador, y mismo hash del código del evaluador (`evaluador_sha256`: `caja.py`, `caja_runner.py` y `stats.py`, registrado en la solicitud). Si ese código cambia, la solicitud ya no se puede ejecutar.
- **Huellas fijadas en la solicitud** (`huellas`). Un reintento, o una recuperación, solo corre si coinciden todas; si no, no se inicia nada y la solicitud sigue pendiente:
  - `arbol_candidato`: árbol git de la etiqueta;
  - `config`: ruta y sha256 de la configuración del candidato, leída del **árbol de la etiqueta**, y hash de la entrada de la etiqueta en `vivo/versiones.yaml`. Esa entrada se lee del commit `HEAD`, nunca del árbol de trabajo: la etiqueta no puede contener su propia entrada, que se añade después de congelarla;
  - `entradas`: manifiesto de las series que lee el candidato, del histórico (desde 2021) y de la caja. Es un hash por archivo, combinado en orden. Se hashean los bytes del archivo; la partición de diciembre de 2026 es la excepción, porque el vivo sigue añadiendo filas del puente a ese mes: de ella se hashean solo las filas anteriores al fin de la caja, en orden canónico. Nunca se muestran valores, solo el hash;
  - `semilla`: HMAC-SHA256 de `MAREA_SEMILLA_SECRETA` con una sal aleatoria guardada en la solicitud (nunca el secreto);
  - `perfil_sha256` (perfil de consumo) y `requirements_lock_sha256` (`requirements.lock` del evaluador).
- Cada intento queda en `vault_log.jsonl` (`apertura_iniciada` con su número de intento y, si falla, `apertura_fallida`).
- **Cerrojo de la caja.** Solicitar, ejecutar (toda la evaluación), cancelar, recuperar y cerrar un intento interrumpido toman el mismo cerrojo entre procesos y revalidan el estado dentro. Una cancelación lanzada mientras corre una evaluación espera y, si la evaluación produjo resultado, falla porque ya no hay solicitud pendiente.
- **Intento interrumpido.** Si un proceso muere a mitad, queda un `apertura_iniciada` sin cierre. Con el cerrojo tomado no puede haber otra evaluación en marcha, así que `marea vault open` lo registra primero como `apertura_fallida` de tipo `interrumpido` (también `marea vault interrumpido`, sin evaluar nada). No se puede cancelar una solicitud con un intento sin cerrar.
- **Entradas que cambian durante la evaluación.** Las huellas se vuelven a calcular al terminar y antes de `apertura_resultado`. Si alguna cambió (p. ej. una ingesta a mitad), se registra `apertura_fallida` de tipo `entradas_cambiadas`, con solo los nombres de las huellas afectadas y ninguna cifra. No hay resultado y la solicitud sigue pendiente.
- **Cancelar una solicitud** (`marea vault cancelar --motivo "..."`). Una solicitud pendiente sin `apertura_resultado` se puede cancelar, haya tenido o no intentos fallidos. Por ejemplo, cuando cambian las entradas y las huellas ya no coinciden. Se registra `solicitud_cancelada` con el motivo (obligatorio) y la lista de intentos previos (número, entrada iniciada y fallida, tipo de error). La reserva queda libre para una nueva solicitud, que sigue siendo la apertura 1 de 1.
  - **Por qué no es trampa.** Un intento fallido no expone ninguna cifra de la caja: solo se registran el tipo de error y su ubicación, nunca el mensaje ni valores. Así que cancelar no permite elegir candidato a la vista de un resultado. Si hubo resultado, la apertura ya está consumida y no se puede cancelar. Todo queda en el log encadenado: la solicitud, cada intento, la cancelación y su motivo.
- **Nada en disco antes de consumir la apertura.** El subproceso calcula todo en memoria y, al terminar, envía al padre por la tubería de su salida estándar el resumen y los bytes de `dias.parquet`. Mientras calcula, todo lo que imprime va a la salida de errores. Si falla dentro de una apertura, solo escribe el tipo de error y su ubicación. Si se mata al padre o al subproceso a mitad, no queda nada legible.
- **El log es la fuente de verdad.** El padre añade primero `apertura_resultado` con el informe completo y el sha256 de `dias.parquet`. Solo después escribe `reports/caja/<candidato>/` (cada archivo con escritura temporal y sustitución; una carpeta previa no bloquea nada).
- Si esa escritura falla, la apertura ya está consumida y el informe está en el log; se registra `publicacion_fallida` (tipo y ubicación). `marea vault recuperar` regenera los archivos **sin contar como apertura** y deja `apertura_recuperada` en el log:
  - si `dias.parquet` ya está con el sha256 registrado, solo restaura `informe.json` desde el log (no lee la caja ni pide la frase);
  - si no, pide la frase, exige las mismas huellas y el mismo código, y repite la evaluación (es determinista). Solo publica si `dias.parquet` da el sha256 registrado; si no, no publica nada y lo registra. El `informe.json` publicado es siempre el del log.

**Modelo de amenaza.**

- **Qué protege este mecanismo.** Errores y accidentes: abrir sin datos completos, cifras parciales en disco o en el log antes de consumir la apertura, un fallo técnico que gaste la única apertura, dos operaciones cruzadas, reintentos que cambian el examen (otro código, otra configuración, otras entradas, otra semilla) y elegir candidato a la vista de un resultado.
- **Qué no puede proteger.** A un operador local malicioso que se salte el CLI. Quien maneja la máquina puede leer `data/vault` directamente o ejecutar `caja_runner` a mano sobre la caja. Eso no se puede impedir en local. Ejecutar el evaluador o el runner sobre la caja fuera de `marea vault open` es una **apertura no registrada** y viola este protocolo.
- **Por qué aun así es detectable o no creíble.** La solicitud se ancla en el remoto público de GitHub antes de ejecutarse. El log está encadenado por hashes, así que no se puede reescribir sin que se note. El repositorio, el código del evaluador y las huellas son públicos, y cualquiera puede repetir la evaluación determinista y comprobar el sha256 de `dias.parquet`. Un resultado que no salga de ese camino, o un candidato retocado a la vista de la caja, no tiene respaldo en el log y no se puede presentar como resultado de la caja. La garantía final es la transparencia, no el secreto local.

**Datos incompletos: política fijada antes de abrir.**

- La evaluación exige la verdad completa de **todos** los días de la caja. Esto incluye precio OMIE en cuartos y meteorología observada ERA5 hora a hora. También exige las previsiones meteorológicas que usa el candidato.
- La comprobación la hace `caja.precomprobar`. Solo devuelve **pasa o falla** por fuente y el nombre de la comprobación que falla, nunca valores ni recuentos de valores. Comprueba, para cada fuente requerida:
  - cobertura de instantes día a día (metadatos);
  - columnas requeridas en todo el histórico desde 2021: las que leen el simulador, pvlib, la temperatura y los previsores, incluida la temperatura que usa el consumo LightGBM;
  - ausencia de nulos y NaN en esas columnas dentro de la caja, de ±inf y de tiempos nulos (`ts_utc`, `available_at`), como comprobaciones separadas;
  - alineación con la rejilla (cuartos en OMIE, horas en meteorología) y resolución de 15 minutos en OMIE;
  - disponibilidad en cada tau: el precio de D a las 14:00 de D−1 y las previsiones de D y D+1 (horizontes 1 y 2).
- Comprueba además el perfil de consumo (rejilla completa tipo de día × mes × cuarto y valores válidos), el secreto de la semilla y que se puede escribir en `reports/caja/`. Una carpeta previa del candidato no bloquea. Como cobertura solo devuelve fechas (último día completo por fuente), ningún recuento. Crea el worktree del candidato y verifica su árbol. Por último, comprueba que el código congelado importa, valida su configuración y tiene una guarda conocida.
- Con datos de Desarrollo de 2025, las comprobaciones pasan todas salvo la de resolución de OMIE, que era horario hasta octubre de 2025.
- Las previsiones que **solo** hacen de respaldo (ICON-EU de Zaragoza en E7) rellenan únicamente los huecos de la principal. Como la principal debe estar completa y disponible en cada tau, sus valores no llegan a usarse. Para ellas, **solo los NaN de valores** son aviso: un NaN de respaldo no rellena nada. Todo lo demás bloquea: rejilla, disponibilidad en cada tau, tiempos nulos, ±inf y columnas ausentes. A 14/12/2026, ICON-EU falló en la caja la comprobación de nulos o NaN, cuando aún incluía los tiempos. Con la separación nueva no se ha vuelto a pasar sobre la caja: lo dirá `marea vault precomprobar` antes de abrir.
- Corre en el paso 1 **antes** de registrar la solicitud: si falla, no se consume la apertura.
- Vuelve a correr en el paso 2 **antes** de `apertura_iniciada`: si falla, la solicitud queda pendiente y se puede reintentar.
- No se evalúa nunca un examen incompleto: deben estar los 343 días, de 2026-01-01 a 2026-12-09.
- `marea vault precomprobar --candidato <etiqueta>` dice si ya se puede abrir.

**Enmienda 1 (15/12/2026, antes de abrir).** El examen termina el **2026-12-09** en lugar del 2026-12-13.

- **Motivo.** La meteorología observada (ERA5) llega con unos días de retraso y el 15/12/2026 estaba completa hasta el 9 de diciembre. El autor del proyecto decidió no esperar a los cuatro días que faltaban.
- **Qué se sabía al decidirlo.** Ningún resultado de la caja: 0 aperturas, 0 solicitudes y ningún intento. La fecha final la marca el último día con datos completos.
- **Qué cambia.** Solo el último día que se puntúa: 343 días en lugar de 347. Candidato, comparador, métricas, criterio de lectura y número de aperturas son los mismos.
- **Qué no cambia.** La zona bloqueada sigue siendo 2026-01-01 a 2026-12-13. El evaluador no usa los días 10 a 13: al comprobar los archivos de diciembre descarta sus filas antes de cualquier cálculo. Tampoco se puntuarán después, porque la caja tiene una sola apertura.

**Cuándo se puede abrir.** Cuando `marea vault precomprobar` pase con la semilla secreta en el entorno.

**Resultado (15/12/2026, apertura 1 de 1, primer intento).** Candidato `vivo-E7`, 343 días, C\* = C2.

- Ahorro de D frente a C\*: **14,10 EUR/día** (coste de 20,87 frente a 34,96; −40 %).
- IC 95 %: [12,11; 16,12] con bloques de 7 días y [11,36; 16,81] con bloques de 14. Ambos por encima de cero: **cumple el criterio**.
- Descriptivo: 86 % del ahorro del oráculo, 9 días peores que C\* y ahorro medio positivo en los doce meses.
- El informe completo está en `registry/vault_log.jsonl` (`apertura_resultado`). Esta caja ya no puede dar evidencia confirmatoria de ningún otro modelo.

**Validación sin la caja.** `marea vault ensayo --candidato vivo-E7 --exp EXP-0008` ejecuta el mismo camino: worktree, subproceso con el código congelado y consumo generado en memoria con la semilla `dev`. Lo hace sobre un tramo de Desarrollo y compara los costes diarios con los registrados de EXP-0008. Solo muestra diferencias, nunca cifras en euros. Resultado del 14/12/2026:

- **Tramo 2024-03-07 a 2024-04-15**, mismo día de inicio que EXP-0008: las seis líneas coinciden exactamente en los 40 días (diferencia máxima 0,00 EUR/día; tolerancia 0,01).
- **Tramo 2025-11-01 a 2025-12-31**, comparando diciembre: C, C2, E y D coinciden exactamente. A y B difieren cada día, con una diferencia media de −0,02 y −0,06 EUR/día. Son termostatos con histéresis sin otra regla que los resincronice, y su fase depende del día de inicio de la simulación. Por eso una ejecución que empieza en otra fecha no reproduce sus días uno a uno. No afecta a C\*, D ni E.
- **Tramo completo 2025-01-01 a 2025-12-13** (347 días, la longitud de la caja), con el adaptador de la guarda instalado:
  - Comparando desde el 2 de enero, C, C2 y E coinciden exactamente en 346 días.
  - D coincide en 345 de los 346 días. Hay un único día fuera de tolerancia, con 0,09 EUR de diferencia (−0,0003 EUR/día de media). El primer día difiere en todas las líneas porque el estado inicial es distinto: EXP-0008 llegaba con el estado arrastrado desde marzo de 2024.
  - **El día de D fuera de tolerancia es el 2025-01-02** (−0,0949 EUR: el ensayo sale 0,09 EUR más barato que EXP-0008). Es el segundo día del tramo; la explicación más probable es el mismo arrastre de estado, aunque no se ha aislado. El plan de D para el día 2 se decide a las 14:00 del día 1 partiendo del estado a esa hora (batería, frío, vehículos). Ese estado viene del día 1, que en el ensayo arranca del estado inicial del banco y en EXP-0008 no. En C, C2 y E la diferencia de estado ya no se nota el día 2: coinciden exactamente desde el 2 de enero. D coincide exactamente desde el día 3 hasta el final. En la caja no hay nada equivalente: empieza siempre en el estado inicial del banco el 2026-01-01.
  - Hubo 26 reajustes de modelo (precio y consumo, cada mes), ningún cuarto de respaldo y unos 7 minutos (424 s; 420 s al repetirlo con el resultado por la tubería). El pico de memoria del subproceso fue de 0,49 GB en la primera ejecución y de 1,6 GB al repetirlo, con otras pruebas corriendo en paralelo.
  - En la caja se espera un orden de magnitud parecido. El tiempo máximo del subproceso es de 8 horas.

## 7. Congelación del banco y de las zonas

Antes de comparar modelos se fija el **banco de simulación** (`banco-v1`): simulador, tarifa, calendario, parámetros de batería, clientes, generador de consumo, regla C, regla C2 y regla de liquidación final. Cada parámetro lleva su fuente o se marca como supuesto con un rango de sensibilidad. El hash queda en `banco.lock` (`marea banco verify`).

Cambiar el banco después obliga a crear una nueva versión con entrada en el registro. Las comparaciones anteriores quedan marcadas como obsoletas.

Las **líneas de referencia** son:

- **C** (regla de instalador): batería gestionada con temporizadores y la tarifa de tiempo de uso, sin precios ni previsión.
- **C2** (regla con precios publicados): carga en los cuartos más baratos del día D y descarga en los más caros, usando los precios de D ya publicados y sin previsión.
- **C\*** es la mejor de C y C2 en cada periodo. El valor del optimizador se mide frente a C\*, no frente a la más débil.

## 8. Permiso de entrenamiento del periodo en vivo

El proceso en vivo puede **leer** la caja y el puente solo para entrenar y alimentar previsores: historia de consumo, retardos de precio y ventanas de entrenamiento de hasta 365 días. Este permiso está registrado como cambio de protocolo.

- Ningún plan, sello, exportación ni registro del vivo expone resultados sobre la caja.
- La puntuación del vivo no tiene este permiso, y su rango empieza en el periodo vivo.
- Un manifiesto escrito que toque la caja se rechaza.

**Limitación que se declara.** Los modelos del vivo aprenden de datos de 2026. Eso no da información sobre el futuro sellado, pero la caja deja de ser evidencia limpia para esos modelos. La apertura final de la caja, si se hace, debe declarar que los modelos del vivo ya entrenaron con esos datos.

## 9. Periodo en vivo

- **Decisiones diarias.** Un proceso programado genera, para cada versión congelada del modelo y para las líneas de referencia, el plan del día siguiente. Cada plan incluye la versión, el hash de los datos usados y la hora de decisión.
- **Todos los días cuentan.** Si el proceso falla o llega tarde, se usa el plan de respaldo fijado (regla C). Se publican la puntualidad y los fallos. Los reintentos usan el mismo corte de información de las 14:00.
- **Sellado.** El hash de cada plan se añade a un registro encadenado y se sube a la rama `sellos` del repositorio. El sellado debe ocurrir antes del corte (23:00 de D−1), antes de que existan los resultados del día. Un sellado tardío se marca y se aplica la regla C: el día cuenta igual.
- **Prueba de tiempo.** La hora de un commit de git la fija quien lo hace, así que no sirve como prueba. Cada entrada de sello lleva un sello de tiempo RFC 3161 de una autoridad pública (FreeTSA por defecto) sobre su hash, guardado en `tiempo/<día>/<versión>.tsr` de la rama `sellos`. La puntuación verifica la firma contra la raíz de la autoridad, versionada en `vivo/tsa/cacert.pem`, y que la hora firmada sea anterior al corte. Sin prueba, con prueba inválida o tardía, el día va a la regla C. Cualquiera puede comprobarlo con `openssl ts -verify -digest <hash> -in <tsr> -CAfile cacert.pem`.
- **Verificación.** `marea live verificar` comprueba la cadena de sellos y que cada plan coincide con su hash.
- **Versiones congeladas.** Cada versión se congela con una etiqueta git inmutable. Se puntúa solo desde su fecha de congelación. Una versión nueva no hereda días anteriores ni reescribe el pasado.
- **Versión corregida E7.1.** En `vivo-E7`, los previsores de consumo leían siempre la serie del cliente de desarrollo (`consumo_base_dev`), también en el vivo. Allí aprendían del cliente equivocado o fallaban si esa serie no existía. La etiqueta congelada no se cambia. `vivo-E7.1` es E7 con solo este arreglo: los previsores leen la serie del cliente que sirve la fuente de datos (`consumo_base_vivo` en el vivo). Usa la misma configuración y se puntúa solo desde su propia congelación. En desarrollo no cambia nada: EXP-0008 se reproduce igual. E1 no está afectada: su consumo es persistencia, que ya leía la serie del modo.
- **Estado inicial.** El planificador no conoce el estado de carga de medianoche ni el de frío y VE. Los estima simulando lo que queda del día D−1 con previsiones. El simulador de ejecución usa el estado real.
- **Puntuación.** Simulación continua con el estado de carga arrastrado de un día a otro, para evitar trampas al final de cada día.
- **Alcance del resultado.** Con pocas semanas de datos, el resultado es indicativo. No se extrapola a un año ni se comparan estaciones distintas.

## 10. Liquidación final

Solo se puntúan costes realizados. Al final de cada periodo evaluado, la energía almacenada en la batería y las obligaciones pendientes (carga de vehículos, deuda térmica del frío) se liquidan con una regla común fijada en el banco. El precio de referencia es la media de los últimos 7 días del periodo. La liquidación no es el valor terminal del planificador: el valor terminal forma parte del modelo, la liquidación no.

## 11. Procedencia de los artefactos

Todo artefacto ajustado (modelo, escalador, imputador, selección de variables, valor terminal, umbrales) guarda un manifiesto con el rango de datos usado, el hash de las entradas y el código. `marea provenance check` falla si un manifiesto es inválido o si su rango toca la caja. Las fechas de régimen y los umbrales elegidos a mano se registran con su motivo.

## 12. Registro encadenado

Cada entrada del registro incluye el hash de la anterior. `marea registry verify` comprueba la integridad de las cadenas. La tabla de resultados se genera desde el registro (`marea registry leaderboard`) y no se edita a mano.

## 13. Reglas que no se negocian

- Ningún dato con fecha de disponibilidad posterior a la decisión.
- Nunca se entrena ni se ajusta con la caja, salvo el permiso de la sección 8.
- Nunca se presenta el oráculo como resultado.
- Nunca se publica el mejor de N sin decir N.
- Los costes de desgaste, el rendimiento, los límites de carga y la compensación de excedentes siempre están activos.
- El cliente es hipotético y se dice siempre. Los resultados son de un cliente simulado, no de un cliente real.

## 14. Limitaciones del protocolo

El bloqueo protege contra el uso accidental o por inercia y deja constancia de cada apertura. No es criptográfico: los datos de precios son públicos y alguien con intención de hacer trampa podría descargarlos. Por eso la prueba definitiva es el periodo en vivo.

Más limitaciones en [limitaciones.md](limitaciones.md).

## 15. Historial de cambios del protocolo

- **Versión inicial (propuesta).** Zonas, reglas de promoción, caja fuerte con aperturas contadas y periodo en vivo.
- **Versión 2.** Tras una revisión externa adversarial del diseño. Cambios principales:
  - Dos tipos de evidencia: desarrollo exploratorio, y evidencia confirmatoria solo de la caja (una apertura) y del vivo. Se eliminaron el hito intermedio y la caja de reserva.
  - Banco de simulación congelado antes de comparar modelos.
  - Auditoría de datos limitada a metadatos en la caja.
  - Manifiestos de procedencia para todo artefacto ajustado.
  - Evaluador aislado para la caja, con anclaje externo previo.
  - Estado inicial estimado a las 14:00 de D−1; observaciones cortadas por instante efectivo.
  - Liquidación final común, puntuación solo de costes realizados.
  - Sellado del vivo sin selección de días y plan de respaldo.
  - Meteorología con trazabilidad de emisión y disponibilidad.
  - Tiempo en UTC, decisiones en hora de Madrid, pruebas de días de 23 y 25 horas.
  - Línea C2 añadida como referencia adicional.
  - Alcance: un cliente principal (mixto) y dos de sensibilidad.
- **Regla de promoción v2.** Ver sección 5.
- **Permiso de entrenamiento del vivo.** Ver sección 8.
- **Evaluador de la caja `caja_v1`.** Pre-registro en la sección 6, antes de abrir.

> Fe de erratas: algunas entradas y comentarios internos fechan las aprobaciones de Marco el 15/12/2026; se aprobaron el 14/12/2026. La marca de tiempo `ts_utc` del registro encadenado es la referencia (las entradas no se editan para no romper la cadena).
