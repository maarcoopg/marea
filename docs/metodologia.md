# Metodología

Este documento explica qué se simula, con qué reglas de referencia se compara, cómo se generan las previsiones y qué resultados ha dado hasta ahora cada variante. Las reglas de evaluación están en [protocolo.md](protocolo.md). Las fuentes de datos están en [DATA_SOURCES.md](../DATA_SOURCES.md).

## 1. El problema en lenguaje sencillo

- **Mercado diario (OMIE).** Cada día, hacia las 13:00, se publica el precio de la electricidad de las 24 horas del día siguiente, en tramos de 15 minutos desde octubre de 2025.
- **Contrato indexado.** El cliente paga ese precio más peajes, cargos y un margen del comercializador. Con precio fijo no habría arbitraje de mercado: la batería solo ganaría dinero moviendo energía entre periodos de la tarifa.
- **Tarifa 3.0TD.** Tarifa de acceso para potencias contratadas de más de 15 kW. Divide el año y el día en seis periodos (P1 el más caro, P6 el más barato). Los peajes y cargos por kWh cambian por periodo, así que el precio que ve la batería no es el precio de OMIE.
- **Autoconsumo con excedentes.** La FV consume primero en la nave. Lo que sobra se vierte y se compensa, como máximo, hasta anular el término de energía del mes. Por eso conviene consumir la energía solar en la propia nave.
- **Batería.** Compra energía barata (o solar sobrante) y la gasta cuando es cara. Tiene pérdidas de ida y vuelta, límites de potencia, un rango de carga y un coste de desgaste por kWh que pasa por ella.
- **Cargas flexibles.** Las furgonetas eléctricas cargan en cuanto les conviene dentro de su ventana de conexión. La cámara de frío puede enfriar de más cuando la energía es barata. Requieren solo mover consumo, no inversión.

### Qué se decide, cuándo y con qué información

Cada día D se decide el día D−1 a las 14:00. A esa hora el precio de D ya está publicado: no se prevé. Sí hay que prever:

- la producción FV y el consumo de D;
- los precios de D+1, que sirven para valorar la energía que queda en la batería al final de D.

Por eso la previsión de precio de este proyecto no es "el precio de mañana": es el valor de la energía almacenada al cierre del día.

## 2. Líneas de referencia

Todas las líneas se simulan con el mismo simulador, la misma tarifa, el mismo calendario y la misma física.

| Línea | Qué hace |
|---|---|
| **A** | Sin FV ni batería. Lo que pagaría la nave con su consumo |
| **B** | Solo FV, sin batería |
| **C** | FV y batería con una regla simple de instalador: temporizadores y tarifa de tiempo de uso. Sin precios ni previsión |
| **C2** | Como C, pero usa los precios de D ya publicados: carga los 7 cuartos de hora más baratos del día y descarga en los 16 más caros, siempre que compense el desgaste. Sin previsión |
| **C\*** | La mejor de C y C2 en cada periodo. Es el comparador de referencia |
| **D** | Optimizador con previsiones reales. Es el candidato |
| **E** | Optimizador con previsiones perfectas (oráculo del horizonte). Es un techo de referencia |
| **E_fv**, **E_precio** | Oráculos parciales: solo la FV perfecta, o solo el precio perfecto. Son diagnóstico |

Medidas:

- **Ahorro de D** = coste(C\*) − coste(D). Euros por día.
- **Fracción capturada** = ahorro(D) / ahorro(E). Se publica siempre junto con el ahorro en euros, nunca sola.

Esto explica el valor del optimizador frente a una regla que ya conoce los precios de D. El ahorro frente a A mezcla el mérito de la FV con el del optimizador y no se usa para evaluar el optimizador.

## 3. Cliente simulado

El cliente principal es **mixto**: una nave con cámara de frío y una flota de tres furgonetas. Hay otros dos clientes de sensibilidad (solo frío, solo flota). Todos son hipotéticos y simulados.

Parámetros del banco `banco-v1` del cliente mixto (los valores marcados como supuesto tienen rango de sensibilidad):

| Elemento | Valor |
|---|---|
| Ubicación | Zaragoza |
| FV | 90 kWp, inversor de 80 kW, pérdidas del 14 % (supuesto) |
| Batería | 215 kWh, 108 kW en AC, carga entre el 10 % y el 90 %, eficiencia de ida y vuelta del 88 % (supuesto), desgaste de 0,06 EUR por kWh descargado (supuesto) |
| Consumo base | Perfil de 15 minutos con media de 6,3 kW (unos 55 MWh/año) |
| Cámara de frío | Consigna de 2 °C, límites de 0,5 a 3,5 °C, compresor de 40 kW, cargas internas fijas y en laborable |
| Flota | 3 furgonetas de 60 kWh, cargador de 11 kW, llegada y salida con distribución de horas y energía requerida |
| Potencia contratada | Entre 70 y 100 kW |

**Consumo sintético.** La forma del perfil viene de perfiles medidos en plantas industriales alemanas (KIT) y de contadores españoles no residenciales (GoiEner). Los valores los genera el código con una semilla fija. No es un consumo medido en ninguna nave.

## 4. Simulador de ejecución

El simulador aplica una consigna de potencia a la nave con la FV y el consumo **realizados**, recorta lo físicamente imposible y cubre la diferencia con la red.

- **Paso temporal:** 15 minutos. Las horas se convierten a cuartos conservando la energía.
- **Estado continuo:** el estado de carga y el de la cámara se arrastran de un día a otro. No se reinicia la batería cada día.
- **Restricciones:** no importar y exportar a la vez; el vertido de la batería está prohibido; límites de potencia contratada; límites de vertido.
- **Excedentes:** compensación simplificada con cierre mensual, que aplica el tope sobre lo realizado en el mes.
- **Liquidación final:** la energía almacenada y las deudas pendientes (carga de VE, deuda térmica del frío) se valoran con la misma regla para todas las líneas. Ver [protocolo.md §10](protocolo.md#10-liquidación-final).

Solo se puntúa lo realizado. El repositorio incluye pruebas de la física del simulador y del manejo del tiempo.

## 5. Planificador y previsores

### Planificador MILP

El planificador decide el plan del día D con una formulación lineal en Pyomo, resuelta con HiGHS:

- Variables por cuarto de hora: importación, exportación, carga y descarga de la batería, energía almacenada, FV usada, potencia de frío, temperatura de la cámara y potencia de cada sesión de carga de furgoneta.
- Objetivo: coste de importar, menos ingresos por excedentes, más desgaste, más penalizaciones, menos valor terminal de la energía almacenada, la deuda del frío y las cargas pendientes.
- El valor terminal es un precio fijado a partir de la media de precios de compra previstos en la última ventana. Un candidato (E6) usa un cuantil de esa ventana en lugar de la media.
- Solo se usan binarias donde la relajación lineal podría hacer algo que el simulador no permite: importar y verter a la vez, y el modo de la batería.
- La ventana de decisión es D y D+1. Solo se resuelve D; D+1 aporta visión de futuro.
- El estado inicial de D se estima con lo que queda del día D−1 con previsiones, porque a las 14:00 no se conoce el estado real.

### Previsores

| Previsor | Qué prevé | Variantes |
|---|---|---|
| Precio | Precio horario de D+1 | Persistencia (último día publicado); LightGBM horario con lags publicados, calendario y meteorología prevista de cuatro puntos de España, reentrenado cada mes con 365 días de historia |
| FV | Producción de D | Cadena pvlib con radiación prevista (ECMWF IFS 0,25° Zaragoza, respaldo ICON-EU); corrección LightGBM sobre el residuo (E4, descartada) |
| Temperatura exterior | Temperatura de D | Meteorología prevista (la misma fuente que la FV) |
| Consumo | Perfil de D | Persistencia de la semana anterior; mismo tipo de día (laborable, sábado, domingo o festivo, con festivos de España y Aragón); LightGBM con perfil estacional, calendario y meteorología prevista |

Notas sobre la meteorología:

- Las previsiones con fecha de emisión (Open-Meteo Previous Runs) existen desde 2024. Las evaluaciones usan previsiones reales con su fecha de emisión, no reconstrucciones.
- La emisión que se usa es la más reciente que se puede demostrar publicada a las 14:00 de D−1. Si no se puede demostrar, se usa un respaldo y se declara.
- Los hiperparámetros de LightGBM son los de otro proyecto del autor y constan en cada configuración.

### Previsor perfecto

Para los oráculos, el previsor perfecto devuelve el valor realizado. Es una herramienta de diagnóstico, no un candidato.

## 6. Diagnóstico de oráculos parciales

Un oráculo parcial sustituye una sola previsión por el valor realizado y mantiene el resto de la configuración E1. Sirve para saber qué previsión limita más el resultado. **No es un resultado del proyecto, no cuenta en N y no es un candidato.**

Cifras del registro (configuración E1, commit `869903bf1e`, Desarrollo):

| Variante perfecta | Ahorro Dev-A (EUR/día) | Ahorro Dev-B (EUR/día) | Fracción vs E |
|---|---:|---:|---:|
| Ninguna (referencia E1) | 7,52 | 8,68 | 79,9 % |
| FV | 7,97 | 9,05 | 84,0 % |
| Precio | 8,36 | 9,23 | 86,6 % |
| Consumo | 7,72 | 8,92 | 82,2 % |
| Series (variante `series`) | 9,38 | 10,49 | 98,0 % |

Por separado, la previsión de precio es la que más eleva la fracción capturada (de 79,9 % a 86,6 %), seguida de la FV (84,0 %). El consumo perfecto la mueve menos (82,2 %). Según este diagnóstico, el margen actual del diseño está más en el precio que en la FV o el consumo.

## 7. Resultados de los candidatos

Las cifras de la tabla de [../README.md](../README.md#resultado-principal) son del registro. Algunas lecciones de la serie, en orden:

- **Previsión de precio con LightGBM (E3).** Bajó el MAE de precio de D+1 de 19,5 a 17,6 EUR/MWh y sumó unos 0,27 EUR/día frente a E1. Fue el mayor avance en euros de la serie.
- **Consumo con LightGBM (E5, E7).** Bajó el error relativo del consumo de 0,157 a 0,132. Según la configuración de E7, sumó unos 0,025 EUR/día sobre E4.
- **Corrección LightGBM de la FV (E4).** Empeoró la FV (error relativo de 0,120 a 0,127 y sesgo de −0,005 a +0,008) y los euros. Se descartó. La decisión de excluirla de E7 se tomó antes de ejecutar E7, con los resultados de E4 ya conocidos.
- **Perfil de consumo por tipo de día (E2).** Mejora pequeña (0,066 EUR/día), por debajo del efecto mínimo de la regla v1.
- **Valor terminal por cuantil (E6).** Efecto de 0,209 EUR/día, por debajo del mínimo de la regla v1.
- **Más puntos de viento (E8).** Bajó el MAE de precio a 16,9 EUR/MWh, pero el efecto de 0,071 EUR/día quedó por debajo del mínimo de la regla v2 (0,085). Un menor error de precio no basta para ganar en euros.

Conclusión provisional: en este diseño, la mejora en euros frente a C\* es modesta, del orden de 8 EUR/día en el cliente mixto. La cifra exacta depende de la regla de referencia, del cliente y del periodo. No se extrapola a un año.

## 8. Reproducibilidad

El comando `marea exp verify` vuelve a ejecutar un experimento registrado con el código actual y compara las cifras. Las verificaciones de EXP-0001 a EXP-0004 coinciden con el registro, con diferencias máximas de 0,0000 EUR/día en las líneas de referencia y en el candidato. Estas verificaciones no cuentan en N.

Cómo reproducir los comandos está en el [README](../README.md#cómo-reproducir).

## 9. Lecciones del proceso

- **Un error de previsión menor no garantiza más euros.** E8 y E4 lo demuestran.
- **La regla de promoción debe ser proporcional al techo.** Con un suelo de 0,5 EUR/día, ninguna mejora individual podía ser promovida, porque el diagnóstico limitaba la mejora posible a unos 0,7 EUR/día. El cambio a v2 se declara en [protocolo.md §5](protocolo.md#5-promoción-de-un-campeón).
- **Contar los candidatos desde el principio.** N se publica en todas las tablas. En la última promoción, el SPA descriptivo da p = 0,0150 con 8 candidatos frente al campeón. Es una cifra informativa, no una puerta de decisión.
- **Las referencias son fijas.** Las líneas C y C2 no dependen del candidato. Se calculan una vez por periodo y se guardan con el hash del banco y de los datos, para que cualquier cambio las invalide.
