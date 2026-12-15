# Limitaciones y atribución de datos

Este documento recoge lo que los resultados **no** permiten afirmar. Complementa las declaraciones de [protocolo.md](protocolo.md) y de [metodologia.md](metodologia.md).

## 1. Limitaciones del cliente y del caso

- **Cliente hipotético y simulado.** La nave de Zaragoza no existe. Sus parámetros son supuestos declarados en el banco de simulación, con fuente cuando la hay.
- **Consumo sintético.** Se genera con perfiles de plantas industriales y de contadores no residenciales, con semilla fija. No se ha medido en ninguna instalación real.
- **Parámetros de batería y de costes.** La eficiencia, el desgaste por kWh, la ventana de carga y el tamaño de la cámara de frío son supuestos con rango de sensibilidad. Los resultados pueden cambiar con esos parámetros.
- **Regulación de referencia.** La tarifa 3.0TD, el calendario de periodos, la compensación simplificada de excedentes y el régimen de 15 minutos están documentados en el banco. Antes de usar cifras para decisiones reales, deben contrastarse con la norma publicada.
- **Euros parciales.** Los ahorros excluyen impuestos, término de potencia, peajes y cargos fijos, y no incluyen servicios de ajuste ni intradiario.
- **Un cliente principal.** Los resultados se refieren al cliente mixto. Los clientes de sensibilidad solo sirven para comprobar la coherencia.
- **Degradación simplificada.** El desgaste es un coste lineal por kWh descargado. No modela el envejecimiento detallado de la batería.

## 2. Limitaciones de la evaluación

- **Desarrollo es exploratorio.** Se probaron nueve candidatos sobre los mismos datos de desarrollo. Aunque N se publica, el campeón tiene un sesgo de selección que las cifras de desarrollo no eliminan. El SPA se publica como descriptivo.
- **Cambio de la regla de promoción.** La regla v2 se registró después de ver los resultados de E0 a E6 y del diagnóstico de oráculos. Se declara en [protocolo.md §5](protocolo.md#5-promoción-de-un-campeón).
- **Caja fuerte ya gastada.** Se abrió una vez el 15/12/2026 (protocolo, sección 6). Confirma el ahorro de `vivo-E7` frente a C\* en 2026 con un cliente simulado. No demuestra el mismo ahorro en otros años ni en una nave real, y no sirve para evaluar otros modelos.
- **Caja usada para entrenar el vivo.** Los modelos del periodo en vivo aprenden de datos de 2026. Cualquier apertura final de la caja debe declarar este hecho ([protocolo.md §8](protocolo.md#8-permiso-de-entrenamiento-del-periodo-en-vivo)).
- **Bloqueo no criptográfico.** Los precios de OMIE son públicos. El bloqueo protege contra el uso accidental y deja constancia de cada apertura, pero no impide descargar datos públicos con intención de hacer trampa. Por eso la prueba definitiva es el periodo en vivo.
- **Periodo en vivo pendiente.** Empieza con el primer día sellado, con objetivo el 4 de enero de 2027. Con pocas semanas de datos, el resultado es indicativo y no se extrapola a un año.
- **Fallo corregido en el consumo del vivo.** La versión congelada `vivo-E7` prevé el consumo del vivo con la historia del cliente de desarrollo, no con la del cliente vivo. Se corrige en una versión nueva, `vivo-E7.1`, que solo se puntúa desde su congelación ([protocolo.md §9](protocolo.md#9-periodo-en-vivo)).
- **Estado inicial estimado.** A las 14:00 de D−1 no se conoce el estado real de la batería, la cámara ni los vehículos. El planificador lo estima; el simulador usa el real.
- **Desarrollo incluye un evento anómalo.** El apagón del 28 de abril de 2025 y el modo de operación reforzado posterior están en desarrollo. Se conservan y se marcan como evento a verificar.
- **Sin evaluación de 2022.** La crisis de precios de 2022 está solo en pre-entrenamiento. No se presentan cifras de ese año.

## 3. Limitaciones de los datos

- **Previsiones meteorológicas desde 2024.** Las previsiones con fecha de emisión existen desde marzo de 2024. El periodo de desarrollo empieza el 7 de marzo de 2024 por ese motivo. Antes solo se entrena.
- **Meteorología real con retraso.** La reanálisis ERA5 llega con unos 6 días de retraso. Se usa para puntuar, nunca para decidir.
- **ESIOS descartado para decisiones.** Las previsiones de demanda, eólica y FV de REE no informan de la hora de publicación de cada valor. Con la regla conservadora, no estarían disponibles a las 14:00 de D−1. No se usan en las decisiones.
- **Una sola fuente de meteorología para la FV.** Todas las comparaciones de FV usan el mismo modelo meteorológico y la misma cadena de cálculo, por lo que el error de FV no se contrasta con otra fuente.

## 4. Lo que el proyecto no hace

- No predice el precio de la electricidad; prevé lo necesario para valorar la energía almacenada.
- No ofrece asesoramiento energético, financiero ni de contratación.
- No calcula un periodo de recuperación de la inversión.
- No modela el mercado intradiario ni los servicios de ajuste.
- No evalúa a varios clientes reales ni a ninguna instalación.

## 5. Atribución de datos

Los datos no se redistribuyen en este repositorio. El código descarga las fuentes con `marea data fetch` y los resultados publicados son agregados derivados. La lista completa de fuentes, licencias y citas está en [DATA_SOURCES.md](../DATA_SOURCES.md). Resumen:

| Fuente | Uso | Condiciones |
|---|---|---|
| OMIE, mercado diario | Precios horarios y de 15 minutos de España y Portugal | Información pública de uso libre si se respeta su contenido original. Citada como OMIE - Operador del Mercado Ibérico de Energía, Polo Español |
| Open-Meteo (Archive, Previous Runs, Historical Forecast) | Radiación, temperatura y previsiones con fecha de emisión | Datos CC BY 4.0. La API gratuita es solo para uso no comercial; un uso comercial exige suscripción |
| ERA5 (Copernicus, a través de Open-Meteo) | Radiación y temperatura reales para puntuar | Datos modificados de Copernicus Climate Change Service (ERA5). Sujeto a las condiciones de Copernicus |
| ECMWF IFS y DWD ICON-EU (a través de Open-Meteo) | Modelos de origen de las previsiones | CC BY 4.0 |
| KIT (Zenodo) | Perfiles de carga industriales alemanes, para dar forma al consumo sintético | CC BY 4.0 |
| GoiEner (Zenodo) | Contadores horarios españoles no residenciales, para dar forma al consumo sintético | Se trata como CC BY-SA hasta aclarar la licencia. Identificadores anonimizados; no se intenta reidentificar |
| Calendario de festivos (paquete `holidays`) | Tipo de día en España y Aragón | MIT |
| pvlib python | Modelo de producción FV | BSD-3-Clause |

Citas para uso en publicaciones: ver [DATA_SOURCES.md](../DATA_SOURCES.md).

Si el proyecto se usara con fines comerciales, la API gratuita de Open-Meteo dejaría de ser válida y habría que sustituirla por una fuente con licencia comercial.
