/** Explicaciones en sencillo de la jerga del proyecto. Se muestran con el botón «?». */
export const GLOSARIO = {
  marea: {
    titulo: 'Con Marea (versión D)',
    texto: 'Un optimizador que, cada día a las 14:00, lee los precios del día siguiente ya publicados y la previsión del tiempo, y fija qué hace la batería, la cámara de frío y los cargadores en cada cuarto de hora. Internamente se llama «D».',
  },
  regla: {
    titulo: 'Regla simple (C*)',
    texto: 'Lo que programaría un instalador sin previsiones: cargar en horas baratas y gastar en caras. Hay dos variantes, una por tramos horarios fijos (C) y otra que mira los precios de mañana (C2); se compara siempre contra la mejor de las dos, llamada C*, para no hacer trampa con un rival débil.',
  },
  oraculo: {
    titulo: 'Techo teórico (oráculo, E)',
    texto: 'El mismo optimizador si conociera de antemano el tiempo, los precios y el consumo exactos. Es imposible en la práctica: sirve solo como techo de referencia para ver cuánto queda por ganar, nunca como resultado.',
  },
  soc: {
    titulo: 'Carga de la batería (SoC)',
    texto: 'Porcentaje de energía guardada en la batería, de 0 a 100 %. En inglés, «state of charge». Por seguridad se usa entre el 10 % y el 90 %.',
  },
  kwp: {
    titulo: 'kWp (kilovatio pico)',
    texto: 'Potencia de las placas solares a pleno sol en condiciones de laboratorio. 90 kWp es una cubierta industrial mediana; en la realidad rara vez se alcanza ese máximo.',
  },
  kw: {
    titulo: 'kW y kWh',
    texto: 'kW es potencia (cuánta energía pasa en este instante, como el caudal de un grifo). kWh es energía acumulada (cuánta agua ha llenado el cubo). La batería guarda 215 kWh.',
  },
  desarrollo: {
    titulo: 'Periodo de desarrollo',
    texto: 'Del 7/3/2024 al 31/12/2025: los días con los que se ha probado y mejorado el modelo. Se divide en 2024 (Dev-A) y 2025 (Dev-B) para exigir que una mejora funcione en los dos años. Los resultados de aquí son exploratorios.',
  },
  caja: {
    titulo: 'Caja fuerte (2026)',
    texto: 'Datos de 2026 que no se han usado para ajustar el modelo que se examina. Se abrirá una sola vez, con el modelo congelado, y el resultado se publicará salga como salga.',
  },
  n: {
    titulo: 'N (intentos contados)',
    texto: 'Número total de ideas probadas, incluidas las que salieron mal. Si se prueban muchas, alguna puede parecer buena por azar; contar todas permite juzgarlo.',
  },
  bootstrap: {
    titulo: 'Prueba de margen (bootstrap por bloques)',
    texto: 'Se remuestrean muchas veces los resultados en bloques de 7 y 14 días seguidos para ver si la mejora se mantiene o depende de unos pocos días con suerte. Solo se acepta un cambio si, incluso en el caso desfavorable, sigue ahorrando.',
  },
  sello: {
    titulo: 'Plan sellado',
    texto: 'Antes de que empiece el día, se guarda una huella digital (hash) del plan con la hora certificada por una entidad independiente. Así se puede comprobar que el plan no se cambió después de ver el resultado.',
  },
  mae: {
    titulo: 'Error de previsión (MAE, nMAE)',
    texto: 'Cuánto se equivoca de media la previsión. MAE está en las unidades de la serie (€/MWh en el precio); nMAE es el mismo error dividido por el tamaño típico de la serie, para comparar series distintas. Menos es mejor.',
  },
  fv: {
    titulo: 'FV (fotovoltaica)',
    texto: 'La electricidad que producen las placas solares de la cubierta.',
  },
} as const;

export type Termino = keyof typeof GLOSARIO;
