# Auditoría de datos (Fase 1)

Generado el 2026-12-14T13:17:16Z con `marea data audit`. Zonas: `zonas-v1-borrador`.

Reglas: los valores solo se analizan en pre-entrenamiento y Desarrollo. De la caja (2026-01-01 a 2026-12-13) y del puente (2026-12-14 a 2027-01-03) solo hay conteos de filas e instantes, leídos con `loader.cobertura` (únicamente la columna `ts_utc`).

## 1. Cobertura por serie y zona

| serie | zona | dias | dias_con_datos | primero | ultimo | filas | dias_sin_datos |
|---|---|---|---|---|---|---|---|
| consumo_base_dev | pre_entrenamiento | 1095 | 1095 | 2021-01-01 | 2023-12-31 | 105120 | - |
| consumo_base_dev | desarrollo | 731 | 731 | 2024-01-01 | 2025-12-31 | 70176 | - |
| consumo_base_dev | caja | 347 | 0 | - | - | 0 | 2026-01-01..2026-12-13 |
| consumo_base_dev | puente | 2 | 0 | - | - | 0 | 2026-12-14..2026-12-15 |
| meteo_hf__ecmwf_ifs__zaragoza | pre_entrenamiento | 1095 | 730 | 2022-01-01 | 2023-12-31 | 17520 | 2021-01-01..2021-12-31 |
| meteo_hf__ecmwf_ifs__zaragoza | desarrollo | 731 | 731 | 2024-01-01 | 2025-12-31 | 17544 | - |
| meteo_hf__ecmwf_ifs__zaragoza | caja | 347 | 0 | - | - | 0 | 2026-01-01..2026-12-13 |
| meteo_hf__ecmwf_ifs__zaragoza | puente | 2 | 0 | - | - | 0 | 2026-12-14..2026-12-15 |
| meteo_prev__ecmwf_ifs025__badajoz | pre_entrenamiento | 1095 | 0 | - | - | 0 | 2021-01-01..2023-12-31 |
| meteo_prev__ecmwf_ifs025__badajoz | desarrollo | 731 | 697 | 2024-02-04 | 2025-12-31 | 50112 | 2024-01-01..2024-02-03 |
| meteo_prev__ecmwf_ifs025__badajoz | caja | 347 | 347 | 2026-01-01 | 2026-12-13 | 24984 | - |
| meteo_prev__ecmwf_ifs025__badajoz | puente | 2 | 1 | 2026-12-14 | 2026-12-14 | 72 | 2026-12-15 |
| meteo_prev__ecmwf_ifs025__madrid | pre_entrenamiento | 1095 | 0 | - | - | 0 | 2021-01-01..2023-12-31 |
| meteo_prev__ecmwf_ifs025__madrid | desarrollo | 731 | 697 | 2024-02-04 | 2025-12-31 | 50112 | 2024-01-01..2024-02-03 |
| meteo_prev__ecmwf_ifs025__madrid | caja | 347 | 347 | 2026-01-01 | 2026-12-13 | 24984 | - |
| meteo_prev__ecmwf_ifs025__madrid | puente | 2 | 1 | 2026-12-14 | 2026-12-14 | 72 | 2026-12-15 |
| meteo_prev__ecmwf_ifs025__sevilla | pre_entrenamiento | 1095 | 0 | - | - | 0 | 2021-01-01..2023-12-31 |
| meteo_prev__ecmwf_ifs025__sevilla | desarrollo | 731 | 697 | 2024-02-04 | 2025-12-31 | 50112 | 2024-01-01..2024-02-03 |
| meteo_prev__ecmwf_ifs025__sevilla | caja | 347 | 347 | 2026-01-01 | 2026-12-13 | 24984 | - |
| meteo_prev__ecmwf_ifs025__sevilla | puente | 2 | 1 | 2026-12-14 | 2026-12-14 | 72 | 2026-12-15 |
| meteo_prev__ecmwf_ifs025__zaragoza | pre_entrenamiento | 1095 | 0 | - | - | 0 | 2021-01-01..2023-12-31 |
| meteo_prev__ecmwf_ifs025__zaragoza | desarrollo | 731 | 697 | 2024-02-04 | 2025-12-31 | 50112 | 2024-01-01..2024-02-03 |
| meteo_prev__ecmwf_ifs025__zaragoza | caja | 347 | 347 | 2026-01-01 | 2026-12-13 | 24984 | - |
| meteo_prev__ecmwf_ifs025__zaragoza | puente | 2 | 1 | 2026-12-14 | 2026-12-14 | 72 | 2026-12-15 |
| meteo_prev__icon_eu__zaragoza | pre_entrenamiento | 1095 | 0 | - | - | 0 | 2021-01-01..2023-12-31 |
| meteo_prev__icon_eu__zaragoza | desarrollo | 731 | 713 | 2024-01-19 | 2025-12-31 | 51228 | 2024-01-01..2024-01-18 |
| meteo_prev__icon_eu__zaragoza | caja | 347 | 347 | 2026-01-01 | 2026-12-13 | 24984 | - |
| meteo_prev__icon_eu__zaragoza | puente | 2 | 1 | 2026-12-14 | 2026-12-14 | 72 | 2026-12-15 |
| meteo_real__zaragoza | pre_entrenamiento | 1095 | 1095 | 2021-01-01 | 2023-12-31 | 26280 | - |
| meteo_real__zaragoza | desarrollo | 731 | 731 | 2024-01-01 | 2025-12-31 | 17544 | - |
| meteo_real__zaragoza | caja | 347 | 342 | 2026-01-01 | 2026-12-08 | 8208 | 2026-12-09..2026-12-13 |
| meteo_real__zaragoza | puente | 2 | 0 | - | - | 0 | 2026-12-14..2026-12-15 |
| omie_precio | pre_entrenamiento | 1095 | 1095 | 2021-01-01 | 2023-12-31 | 26280 | - |
| omie_precio | desarrollo | 731 | 731 | 2024-01-01 | 2025-12-31 | 24171 | - |
| omie_precio | caja | 347 | 347 | 2026-01-01 | 2026-12-13 | 33312 | - |
| omie_precio | puente | 2 | 2 | 2026-12-14 | 2026-12-15 | 192 | - |

## 2. OMIE: días de 23/25 h, días incompletos y paso a 15 min

Esperado: 23/24/25 periodos horarios hasta el 30/09/2025 y 92/96/100 cuartos desde el 01/10/2025. `instantes` = periodos guardados.

| dia | zona | instantes | esperados | resolucion_min |
|---|---|---|---|---|
| 2021-03-28 | pre_entrenamiento | 23 | 23 | 60.0 |
| 2021-10-31 | pre_entrenamiento | 25 | 25 | 60.0 |
| 2022-03-27 | pre_entrenamiento | 23 | 23 | 60.0 |
| 2022-10-30 | pre_entrenamiento | 25 | 25 | 60.0 |
| 2023-03-26 | pre_entrenamiento | 23 | 23 | 60.0 |
| 2023-10-29 | pre_entrenamiento | 25 | 25 | 60.0 |
| 2024-03-31 | desarrollo | 23 | 23 | 60.0 |
| 2024-10-27 | desarrollo | 25 | 25 | 60.0 |
| 2025-03-30 | desarrollo | 23 | 23 | 60.0 |
| 2025-10-26 | desarrollo | 100 | 100 | 15.0 |
| 2026-03-29 | caja | 92 | 92 | 15.0 |
| 2026-10-25 | caja | 100 | 100 | 15.0 |

Transición a 15 minutos:

| dia | zona | instantes | esperados | resolucion_min |
|---|---|---|---|---|
| 2025-09-29 | desarrollo | 24 | 24 | 60.0 |
| 2025-09-30 | desarrollo | 24 | 24 | 60.0 |
| 2025-10-01 | desarrollo | 96 | 96 | 15.0 |
| 2025-10-02 | desarrollo | 96 | 96 | 15.0 |

Regla de disponibilidad: `available_at` = 13:00 Europe/Madrid de D-1 (estimada; decisión a las 14:00).

## 3. Meteo: qué emisión está disponible a las 14:00 de D-1 (solo Desarrollo)

Previous Runs da, para cada hora objetivo t, el valor previsto N días antes (`previous_dayN`). Emisión estimada = floor_6h(etiqueta) - N días. Regla causal elegida (conservadora): se suma una incertidumbre de 6 h a la emisión y un retraso de publicación de 8 h; `available_at` = emisión + 14 h. En el corte de las 14:00 de D-1 (12:00 o 13:00 UTC) solo son visibles corridas iniciadas hasta las 00 UTC de D-1 en el peor caso, así que casi todo D sale de `previous_day2` y la primera hora local de D de `previous_day1`.

| serie | primer_dia_con_previsión | dias_dev_con_previsión | dias_completos(>=23 h) | plazo_1_% | plazo_2_% | plazo_3_% | antelación_mínima_h |
|---|---|---|---|---|---|---|---|
| meteo_prev__ecmwf_ifs025__badajoz | 2024-03-07 | 665 | 664 | 2.6 | 97.4 | 0.0 | 28.0 |
| meteo_prev__ecmwf_ifs025__madrid | 2024-03-07 | 665 | 664 | 2.6 | 97.4 | 0.0 | 28.0 |
| meteo_prev__ecmwf_ifs025__sevilla | 2024-03-07 | 665 | 664 | 2.6 | 97.4 | 0.0 | 28.0 |
| meteo_prev__ecmwf_ifs025__zaragoza | 2024-03-07 | 665 | 664 | 2.6 | 97.4 | 0.0 | 28.0 |
| meteo_prev__icon_eu__zaragoza | 2024-01-20 | 712 | 711 | 2.5 | 97.5 | 0.0 | 28.0 |

Comprobación con el cargador (`as_of(corte).get(latest=True)`) en días sueltos:

| serie | dia | corte_utc | horas | plazos | coincide_con_vectorizado |
|---|---|---|---|---|---|
| meteo_prev__ecmwf_ifs025__badajoz | 2024-06-15 | 2024-06-14T12:00:00Z | 24 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__badajoz | 2025-01-15 | 2025-01-14T13:00:00Z | 24 | 2 | True |
| meteo_prev__ecmwf_ifs025__badajoz | 2025-10-26 | 2025-10-25T12:00:00Z | 25 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__madrid | 2024-06-15 | 2024-06-14T12:00:00Z | 24 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__madrid | 2025-01-15 | 2025-01-14T13:00:00Z | 24 | 2 | True |
| meteo_prev__ecmwf_ifs025__madrid | 2025-10-26 | 2025-10-25T12:00:00Z | 25 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__sevilla | 2024-06-15 | 2024-06-14T12:00:00Z | 24 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__sevilla | 2025-01-15 | 2025-01-14T13:00:00Z | 24 | 2 | True |
| meteo_prev__ecmwf_ifs025__sevilla | 2025-10-26 | 2025-10-25T12:00:00Z | 25 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__zaragoza | 2024-06-15 | 2024-06-14T12:00:00Z | 24 | 1/2 | True |
| meteo_prev__ecmwf_ifs025__zaragoza | 2025-01-15 | 2025-01-14T13:00:00Z | 24 | 2 | True |
| meteo_prev__ecmwf_ifs025__zaragoza | 2025-10-26 | 2025-10-25T12:00:00Z | 25 | 1/2 | True |
| meteo_prev__icon_eu__zaragoza | 2024-06-15 | 2024-06-14T12:00:00Z | 24 | 1/2 | True |
| meteo_prev__icon_eu__zaragoza | 2025-01-15 | 2025-01-14T13:00:00Z | 24 | 2 | True |
| meteo_prev__icon_eu__zaragoza | 2025-10-26 | 2025-10-25T12:00:00Z | 25 | 1/2 | True |

### Contraste de la regla de emisión con corridas sueltas

Se compara `previous_dayN` de ecmwf_ifs025 con corridas concretas de ecmwf_ifs (HRES, Single Runs API) bajo cada hipótesis de emisión, en dos ventanas de Desarrollo. Al ser rejillas distintas el error nunca es cero: es una prueba comparativa. Rango 1 = la hipótesis con menor error.

| hipótesis | rango_medio | victorias |
|---|---|---|
| floor6(t) - N d (regla) | 1.33 | 9 |
| floor12(t) - N d | 2.5 | 1 |
| regla + 6 h | 3.25 | 1 |
| regla - 6 h | 3.75 | 0 |
| regla + 12 h | 5.08 | 0 |
| regla - 12 h | 5.08 | 1 |

<details><summary>Detalle por ventana, variable y plazo</summary>


| ventana | variable | plazo | hipótesis | error_medio | n | rango |
|---|---|---|---|---|---|---|
| 2024-11-04..2024-11-14 | temperature_2m | 1 | floor6(t) - N d (regla) | 0.466 | 264 | 1.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 1 | regla - 6 h | 0.53 | 264 | 4.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 1 | regla - 12 h | 0.565 | 264 | 6.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 1 | regla + 6 h | 0.5 | 264 | 2.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 1 | regla + 12 h | 0.545 | 264 | 5.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 1 | floor12(t) - N d | 0.517 | 264 | 3.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 2 | floor6(t) - N d (regla) | 0.462 | 264 | 1.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 2 | regla - 6 h | 0.51 | 264 | 3.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 2 | regla - 12 h | 0.58 | 264 | 5.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 2 | regla + 6 h | 0.539 | 264 | 4.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 2 | regla + 12 h | 0.584 | 264 | 6.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 2 | floor12(t) - N d | 0.473 | 264 | 2.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 3 | floor6(t) - N d (regla) | 0.514 | 264 | 2.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 3 | regla - 6 h | 0.631 | 264 | 5.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 3 | regla - 12 h | 0.721 | 264 | 6.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 3 | regla + 6 h | 0.498 | 264 | 1.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 3 | regla + 12 h | 0.538 | 264 | 3.0 |
| 2024-11-04..2024-11-14 | temperature_2m | 3 | floor12(t) - N d | 0.544 | 264 | 4.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 1 | floor6(t) - N d (regla) | 24.462 | 119 | 1.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 1 | regla - 6 h | 25.403 | 119 | 3.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 1 | regla - 12 h | 32.244 | 119 | 6.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 1 | regla + 6 h | 24.731 | 119 | 2.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 1 | regla + 12 h | 32.0 | 119 | 5.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 1 | floor12(t) - N d | 25.58 | 119 | 4.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 2 | floor6(t) - N d (regla) | 30.322 | 118 | 3.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 2 | regla - 6 h | 29.983 | 118 | 2.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 2 | regla - 12 h | 29.093 | 118 | 1.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 2 | regla + 6 h | 33.949 | 118 | 6.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 2 | regla + 12 h | 31.517 | 118 | 5.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 2 | floor12(t) - N d | 31.432 | 118 | 4.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 3 | floor6(t) - N d (regla) | 24.653 | 118 | 1.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 3 | regla - 6 h | 27.347 | 118 | 3.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 3 | regla - 12 h | 31.958 | 118 | 4.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 3 | regla + 6 h | 32.28 | 118 | 5.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 3 | regla + 12 h | 33.407 | 118 | 6.0 |
| 2024-11-04..2024-11-14 | shortwave_radiation | 3 | floor12(t) - N d | 26.314 | 118 | 2.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 1 | floor6(t) - N d (regla) | 0.323 | 264 | 1.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 1 | regla - 6 h | 0.498 | 264 | 4.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 1 | regla - 12 h | 0.596 | 264 | 6.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 1 | regla + 6 h | 0.46 | 264 | 3.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 1 | regla + 12 h | 0.543 | 264 | 5.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 1 | floor12(t) - N d | 0.411 | 264 | 2.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 2 | floor6(t) - N d (regla) | 0.342 | 264 | 1.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 2 | regla - 6 h | 0.491 | 264 | 3.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 2 | regla - 12 h | 0.558 | 264 | 5.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 2 | regla + 6 h | 0.513 | 264 | 4.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 2 | regla + 12 h | 0.559 | 264 | 6.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 2 | floor12(t) - N d | 0.432 | 264 | 2.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 3 | floor6(t) - N d (regla) | 0.448 | 264 | 1.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 3 | regla - 6 h | 0.744 | 264 | 4.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 3 | regla - 12 h | 0.867 | 264 | 6.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 3 | regla + 6 h | 0.662 | 264 | 3.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 3 | regla + 12 h | 0.798 | 264 | 5.0 |
| 2025-03-10..2025-03-20 | temperature_2m | 3 | floor12(t) - N d | 0.498 | 264 | 2.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 1 | floor6(t) - N d (regla) | 32.978 | 139 | 1.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 1 | regla - 6 h | 43.554 | 139 | 4.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 1 | regla - 12 h | 54.619 | 139 | 6.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 1 | regla + 6 h | 39.705 | 139 | 3.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 1 | regla + 12 h | 47.302 | 139 | 5.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 1 | floor12(t) - N d | 34.978 | 139 | 2.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 2 | floor6(t) - N d (regla) | 38.08 | 137 | 2.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 2 | regla - 6 h | 52.08 | 137 | 5.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 2 | regla - 12 h | 47.774 | 137 | 4.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 2 | regla + 6 h | 42.745 | 137 | 3.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 2 | regla + 12 h | 60.942 | 137 | 6.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 2 | floor12(t) - N d | 37.978 | 137 | 1.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 3 | floor6(t) - N d (regla) | 47.08 | 138 | 1.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 3 | regla - 6 h | 59.739 | 138 | 5.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 3 | regla - 12 h | 76.616 | 138 | 6.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 3 | regla + 6 h | 48.935 | 138 | 3.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 3 | regla + 12 h | 54.674 | 138 | 4.0 |
| 2025-03-10..2025-03-20 | shortwave_radiation | 3 | floor12(t) - N d | 47.783 | 138 | 2.0 |

</details>

## 4. Calidad de la previsión de GHI frente a ERA5 (Desarrollo, horas de sol)

Historical Forecast (HF) pega las primeras horas de cada corrida: no es una previsión con emisión real y solo sirve para pre-entrenamiento. Aquí se mide su sesgo frente a las previsiones reales para el experimento del protocolo §4.

| previsión | desde | horas | sesgo | MAE |
|---|---|---|---|---|
| meteo_hf__ecmwf_ifs__zaragoza | 2024-01-01 | 9397 | -4.0 | 37.3 |
| meteo_prev__ecmwf_ifs025__zaragoza (día 1) | 2024-03-06 | 8715 | -1.4 | 36.3 |
| meteo_prev__ecmwf_ifs025__zaragoza (día 2) | 2024-03-07 | 8707 | 0.5 | 38.5 |
| meteo_prev__ecmwf_ifs025__zaragoza (día 3) | 2024-03-09 | 8693 | 3.7 | 42.1 |
| meteo_prev__icon_eu__zaragoza (día 1) | 2024-01-19 | 9229 | 3.1 | 38.5 |
| meteo_prev__icon_eu__zaragoza (día 2) | 2024-01-20 | 9215 | 2.4 | 44.0 |
| meteo_prev__icon_eu__zaragoza (día 3) | 2024-01-21 | 9240 | -0.5 | 48.9 |

## 5. Comprobación FV (pvlib + ERA5)

Rango esperado de la propuesta del banco: 1.500-1.650 kWh/kWp (supuesto a contrastar con PVGIS).

| año | horas | kWh/kWp (ERA5, 90 kWp sur 15°, inversor 80 kW) |
|---|---|---|
| 2021 | 8760 | 1553.0 |
| 2022 | 8760 | 1568.0 |
| 2023 | 8760 | 1638.0 |
| 2024 | 8784 | 1567.0 |
| 2025 | 8760 | 1555.0 |
