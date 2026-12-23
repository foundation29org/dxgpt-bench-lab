# MedReaMM pilot250 — T+I, análisis en profundidad con Claude Opus 5.6 en lugar de Fable

Estado: **completado**. Referencia:
[2026-11-12-medreamm-pilot250-t-plus-i-fable52-advanced.md](2026-11-12-medreamm-pilot250-t-plus-i-fable52-advanced.md).

## Pregunta

Claude Opus 5.6 cuesta por token la mitad que Claude Fable 5.2 (4 $ / 20 $ por millón frente a
8 $ / 40 $). ¿Puede sustituirlo en «Análisis en profundidad» sin perder acierto?

## Condiciones

- **Fecha:** 2026-12-23.
- **Casos:** los mismos 250 de `medreamm_pilot250`, condición `T+I`.
- **Servidor:** Server local en una copia temporal de `develop` (v0.00209, commit `e4627e6`), ya
  borrada. Recursos de dev y base `test`.
  - El modo avanzado llama al despliegue `claude-opus-5-6` de `dxgptbot` con
    `AZURE_CLAUDE_FABLE_DEPLOYMENT`. Mismo prompt («5»), mismas imágenes y esfuerzo `low`.
  - Cambios solo de la prueba: registro de tokens por llamada y límite de peticiones por IP más
    alto, para poder usar seis procesos.
- **Flujo por caso:** el mismo que con Fable (`run_beta_api.py --advanced`).
- **Repeticiones:** 6 casos que el filtro previo toma por faltos de datos (24174966, case0-15940,
  N-10000133, 25038768, case-4402, case-18230) se repitieron con `--force-diagnosis`, como con Astra.
- **Diferencia con la pasada de Fable:** en 32340587 Sol no dio lista el 12-nov y esta vez sí. Sin
  ese caso ni 20052363 (sin lista en las dos), R@1 queda en 79,4 % frente a 78,6 %.
- **Evaluador:** V5, juez Gemini 3.8 Flash con `graded_v3`, gold = diagnóstico principal.

## Resultado

| Listas | R@1 | R@3 | R@5 | Pos. media | R@1 laxo | R@5 laxo |
|---|---:|---:|---:|---:|---:|---:|
| Claude Opus 5.6, análisis en profundidad (23-dic) | **79,2 %** | **86,8 %** | **88,0 %** | 1,164 | **91,2 %** | **97,2 %** |
| Claude Fable 5.2, análisis en profundidad (12-nov) | 78,0 % | 86,0 % | 86,4 % | **1,134** | 88,4 % | 95,6 % |
| gpt-6.1-sol, pasada de Opus 5.6 | 70,4 % | 79,2 % | 82,8 % | 1,319 | 84,8 % | 95,2 % |
| gpt-6.1-sol, pasada de Fable | 71,2 % | 80,4 % | 82,8 % | 1,251 | 86,4 % | 94,4 % |

«Laxo»: también valen los diagnósticos emparentados (nota 1 del juez).

| Comparación | R@1 gana / pierde | p | R@5 gana / pierde | p |
|---|---:|---:|---:|---:|
| Opus 5.6 frente a Fable | 18 / 15 | 0,73 | 11 / 7 | 0,48 |
| Opus 5.6 frente a Fable, laxo | 13 / 6 | 0,17 | 5 / 1 | 0,22 |
| Opus 5.6 frente a Sol, misma pasada | 36 / 14 | 0,003 | 21 / 8 | 0,024 |

## Tiempos, coste y fiabilidad

| | Opus 5.6 (23-dic) | Fable 5.2 (12-nov) |
|---|---:|---:|
| Espera, mediana | 21,6 s | 20,6 s |
| Espera, p95 | 27,2 s | 24,5 s |
| Espera, máximo | 33,1 s | 42,1 s |
| Coste por caso | **6,2 c$** | 10,4 c$ |
| Tokens de entrada por caso | ~4.400 | ~4.400 |
| Tokens de salida por caso | ~2.210 | ~1.670 |

- **Fiabilidad:** ninguna llamada falló, con seis procesos a la vez.
- **Coste real de la prueba:** 15,51 $ de Opus 5.6 (251 llamadas), 4,30 $ de Sol y 0,24 $ de juez,
  más el labeler.
- **En producción:** 2.635 análisis en profundidad y 207,5 $ en los 30 días hasta el 23-dic. Con los
  mismos tokens de entrada y un 32 % más de salida, Opus 5.6 costaría unos 131 $: unos 77 $ menos.

## Conclusión

**Opus 5.6 puede sustituir a Fable en «Análisis en profundidad».** Con imágenes empata y supera a Sol.
Con solo texto (`narrative_v2`, 22-dic) queda algo por debajo con el criterio estricto y casi igual
con el laxo; ver el README de pipeline_v5.

No se ha medido en raras HPO v3, donde Fable empataba con Sol.

## Ficheros

- Respuestas: `outputs/pilot250_opus56_advanced_TI_n5/responses.jsonl`.
- Conversión: `medreamm_advanced_to_v5.py --run pilot250_opus56_advanced_TI_n5 --tag server_v0_00209_opus56_advanced --advanced-model claude-opus-5-6_low`.
- Configuraciones: `config_claudeopus56_medreamm250_ti_adv.yaml` y
  `config_gpt61sol_medreamm250_ti_adv_opus56run.yaml`.
