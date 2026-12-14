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
- **Presupuesto.** Una sola apertura. El registro muestra las aperturas usadas (`marea vault status`).
- **Apertura en dos pasos.** Con `marea vault open --candidato <etiqueta-git> --motivo "..."`:
  1. La primera llamada registra la solicitud. El candidato debe estar congelado con una etiqueta git inmutable.
  2. Tras confirmar la solicitud en git y publicarla, la segunda llamada pide la frase de paso y ejecuta el evaluador.
- **Qué se evalúa.** Solo el candidato congelado y las líneas de referencia fijas. No se publica la tabla completa de candidatos.
- **Anclaje externo.** La solicitud debe estar en el remoto antes de ejecutarse.
- **Contaminación.** Si se modifica el modelo después de ver un resultado de la caja, esa caja se marca como contaminada para ese modelo.
- **Informe obligatorio.** El resultado se publica sea cual sea.

**Estado actual.** El mecanismo de apertura y su registro existen. El evaluador real, que reproducirá la caja día a día con revelación causal de las observaciones, **todavía no está implementado**: el código incluye solo un evaluador de prueba. Por tanto, la caja no se ha abierto (0 de 1).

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

> Fe de erratas: algunas entradas y comentarios internos fechan las aprobaciones de Marco el 15/12/2026; se aprobaron el 14/12/2026. La marca de tiempo `ts_utc` del registro encadenado es la referencia (las entradas no se editan para no romper la cadena).
