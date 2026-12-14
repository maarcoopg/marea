# Tabla de experimentos

Generado por `marea` a partir de `registry/experiments.jsonl`. No editar a mano.

- Candidatos evaluados (N global, no reiniciable): **1**
- En el ranking (árbol limpio): 1; borradores: 0
- Caja fuerte: abierta **0/1** veces

| ID | Fecha (UTC) | Estado | Commit | Hipótesis |
|---|---|---|---|---|
| EXP-0001 | 2026-12-14T15:58:57Z | ranking | fbcb6d305d | E0: D con previsores triviales de persistencia (precio publicado o último día publicado; FV y temperatura del último día observado, ERA5 ~6 días de retraso; consumo de 7 días antes). Config experimentos/E0.yaml. Campeón inicial. Espero ahorro positivo frente a C* por conocer el precio de D, y una fracción frente a E baja por la FV retrasada. |

## Resultados en Desarrollo (exploratorio; cliente HIPOTÉTICO y SIMULADO)

- Experimentos con resultado: **1** (de N = 1)
- Campeón vigente: **EXP-0001**
- Ahorro = coste(C*) - coste(D), C* = la mejor de C y C2 en cada periodo; EUR sin impuestos ni término de potencia. Fracción = ahorro(D) / ahorro(E) (E = oráculo del horizonte, no es un techo global).

| ID | Nombre | Ahorro Dev-A EUR/día | Ahorro Dev-B EUR/día | Ahorro total EUR | Fracción vs E | MAE precio D+1 EUR/MWh | nMAE FV | Sesgo FV | nMAE consumo | Promoción |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| EXP-0001 | E0 | 5.92 | 6.83 | 4271 | 63.0% | 19.5 | 0.254 | +0.007 | 0.183 | sí (inicial) |
