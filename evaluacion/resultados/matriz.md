# Matriz de capacidades — medida

Datasets: verdad de campo de las corridas del corrector (`evaluacion/datasets/`). Locales en CPU (4 hilos, sin GPU). Precios de lista de referencia por millón de tokens (cátedra); costo real USD 0.

## extraccion

| Modelo | Dónde | N | Acierto | JSON ok | Válida | p50 s | p95 s | tok/s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **reglas (sin modelo)** | código | 25 | 88 % (24/25 resueltos; 92 % de los resueltos) | — | — | 0.001 | 0.002 | — | 0 | 0 | ~0 | sí |
| qwen2.5-1.5b | local | 25 | 40 % | 100 % | 100 % | 7.4 | 12.4 | 21.3 | 387/105 | 0.739 | 1.17 | sí |
| qwen3.5-2b | local | 25 | 28 % | 100 % | 100 % | 18.8 | 41.6 | 10.3 | 365/126 | 0.736 | 2.37 | sí |
| qwen3.5-4b | local | 25 | 52 % | 100 % | 100 % | 32.9 | 64.4 | 6.1 | 365/119 | 0.726 | 3.15 | sí |
| ministral-3-3b | local | 25 | 60 % | 100 % | 100 % | 13.6 | 26.5 | 10.0 | 356/128 | 0.725 | 2.73 | sí |
| gemma4-e2b | local | 25 | 60 % | 100 % | 100 % | 11.4 | 17.0 | 17.0 | 358/127 | 0.728 | 1.08 | sí |
| nemotron-bolt-e4b | nube | 25 | 52 % | 100 % | 96 % | 2.2 | 3.0 | — | 358/84 | 0.104 | — | sí (nube) |
| nemotron-lightning-30b | nube | 25 | 60 % | 100 % | 100 % | 2.0 | 2.8 | — | 366/93 | 0.738 | — | sí (nube) |

Descarte de `extraccion` (requisitos duros → acierto ≥ 85 % → p95 ≤ 25 s → el más barato):

- ✗ qwen2.5-1.5b: acierto 40 % < 85 %
- ✗ qwen3.5-2b: acierto 28 % < 85 %
- ✗ qwen3.5-4b: acierto 52 % < 85 %
- ✗ ministral-3-3b: acierto 60 % < 85 %
- ✗ gemma4-e2b: acierto 60 % < 85 %
- ✗ nemotron-bolt-e4b: acierto 52 % < 85 %
- ✗ nemotron-lightning-30b: acierto 60 % < 85 %

## alerta

| Modelo | Dónde | N | Acierto | JSON ok | Válida | p50 s | p95 s | tok/s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **reglas (sin modelo)** | código | 25 | 100 % (25/25 resueltos; 100 % de los resueltos) | — | — | 0.000 | 0.001 | — | 0 | 0 | ~0 | sí |
| qwen2.5-1.5b | local | 25 | 100 % | 100 % | 100 % | 3.9 | 4.3 | 16.1 | 162/10 | 0.258 | 1.17 | sí |
| qwen3.5-2b | local | 25 | 24 % | 100 % | 100 % | 9.1 | 10.6 | 7.3 | 145/13 | 0.236 | 2.37 | sí |
| qwen3.5-4b | local | 25 | 96 % | 100 % | 100 % | 12.1 | 15.2 | 4.7 | 145/14 | 0.238 | 3.15 | sí |
| ministral-3-3b | local | 25 | 100 % | 100 % | 100 % | 5.2 | 6.0 | 7.8 | 140/11 | 0.226 | 2.73 | sí |
| gemma4-e2b | local | 25 | 100 % | 100 % | 100 % | 4.7 | 5.9 | 8.9 | 139/8 | 0.220 | 1.08 | sí |
| nemotron-bolt-e4b | nube | 25 | 100 % | 100 % | 100 % | 1.6 | 2.0 | — | 139/9 | 0.026 | — | sí (nube) |
| nemotron-lightning-30b | nube | 25 | 28 % | 100 % | 100 % | 1.5 | 2.3 | — | 150/8 | 0.182 | — | sí (nube) |

Descarte de `alerta` (requisitos duros → acierto ≥ 99 % → p95 ≤ 10 s → el más barato):

- ✓ qwen2.5-1.5b: pasa (acierto 100 %, p95 4.3 s, USD 0.258/1.000)
- ✗ qwen3.5-2b: acierto 24 % < 99 %
- ✗ qwen3.5-4b: acierto 96 % < 99 %
- ✓ ministral-3-3b: pasa (acierto 100 %, p95 6.0 s, USD 0.226/1.000)
- ✓ gemma4-e2b: pasa (acierto 100 %, p95 5.9 s, USD 0.220/1.000)
- ✓ nemotron-bolt-e4b: pasa (acierto 100 %, p95 2.0 s, USD 0.026/1.000)
- ✗ nemotron-lightning-30b: acierto 28 % < 99 %

## respuestas

| Modelo | Dónde | N | Acierto | JSON ok | Válida | p50 s | p95 s | tok/s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **reglas (sin modelo)** | código | 22 | 100 % (22/22 resueltos; 100 % de los resueltos) | — | — | 0.000 | 0.000 | — | 0 | 0 | ~0 | sí |
| qwen2.5-1.5b | local | 22 | 95 % | 100 % | 100 % | 3.7 | 4.2 | 20.1 | 120/14 | 0.202 | 1.17 | sí |
| qwen3.5-2b | local | 22 | 95 % | 100 % | 95 % | 7.2 | 8.0 | 9.7 | 116/16 | 0.198 | 2.37 | sí |
| qwen3.5-4b | local | 22 | 91 % | 100 % | 91 % | 9.0 | 11.6 | 6.5 | 116/17 | 0.200 | 3.15 | sí |
| ministral-3-3b | local | 22 | 91 % | 100 % | 91 % | 4.9 | 5.1 | 10.6 | 106/14 | 0.181 | 2.73 | sí |
| gemma4-e2b | local | 22 | 91 % | 100 % | 91 % | 4.8 | 6.0 | 9.6 | 110/14 | 0.186 | 1.08 | sí |
| nemotron-bolt-e4b | nube | 22 | 100 % | 100 % | 100 % | 1.3 | 1.6 | — | 110/13 | 0.025 | — | sí (nube) |
| nemotron-lightning-30b | nube | 22 | 100 % | 100 % | 100 % | 1.2 | 1.6 | — | 116/12 | 0.166 | — | sí (nube) |

Descarte de `respuestas` (requisitos duros → acierto ≥ 95 % → p95 ≤ 15 s → el más barato):

- ✓ qwen2.5-1.5b: pasa (acierto 95 %, p95 4.2 s, USD 0.202/1.000)
- ✓ qwen3.5-2b: pasa (acierto 95 %, p95 8.0 s, USD 0.198/1.000)
- ✗ qwen3.5-4b: acierto 91 % < 95 %
- ✗ ministral-3-3b: acierto 91 % < 95 %
- ✗ gemma4-e2b: acierto 91 % < 95 %
- ✓ nemotron-bolt-e4b: pasa (acierto 100 %, p95 1.6 s, USD 0.025/1.000)
- ✓ nemotron-lightning-30b: pasa (acierto 100 %, p95 1.6 s, USD 0.166/1.000)

## cierre

| Modelo | Dónde | N | Acierto | JSON ok | Válida | p50 s | p95 s | tok/s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **reglas (sin modelo)** | código | 21 | 100 % (21/21 resueltos; 100 % de los resueltos) | — | — | 0.014 | 0.016 | — | 0 | 0 | ~0 | sí |
| qwen2.5-1.5b | local | 21 | 0 % | 100 % | 100 % | 10.4 | 18.0 | 21.6 | 680/184 | 1.295 | 1.17 | sí |
| qwen3.5-4b | local | 21 | 57 % | 100 % | 100 % | 24.0 | 28.2 | 8.3 | 636/88 | 1.086 | 3.15 | sí |
| ministral-3-3b | local | 21 | 38 % | 100 % | 100 % | 11.3 | 13.1 | 9.5 | 643/66 | 1.064 | 2.73 | sí |
| gemma4-e2b | local | 21 | 38 % | 100 % | 100 % | 7.4 | 9.2 | 16.5 | 644/73 | 1.076 | 1.08 | sí |
| nemotron-bolt-e4b | nube | 21 | 48 % | 100 % | 100 % | 1.8 | 2.1 | — | 644/52 | 0.128 | — | sí (nube) |
| nemotron-lightning-30b | nube | 21 | 76 % | 100 % | 100 % | 1.6 | 4.1 | — | 653/66 | 0.919 | — | sí (nube) |

Descarte de `cierre` (requisitos duros → acierto ≥ 85 % → p95 ≤ 40 s → el más barato):

- ✗ qwen2.5-1.5b: acierto 0 % < 85 %
- ✗ qwen3.5-4b: acierto 57 % < 85 %
- ✗ ministral-3-3b: acierto 38 % < 85 %
- ✗ gemma4-e2b: acierto 38 % < 85 %
- ✗ nemotron-bolt-e4b: acierto 48 % < 85 %
- ✗ nemotron-lightning-30b: acierto 76 % < 85 %

## analisis

| Modelo | Dónde | N | Acierto | JSON ok | Válida | p50 s | p95 s | tok/s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **reglas (sin modelo)** | código | 25 | 0 % (0/25 resueltos; 0 % de los resueltos) | — | — | 0.000 | 0.000 | — | 0 | 0 | ~0 | sí |
| qwen2.5-1.5b | local | 25 | 0 % | 96 % | 0 % | 13.9 | 25.7 | 21.7 | 667/187 | 1.282 | 1.17 | sí |
| nemotron-lightning-30b | nube | 25 | 84 % | 100 % | 84 % | 4.8 | 8.9 | — | 630/357 | 2.057 | — | sí (nube) |

Descarte de `analisis` (requisitos duros → acierto ≥ 85 % → p95 ≤ 90 s → el más barato):

- ✗ qwen2.5-1.5b: acierto 0 % < 85 %
- ✗ nemotron-lightning-30b: acierto 84 % < 85 %

## transcripcion

Whisper `small` int8 (faster-whisper): único modelo de audio de la lista, no compite. Acierto = 1 − WER contra el texto que se sintetizó a audio (90 notas con la voz y el ruido de planta). Costo de nube: 0 (local). RAM: pico del agente completo, Whisper incluido (`entrega3-v2`).

| Configuración | Dónde | N | Acierto (1−WER) | p50 s | p95 s | s de CPU por s de audio | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|
| actual | local | 90 | 81.1 % | 4.1 | 6.4 | 0.46 | 0 | 0.94 | sí |
| h2-b1-vad | local | 90 | 81.3 % | 3.1 | 4.5 | 0.34 | 0 | 0.94 | sí |
| h2-b2 | local | 90 | 81.0 % | 3.0 | 3.7 | 0.32 | 0 | 0.94 | sí |
| h2-b2-vad | local | 90 | 80.9 % | 2.9 | 3.7 | 0.31 | 0 | 0.94 | sí |
| h2-b3 | local | 90 | 81.0 % | 3.1 | 4.0 | 0.33 | 0 | 0.94 | sí |
| h2-b5 **(producción)** | local | 90 | 81.1 % | 3.3 | 5.5 | 0.38 | 0 | 0.94 | sí |
| h2-b5-vad | local | 90 | 80.7 % | 3.8 | 8.9 | 0.47 | 0 | 0.94 | sí |

Elección: **Whisper small int8, configuración `h2-b5`** (local, sin alternativa en la lista): acierto 81.1 %, p95 5.5 s por nota (pasa).

## vision

Dataset: las 20 fotos de la planta simulada (5 categorías × 4: correas, empaquetadura, manómetro diferencial, rotura de descarga, trabajo terminado); la verdad es la categoría. Acierto: componente correcto en las tres primeras, daño estructural en la rotura, y sin daño ni falla en el trabajo terminado. Prompt real de `llm/vision.py`.

| Modelo | Dónde | N | Acierto | JSON ok | p50 s | p95 s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |
|---|---|---|---|---|---|---|---|---|---|---|
| qwen3.5-4b | local | 20 | 25 % | 100 % | 58.0 | 65.4 | 1159/55 | 1.821 | 3.15 | sí |
| nemotron-vl | nube | 20 | 80 % | 100 % | 2.1 | 4.0 | 1178/72 | 1.464 | — | sí (nube) |

Descarte de `vision` (requisitos duros → acierto ≥ 75 % → p95 ≤ 60 s → el más barato):

- ✗ qwen3.5-4b: acierto 25 % < 75 %
  - fotos falladas por qwen3.5-4b: correas/02, correas/03, correas/04, empaquetadura/01, empaquetadura/02, empaquetadura/03, empaquetadura/04, manometro_diferencial/01, manometro_diferencial/02, manometro_diferencial/03, manometro_diferencial/04, rotura_descarga/01, rotura_descarga/02, rotura_descarga/03, rotura_descarga/04
- ✓ nemotron-vl: pasa (acierto 80 %, p95 4.0 s)
  - fotos falladas por nemotron-vl: rotura_descarga/01, rotura_descarga/02, rotura_descarga/03, rotura_descarga/04

Elección: **nemotron-vl** (nube).

## Elección por tarea (la más barata que resuelve)

- `extraccion`: ningún modelo medido pasa el umbral → reglas (si resuelven) o el mejor con revisión humana
- `alerta`: **gemma4-e2b** (local)
- `respuestas`: **qwen3.5-2b** (local)
- `cierre`: ningún modelo medido pasa el umbral → reglas (si resuelven) o el mejor con revisión humana
- `analisis`: ningún modelo medido pasa el umbral → reglas (si resuelven) o el mejor con revisión humana

## Cinco estrategias de router (sobre los mismos casos)

Chico = `qwen2.5-1.5b` (local), grande = `nemotron-lightning-30b` (nube). Costo por resolución = (gasto en modelos + no resueltas × USD 0.02 de derivar a una persona) ÷ resueltas. La cascada escala al grande solo si el validador en código rechaza la salida del chico.

### extraccion (25 casos)

| Estrategia | Resueltas | Escalamientos | Gasto ref. (USD) | Costo por resolución (USD) |
|---|---|---|---|---|
| siempre chico (local) | 10/25 | 0 | 0.01847 | 0.03185 |
| siempre grande (nube) | 15/25 | 0 | 0.01845 | 0.01456 |
| solo reglas | 22/25 | 0 | 0.00000 | 0.00273 |
| cascada chico → grande | 10/25 | 0 | 0.01847 | 0.03185 |
| reglas + cascada | 22/25 | 0 | 0.00210 | 0.00282 |

### cierre (21 casos)

| Estrategia | Resueltas | Escalamientos | Gasto ref. (USD) | Costo por resolución (USD) |
|---|---|---|---|---|
| siempre chico (local) | 0/21 | 0 | 0.02719 | 0.44720 |
| siempre grande (nube) | 16/21 | 0 | 0.01929 | 0.00746 |
| solo reglas | 21/21 | 0 | 0.00000 | 0.00000 |
| cascada chico → grande | 0/21 | 0 | 0.02719 | 0.44720 |
| reglas + cascada | 21/21 | 0 | 0.00000 | 0.00000 |
