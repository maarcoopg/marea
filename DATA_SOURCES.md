# Fuentes de datos

Este repositorio publica el código de descarga y transformación, no los datos. Todo se
descarga con `marea data fetch ...` en `data/` (fuera de git). Los resultados publicados
son agregados derivados de estas fuentes.

| Fuente | Qué se usa | Licencia / condiciones | Cómo se cita |
|---|---|---|---|
| OMIE, mercado diario (`marginalpdbc`) | Precio marginal de España (y Portugal), 2021 a hoy; horario hasta el 30/09/2025 y cuartohorario desde el 01/10/2025 | Información pública que "puede ser utilizada libremente, siempre que se respete íntegramente su contenido original" (aviso legal de omie.es). No se redistribuye un volcado transformado: se publica el script de descarga. | OMIE - Operador del Mercado Ibérico de Energía, Polo Español. Datos descargados de omie.es. |
| Open-Meteo (Archive API, modelo ERA5) | Irradiancia (GHI, DNI, DHI), temperatura, nubosidad y viento horarios en la ubicación de la nave | Datos bajo CC BY 4.0. La API gratuita es solo para uso no comercial; un uso comercial exige suscripción. Cada modelo de origen tiene su propia licencia (ECMWF/Copernicus para ERA5). | Weather data by [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Contiene datos modificados de Copernicus Climate Change Service (ERA5). Cambios: reetiquetado al inicio del intervalo y cálculo de producción FV. |
| Open-Meteo (Previous Runs API) | Previsiones con plazo fijo (`previous_day1..3`) de ECMWF IFS 0,25° y DWD ICON-EU desde 2024 | Igual que la fila anterior. ECMWF open data: CC BY 4.0; DWD: CC BY 4.0. | Igual que la fila anterior, más "Source: ECMWF" y "Deutscher Wetterdienst". |
| Open-Meteo (Historical Forecast API) | Reconstrucción de previsiones (ECMWF IFS) 2022-2025, solo para pre-entrenamiento | Igual que la fila anterior. | Igual que la fila anterior. |
| Open-Meteo (Single Runs API) | Corridas concretas de ECMWF IFS HRES en dos ventanas de 2024-2025, solo para auditar la regla de emisión | Igual que la fila anterior. | Igual que la fila anterior. |
| KIT, Zenodo [10.5281/zenodo.3899018](https://doi.org/10.5281/zenodo.3899018) | Perfiles de carga de 50 plantas industriales alemanas (15 min, 2016-2017) para dar forma al consumo sintético | CC BY 4.0 | Braeuer, F. (2020). Load profile data of 50 industrial plants in Germany for one year. Zenodo. Ver también Braeuer et al. (2019, 2020). |
| GoiEner, Zenodo [10.5281/zenodo.7362094](https://doi.org/10.5281/zenodo.7362094) | Contadores horarios españoles; solo no residenciales (tarifa de empresa y CNAE de industria, comercio o transporte), archivo imputado post-pandemia | El registro indica CC BY 4.0 y la descripción CC BY-SA: se trata como CC BY-SA hasta aclararlo (los perfiles derivados, si se publican, irían con la misma licencia). Identificadores ya anonimizados; no se intenta reidentificar. | Quesada Granja, C., Borges Hernández, C. E., Astigarraga, L., Merveille, C. (2022). GoiEner smart meters data. Zenodo. "These data have been collected in the framework of the WHY project." |
| Calendario de festivos (paquete `holidays`) | Tipo de día (laborable, sábado, festivo) en España (Aragón) y Alemania | MIT | - |
| pvlib python | Modelo de producción FV | BSD-3-Clause | Anderson, K. S. et al. (2023). pvlib python: 2023 project update. JOSS 8(92), 5994. |

El consumo de la nave es **sintético** (cliente simulado): solo la forma del perfil viene de
KIT y GoiEner; los valores los genera `marea.consumo` con semilla.
