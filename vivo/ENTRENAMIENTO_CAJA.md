# Regla `vivo_entrenamiento`: el vivo puede leer la caja solo para entrenar

Cambio de protocolo aprobado por Marco el 14/12/2026 (entrada `cambio_protocolo` en
`registry/experiments.jsonl`). Pasa al PROTOCOLO público (§0 y §9).

## Regla

1. El proceso **en vivo** puede **leer** la caja fuerte (2026-01-01 a 2026-12-13) y el puente
   **solo para entrenar y alimentar previsores**: historia de consumo, retardos de precio y
   ventanas de entrenamiento de hasta 365 días.
2. **Nunca** para puntuar ni para producir métricas, tablas o gráficos de fechas de la caja.
   Ningún artefacto, plan, sello, export (`web-data/`) ni log del vivo expone resultados
   sobre la caja.
3. La caja sigue cerrada para todo lo demás: experimentos (`marea exp run`), backtest,
   auditoría (solo metadatos de cobertura, como antes), puntuación del vivo y la apertura
   única de la caja (`marea vault open`), que no cambia.

## Cómo lo impone el código

- `marea.data.loader`: permiso `vivo_entrenamiento` (`_live_training_access`), que solo se
  concede **dentro** del permiso del proceso en vivo y abre la caja para lectura. Lo leído con
  él nunca se guarda en la caché del cargador.
- `marea.jobs`: solo planificar (`plan_dia`, vía `Modo.para_entrenar()`) y descargar o generar
  la historia del vivo usan el permiso. La puntuación (`score_live`) usa el modo sin él y su
  rango empieza en el vivo.
- `exigir_sin_entrenamiento_vivo` hace fallar `score_live`, `exp run`, el backtest y la
  auditoría si se ejecutan con el permiso activo.
- Procedencia: un modelo ajustado **en memoria** por el vivo puede usar la caja; un manifiesto
  escrito (`write_manifest`) que toque la caja se sigue rechazando, y la CI lo vigila.

## Limitación que se declara

La evidencia del vivo sigue siendo independiente: los modelos aprenden de 2026, pero solo se
puntúan días posteriores a cada sello. Que el entrenamiento vea 2026 no da información sobre
el futuro sellado. La apertura final de la caja, si se hace, debe declarar que los modelos del
vivo ya entrenaron con ella.
