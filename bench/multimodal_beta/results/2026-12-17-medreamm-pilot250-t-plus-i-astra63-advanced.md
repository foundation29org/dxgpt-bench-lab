# MedReaMM pilot250 — T+I, análisis en profundidad con gpt-6.3-astra en lugar de Fable

Estado: **completado** (imágenes y `narrative_v2`). Referencia:
[2026-11-12-medreamm-pilot250-t-plus-i-fable52-advanced.md](2026-11-12-medreamm-pilot250-t-plus-i-fable52-advanced.md).

## Pregunta

gpt-6.3-astra (11-dic-2026) cuesta por token lo mismo que Claude Fable 5.2 (8 $ / 40 $ por
millón). Además, puede ir por Azure en Data Zone UE, y Fable 5.2 solo existe alojado por
Anthropic. La pregunta es si Astra puede sustituir a Fable en «Análisis en profundidad» sin
perder acierto en el conjunto donde Fable se ganó el puesto: casos con imágenes.

## Condiciones

- **Fecha:** 2026-12-17.
- **Casos:** los mismos 250 de `medreamm_pilot250`, condición `T+I`.
- **Servidor:** Server local en una copia de `develop` (v0.00207, commit `888a819`). La copia
  se montó como worktree temporal y ya está borrada.
  - Usa los recursos de dev y la base `test`.
  - Único cambio, solo de la prueba y no subido: el modo avanzado llama al despliegue
    `gpt-6.3-astra` de `dxgptbot` en lugar de Fable. Recibe el mismo prompt («5»), las mismas
    imágenes y el mismo esfuerzo (`low`), con la petición de imágenes de Sol
    (`buildVisionDiagnoseRequest`).
  - El despliegue es **GlobalStandard** (10 M TPM). Para producción con datos en la UE haría
    falta uno en Data Zone.
- **Flujo por caso:** el mismo que con Fable (`run_beta_api.py --advanced`), en cuatro procesos.
  1. `/medical/analyze` con Sol.
  2. `/diagnose` con `advanced`, la misma subida y el texto de la segunda petición.
- **Repeticiones:**
  - **3 casos** devolvieron un 429 de Azure en la llamada a Astra (19654967, 25024074,
    25336332). Se repitieron y salieron bien.
  - **6 casos** (24174966, case0-15940, N-10000133, 25038768, case-4402, case-18230) los
    tomó el filtro previo de `develop` por faltos de datos (`missing_patient_data`), así que
    Sol no dio lista y no hubo segundo paso. El 12-nov sí pasaron. Se repitieron con
    `--force-diagnosis` para que el segundo paso tuviera la misma entrada que tuvo Fable.
  - Los 2 casos que se saltaron también el 12-nov (32340587, 20052363) siguen igual: lista
    vacía en los dos brazos.
- **Evaluador:** V5 (labeler, SNOMED idéntico y juez Gemini 3.8 Flash con `graded_v3`), con el
  diagnóstico principal como gold. Conversión con
  `medreamm_advanced_to_v5.py --run pilot250_astra63_advanced_TI_n5 --tag server_v0_00207_astra63_advanced --advanced-model gpt-6.3-astra_low`.

## Resultado

| Listas | R@1 | R@3 | R@5 | Pos. media |
|---|---:|---:|---:|---:|
| gpt-6.3-astra, análisis en profundidad (17-dic) | 77,2 % | 84,8 % | **86,8 %** | 1,189 |
| Claude Fable 5.2, análisis en profundidad (12-nov) | **78,0 %** | **86,0 %** | 86,4 % | **1,134** |
| gpt-6.1-sol, pasada de Astra | 71,6 % | 79,6 % | 82,8 % | 1,261 |
| gpt-6.1-sol, pasada de Fable | 71,2 % | 80,4 % | 82,8 % | 1,251 |

| Comparación | R@1 gana / pierde | p | R@5 gana / pierde | p |
|---|---:|---:|---:|---:|
| Astra frente a Fable | 19 / 21 | 0,88 | 11 / 10 | 1,0 |
| Astra frente a Sol, misma pasada | 20 / 6 | 0,009 | 14 / 4 | 0,031 |
| Astra frente a Sol, pasada de Fable | 22 / 7 | 0,008 | 13 / 3 | 0,021 |
| Sol de una pasada frente a la otra | 11 / 10 | 1,0 | 7 / 7 | 1,0 |

- **Astra empata con Fable:** 0,8 puntos menos en R@1 y 0,4 más en R@5, sin diferencia
  significativa.
- **Astra supera a Sol igual que Fable:** unos 6 puntos más en R@1 (p < 0,01).
- **Sol es estable entre pasadas:** 11 / 10 en R@1, así que el cambio de versión del Server no
  movió el primer paso.

## Tiempos, coste y fiabilidad

| | Astra (17-dic) | Fable (12-nov) |
|---|---:|---:|
| Espera del análisis en profundidad, mediana | 28,9 s | 20,6 s |
| p95 | 40,3 s | 24,5 s |
| Máximo | 52,9 s | 42,1 s |
| Coste por caso | **5,8 c$** | 10,4 c$ |
| Tokens de entrada por caso, con imágenes | ~2.150 | ~4.400 |
| Tokens de salida por caso | ~1.030 | ~1.670 |

- **Coste:** Astra sale un 44 % más barato por caso. Mismo precio por token, pero cuenta las
  imágenes con la mitad de tokens que Fable y escribe menos. Con `low` apenas razona (1 token de
  razonamiento de media). En Data Zone UE sería un ~10 % más: ~6,4 c$.
- **Tiempo:** Astra tarda unos 8 s más en la mediana y unos 16 s más en el p95. El análisis en
  profundidad va por WebSocket, así que no le afecta el corte de 45 s de SWA, pero el usuario
  espera más.
- **Fiabilidad:** 3 de 242 llamadas (1,2 %) recibieron un 429 de Azure con cuatro procesos a la
  vez, muy por debajo de la cuota del despliegue. Parece saturación del modelo nuevo en
  GlobalStandard. En producción haría falta reintento o un segundo despliegue.
- **Coste real de la prueba:** 14,53 $ de Astra (249 llamadas registradas), 4,32 $
  de Sol y 0,23 $ de juez, más el labeler. Unos 19 $ en total.

## Sin imágenes: `narrative_v2` (17-dic)

Los 300 casos de `narrative_v2` v0.2 con el emulador de pipeline_v5. Configuración igual que la
de Fable del 11-nov:
- prompt «5» y esfuerzo `low`;
- traducción de `urg` al inglés;
- juez Gemini 3.8 Flash con `graded_v3` y caché de notas compartida.

Configuraciones: `config_gpt63astra_low_n5_narrative_v2_v0_2.yaml` y
`config_gpt62sol_low_n5_narrative_v2_v0_2.yaml`.

| Modelo | R@1 casos reales (210) | R@1 raras | R@5 casos reales | R@1 total (300) | s por caso | Coste por caso |
|---|---:|---:|---:|---:|---:|---:|
| Claude Fable 5.2 low (11-nov) | **77,1 %** | **79,6 %** | **91,4 %** | **80,3 %** | 14,4 | 7,26 c$ |
| gpt-6.3-astra low | 64,8 % | 67,3 % | 86,2 % | 71,3 % | 29,9 | 4,30 c$ |
| gpt-6.1-sol low (producción) | 64,8 % | 67,3 % | 86,2 % | 71,3 % | 18,2 | 1,03 c$ |
| gpt-6.2-sol low | 62,4 % | 63,7 % | 85,7 % | 69,7 % | **10,5** | **0,78 c$** |

**Astra no sustituye a Fable sin imágenes.** En R@1 de casos reales gana a Fable en 8 casos y
pierde en 34 (p < 0,001). Acierta exactamente lo mismo que gpt-6.1-sol (14 / 14), aunque las
listas no son las mismas. Además tarda el doble que Fable.

**gpt-6.2-sol no mejora a 6.1:** 14 / 19 en R@1 de casos reales, p = 0,49. Entre dos ejecuciones
de 6.1 la diferencia fue 10 / 8, así que está dentro del ruido o algo por debajo. En cambio
tarda unos 8 s menos por caso y cuesta un 25 % menos, porque escribe menos: 665 tokens de
salida frente a 916.

El coste, el tiempo y los tokens salen de `emulator.log`, una llamada por caso:
- **Astra:** 579 tokens de entrada y 958 de salida.
- **Fable:** unos 700 de entrada y 1.430 de salida.

Coste real de esta parte: unos 13 $ de Astra, 2,3 $ de 6.2 Sol y 0,20 $ de juez. Raras HPO v3 con
6.2 Sol: 4,3 $ más 0,43 $ de juez.

## Conclusión

Astra solo empata con Fable con imágenes. Sin imágenes se queda al nivel de Sol. Si se usara
Astra en «Análisis en profundidad», la web perdería unos 12 puntos de R@1 en los casos de solo
texto, que son la mayoría. Fable se queda.

Una opción para Astra sería usarlo solo cuando el caso trae imágenes: cuesta la mitad que Fable,
pero tarda unos 8 s más. Antes de eso habría que:
1. Hacer el despliegue en Data Zone UE.
2. Escribir el camino en el Server, con reintento ante 429.

**gpt-6.2-sol tampoco sustituye a gpt-6.1-sol.** En `narrative_v2` empata. En raras pierde con
claridad: en los cuatro datasets de HPO v3 de Fable (638 casos), R@1 baja de 50,9 % a 44,2 %
(35 / 78, p < 0,001) y R@5 de 68,5 % a 61,0 % (21 / 69, p < 0,001).

Sería más rápido y un 24 % más barato. Sol 6.1 gastó 627 $ en diagnósticos en los 30 días hasta
el 17-dic, así que el ahorro serían unos 150 $ al mes. Detalle por dataset en el README de
pipeline_v5 y en `docs/benchmark-report-v5.html`.

## Ficheros

- Respuestas: `outputs/pilot250_astra63_advanced_TI_n5/responses.jsonl` (uno por caso, con Sol
  en `final_response` y Astra en `advanced.final_response`).
- Evaluación: `bench/pipelines/pipeline_v5/main/output/medreamm_pilot250_ti/juanjo_classic_v2_n5/`
  `gpt_6_3_astra_low__server_v0_00207_astra63_advanced` y
  `gpt_6_1_sol_low__server_v0_00207_astra63_advanced`.
- Configuraciones: `config_gpt63astra_medreamm250_ti_adv.yaml` y
  `config_gpt61sol_medreamm250_ti_adv_astrarun.yaml`.
