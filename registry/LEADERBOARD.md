# Tabla de experimentos

Generado por `marea` a partir de `registry/experiments.jsonl`. No editar a mano.

- Candidatos evaluados (N global, no reiniciable): **9**
- En el ranking (árbol limpio): 9; borradores: 0
- Caja fuerte: abierta **1/1** veces

| ID | Fecha (UTC) | Estado | Commit | Hipótesis |
|---|---|---|---|---|
| EXP-0001 | 2026-12-14T15:58:57Z | ranking | fbcb6d305d | E0: D con previsores triviales de persistencia (precio publicado o último día publicado; FV y temperatura del último día observado, ERA5 ~6 días de retraso; consumo de 7 días antes). Config experimentos/E0.yaml. Campeón inicial. Espero ahorro positivo frente a C* por conocer el precio de D, y una fracción frente a E baja por la FV retrasada. |
| EXP-0002 | 2026-12-14T16:09:50Z | ranking | e14a0110c7 | E1: FV y temperatura exterior desde la meteo PREVISTA (ECMWF IFS 0,25 Zaragoza, respaldo ICON-EU; emisión más reciente disponible en tau) con la cadena pvlib del banco; resto como E0. Config experimentos/E1.yaml. Espero bajar mucho el nMAE de FV y mejorar el ahorro frente a E0 en Dev-A y Dev-B. |
| EXP-0003 | 2026-12-14T16:09:52Z | ranking | e14a0110c7 | E2: E1 + consumo base con el perfil del día más reciente del mismo tipo de día español (laborable, sábado, domingo/festivo; festivos de España y Aragón). Config experimentos/E2.yaml. Espero menor error de consumo que la persistencia semanal (festivos) y una mejora en EUR pequeña, quizá por debajo del efecto mínimo. |
| EXP-0004 | 2026-12-14T16:09:54Z | ranking | e14a0110c7 | E3: E2 + precio de D+1 con LightGBM directo horario (lags publicados en tau, calendario, meteo prevista de Zaragoza, Madrid, Sevilla y Badajoz), reentrenado cada mes con ventana de 365 días e hiperparámetros congelados de Pulso. Config experimentos/E3.yaml. Espero bajar el MAE de precio D+1 frente a la persistencia y algo de mejora en EUR por planificar mejor la batería entre D y D+1. |
| EXP-0005 | 2026-12-14T17:01:07Z | ranking | 731beadb51 | E4: E3 + corrección LightGBM de la FV (residuo pvlib frente a FV observada ERA5; Pulso congelado, 365 días, mensual). Config experimentos/E4.yaml. Motivo: diagnóstico oraculos-E1 (FV perfecta +0,41 EUR/día, precio perfecto +0,68). Espero bajar nMAE FV y sumar a la mejora de precio de E3 hasta superar el efecto mínimo frente a E1; sesgo FV dentro de la guarda. |
| EXP-0006 | 2026-12-14T17:01:09Z | ranking | 731beadb51 | E5: E4 + consumo base con LightGBM (perfil estacional, calendario, meteo prevista; Pulso congelado, 365 días). Config experimentos/E5.yaml. Motivo: consumo perfecto +0,23 EUR/día sobre E1. Espero menor nMAE de consumo que el estacional y algo más de ahorro que E4. |
| EXP-0007 | 2026-12-14T17:01:12Z | ranking | 731beadb51 | E6: E4 + valor terminal de la batería = cuantil 75 % del precio de compra previsto del último día de la ventana (en vez de la media), fijado a priori. Config experimentos/E6.yaml. Espero que la batería no se vacíe al final de D+1 por infravalorar la energía guardada y una mejora pequeña sobre E4; puede ser nula. |
| EXP-0008 | 2026-12-14T18:19:44Z | ranking | 1409e86864 | E7: E3 + consumo base LightGBM, sin la corrección LightGBM de la FV (decidido antes de correr: E4 empeoró FV y EUR; el consumo LGBM de E5 mejoró). Config experimentos/E7.yaml. Regla v2. Espero ~+0,3 EUR/día frente a E1 (E3 +0,27 más el consumo) con IC95 > 0 en bloques de 7 y 14 días y mejora en Dev-A y Dev-B: promoción con la regla v2. |
| EXP-0009 | 2026-12-14T18:19:46Z | ranking | 1409e86864 | E8: E7 + precio D+1 con meteo prevista de cuatro puntos eólicos más (Lugo, Burgos, Albacete, Tarifa). Config experimentos/E8.yaml. Regla v2. Espero bajar el MAE del precio D+1 frente a E3/E7 (17,6 EUR/MWh) y más ahorro que E7; si el MAE no baja, no espero mejora en EUR. |

## Resultados en Desarrollo (exploratorio; cliente HIPOTÉTICO y SIMULADO)

- Experimentos con resultado: **9** (de N = 9)
- Campeón vigente: **EXP-0008**
- Ahorro = coste(C*) - coste(D), C* = la mejor de C y C2 en cada periodo; EUR sin impuestos ni término de potencia. Fracción = ahorro(D) / ahorro(E) (E = oráculo del horizonte, no es un techo global).

| ID | Nombre | Ahorro Dev-A EUR/día | Ahorro Dev-B EUR/día | Ahorro total EUR | Fracción vs E | MAE precio D+1 EUR/MWh | nMAE FV | Sesgo FV | nMAE consumo | Regla | Promoción |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| EXP-0001 | E0 | 5.92 | 6.83 | 4271 | 63.0% | 19.5 | 0.254 | +0.007 | 0.183 | v1 | sí (inicial) |
| EXP-0002 | E1 | 7.52 | 8.68 | 5422 | 79.9% | 19.5 | 0.120 | -0.005 | 0.183 | v1 | sí |
| EXP-0003 | E2 | 7.61 | 8.72 | 5466 | 80.6% | 19.5 | 0.120 | -0.005 | 0.157 | v1 | no: efecto 0.066 EUR/día <= mínimo 0.500 |
| EXP-0004 | E3 | 7.87 | 8.88 | 5604 | 82.6% | 17.6 | 0.120 | -0.005 | 0.157 | v1 | no: efecto 0.274 EUR/día <= mínimo 0.500 |
| EXP-0005 | E4 | 7.83 | 8.84 | 5575 | 82.2% | 17.6 | 0.127 | +0.008 | 0.157 | v1 | no: efecto 0.231 EUR/día <= mínimo 0.500 |
| EXP-0006 | E5 | 7.85 | 8.86 | 5592 | 82.4% | 17.6 | 0.127 | +0.008 | 0.132 | v1 | no: efecto 0.256 EUR/día <= mínimo 0.500 |
| EXP-0007 | E6 | 7.83 | 8.79 | 5560 | 82.0% | 17.6 | 0.127 | +0.008 | 0.157 | v1 | no: efecto 0.209 EUR/día <= mínimo 0.500 |
| EXP-0008 | E7 | 7.88 | 8.92 | 5621 | 82.9% | 17.6 | 0.120 | -0.005 | 0.132 | v2 | sí |
| EXP-0009 | E8 | 7.93 | 9.01 | 5668 | 83.6% | 16.9 | 0.120 | -0.005 | 0.132 | v2 | no: efecto 0.071 EUR/día <= mínimo 0.085 |

SPA de Hansen (descriptivo, no es puerta) en la última promoción: p = 30/2000 = 0.0150, con 8 candidatos frente al campeón.

**Cambios de la regla de promoción** (cada candidato se evalúa con la versión vigente cuando se registró; los veredictos anteriores no cambian):

- 2026-12-14T18:19:41Z: regla v1 -> **v2** (efecto mínimo: max(1% del ahorro del campeón, 0.0 EUR/día)), aprobada por Marco (opción 'Bajarlo al 1 % registrado', 15/12/2026, vía P.A.D.Y.); desde EXP-0008. Motivo: El diagnóstico de oráculos parciales (oraculos-E1) mostró que una sola mejora de previsión libera como mucho ~0,7 EUR/día (precio D+1 perfecto +0,68; FV +0,41; consumo +0,23), así que el suelo de 0,5 EUR/día era casi inalcanzable. Efecto mínimo = 1 % del ahorro del campeón frente a C*, sin suelo; el resto de la regla (bootstrap 7/14, Dev-A y Dev-B, guarda FV) no cambia.

## Verificaciones (re-ejecución con el código actual; no cuentan en N)

| ID | Fecha (UTC) | Commit | Coincide | Máx. dif. D EUR/día | Máx. dif. fijas EUR/día | Ahorro total EUR/día (registrado -> ahora) |
|---|---|---|---|---:|---:|---|
| EXP-0001 | 2026-12-14T16:48:50Z | 3b3815d3c7 | sí | 0.0000 | 0.0000 | 6.422 -> 6.422 |
| EXP-0002 | 2026-12-14T16:57:25Z | 869903bf1e | sí | 0.0000 | 0.0000 | 8.153 -> 8.153 |
| EXP-0003 | 2026-12-14T16:57:42Z | 869903bf1e | sí | 0.0000 | 0.0000 | 8.219 -> 8.219 |
| EXP-0004 | 2026-12-14T16:58:22Z | 869903bf1e | sí | 0.0000 | 0.0000 | 8.427 -> 8.427 |
| EXP-0008 | 2026-12-14T19:36:52Z | 4e2b5a806a | sí | 0.0000 | 0.0000 | 8.453 -> 8.453 |
| EXP-0009 | 2026-12-14T19:37:32Z | 4e2b5a806a | sí | 0.0000 | 0.0000 | 8.524 -> 8.524 |

## Análisis de diagnóstico (no son candidatos; no cuentan en N)

| Análisis | Variante (perfecta) | Ahorro Dev-A EUR/día | Ahorro Dev-B EUR/día | Fracción vs E | Commit |
|---|---|---:|---:|---:|---|
| oraculos-E1 | fv | 7.97 | 9.05 | 84.0% | 869903bf1e |
| oraculos-E1 | precio | 8.36 | 9.23 | 86.6% | 869903bf1e |
| oraculos-E1 | series | 9.38 | 10.49 | 98.0% | 869903bf1e |
| oraculos-E1 | consumo | 7.72 | 8.92 | 82.2% | 869903bf1e |

## Sensibilidades del banco (análisis sobre el campeón; no cuentan en N)

Cada punto recalcula todas las líneas con el banco modificado; ahorro frente al C* de esa variante.

| Punto | Campeón | Ahorro total EUR/día | Comparador | Fracción vs E | Commit |
|---|---|---:|---|---:|---|
| comunes.bateria.coste_desgaste_eur_kwh[2] | EXP-0008 | 9.02 | C2 | 86.2% | 4e2b5a806a |
| comunes.bateria.rte[0] | EXP-0008 | 8.41 | C2 | 82.9% | 4e2b5a806a |
| precios.margen_mas_ajustes_eur_kwh[0] | EXP-0008 | 7.69 | C2 | 83.9% | 4e2b5a806a |
| comunes.bateria.rte[2] | EXP-0008 | 8.51 | C2 | 82.9% | 4e2b5a806a |
| comunes.bateria.coste_desgaste_eur_kwh[0] | EXP-0008 | 9.55 | C2 | 82.8% | 4e2b5a806a |
| cliente[2] | EXP-0008 | 2.67 | C2 | 74.3% | 4e2b5a806a |
| precios.margen_mas_ajustes_eur_kwh[2] | EXP-0008 | 9.87 | C2 | 82.1% | 4e2b5a806a |
| cliente[1] | EXP-0008 | 6.86 | C2 | 83.3% | 4e2b5a806a |
| precios.excedentes.delta_eur_kwh[2] | EXP-0008 | 8.84 | C2 | 82.0% | 4e2b5a806a |
| precios.excedentes.delta_eur_kwh[0] | EXP-0008 | 8.21 | C2 | 83.8% | 4e2b5a806a |
| comunes.frio.capacidad_termica_kwh_k[2] | EXP-0008 | 10.49 | C2 | 85.8% | 4e2b5a806a |
| comunes.frio.capacidad_termica_kwh_k[0] | EXP-0008 | 7.02 | C2 | 80.5% | 4e2b5a806a |
| comunes.limite_vertido_kw[0] | EXP-0008 | 10.18 | C2 | 79.8% | 4e2b5a806a |
| comunes.bateria.ventana_soc[0] | EXP-0008 | 8.47 | C2 | 82.6% | 4e2b5a806a |
| comunes.bateria.ventana_soc[2] | EXP-0008 | 8.39 | C2 | 83.5% | 4e2b5a806a |
| comunes.limite_vertido_kw[2] | EXP-0008 | 8.45 | C2 | 82.8% | 4e2b5a806a |
| precios.compra.coef_perdidas[1] | EXP-0008 | 9.13 | C2 | 82.6% | 4e2b5a806a |
| pesimista | EXP-0008 | 9.06 | C2 | 86.3% | 4e2b5a806a |
| escenario[1] | EXP-0008 | 8.62 | C2 | 83.5% | 4e2b5a806a |
| optimista | EXP-0008 | 9.71 | C2 | 83.0% | 4e2b5a806a |
