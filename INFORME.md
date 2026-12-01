# Informe — modelos, consumo y costo (Entrega 1)

## Hardware de prueba

Todo corre **local, sin GPU**: Intel Core i5-11300H (4 núcleos / 8 hilos), 32 GB RAM, Windows +
Docker Desktop. Confirmado en los logs de Ollama ("no compatible GPUs were discovered") — toda la
inferencia es CPU.

## Modelos por tarea

| Tarea | Modelo | Proveedor | Versión | Local/nube | Parámetros | Por qué |
| --- | --- | --- | --- | --- | --- | --- |
| Transcripción de audio (1.2) | `faster-whisper` modelo **small** (CTranslate2, int8) | Systran (reempaquetado de Whisper de OpenAI) | `Systran/faster-whisper-small`, revisión `536b066`; faster-whisper 1.2.1, CTranslate2 4.9.0 | **Local** | ~244 M | Tiene que seguir andando con el enlace caído (`fuga-sin-enlace` corta el acceso a internet a los 10 min) — nada que dependa de una API externa puede estar en el camino de la transcripción ni de la detección de alerta de seguridad. |
| Extracción de filas del parte (1.3) | **qwen2.5:1.5b** | Alibaba / Ollama | `qwen2.5:1.5b`, id `65ec06548149`, cuantización Q4_K_M; Ollama 0.5.4 | **Local** | 1.5 B | Mismo motivo: la extracción alimenta la detección de seguridad indirectamente (el diálogo de confirmación) y no puede depender del enlace. Un modelo de 1.5 B es lo más grande que corre con latencia aceptable (~5-10 s por llamada) en esta CPU sin GPU — se probó porque es el piso razonable para `structured output` vía Ollama. |
| Embeddings para RAG (5.1) | **bge-m3** (desde el Lote 7; antes `nomic-embed-text`) | BAAI / Ollama | `bge-m3:latest`, id `790764642607`, F16, 1024 dimensiones; Ollama 0.5.4 | **Local** | 566.7 M | Mismo criterio: sin dependencia de nube. Es el que usan las demos de la cátedra y es multilingüe. Medido con el evaluador oficial (71 preguntas): la búsqueda híbrida pasó de hit@5 0.746 con nomic a **0.901** con bge-m3 (BM25 de la cátedra: 0.845); ver la tabla de abajo y `BUGS.md` #68. El corpus va precalculado en el repo, así que en vivo solo se embebe la consulta (0.45 s de mediana). |

**Retrieval** (evaluador oficial `corpus.evaluar`, 71 preguntas, corpus de 701 fragmentos):

| Buscador | hit@1 | hit@5 | recall@5 | mrr | distractor@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Híbrida con nomic-embed-text (antes) | 0.451 | 0.746 | 0.624 | 0.587 | 0.014 |
| **Híbrida con bge-m3 + contextual chunking (la que usa el sistema)** | **0.634** | **0.901** | **0.725** | **0.747** | **0.014** |
| BM25 de la cátedra (línea de base) | 0.352 | 0.845 | 0.664 | 0.573 | 0.099 |

Versiones leídas de las imágenes Docker del sistema (`ollama list`, `ollama show` y la caché de
Hugging Face de la imagen del agente). Librerías principales: Python 3.11.18, LangChain 1.5.0,
langchain-ollama 1.1.0, Pydantic 2.14.3 y MCP SDK 2.3.0.

**No se usó ningún modelo de nube en esta entrega.** El enunciado permite nube para tareas no
críticas en tiempo real (p. ej. RAG), pero el corpus y el volumen de esta Entrega 1 no lo
justificaban — correr todo local simplifica la arquitectura (sin credenciales, sin
`HTTP_PROXY`/`HTTPS_PROXY` adicional por tarea) y evitó un modo de falla entero (indisponibilidad
de la nube) en el camino crítico de seguridad.

## Decisión de arquitectura: modelos horneados en la imagen, no bajados en el arranque

Los tres modelos se descargan **en el build de la imagen Docker** (`ollama/Dockerfile`,
`src/Dockerfile`), no la primera vez que arranca el contenedor. Encontrado corriendo la
corrección automática real (`academia2026-tp/correccion/corregir.py`) contra este repo: el
corrector borra los volúmenes entre escenario y escenario (`docker compose down -v`), así que
bajar `qwen2.5:1.5b` (986 MB) recién al arrancar tardó más de 1 minuto real — casi todo el tiempo
real que dura un escenario corto — y dejó al sistema sin publicar casi nada. Horneando los
modelos en el build, el contenedor arranca con todo listo, sin depender de la red en el camino
crítico de la corrección (ver bug #19 en `BUGS.md` para el detalle completo).

## Consumo de tokens (real, medido)

`src/sistema/llm/control.py::ConsumoTokens` cuenta tokens **reales** de la respuesta de Ollama
(`prompt_eval_count`/`eval_count` de `generation_info`, no una estimación) por cada llamada al LLM
de extracción, acumulados por nota a lo largo de todo el diálogo de confirmación (extracción
inicial + hasta 5 correcciones, `MAX_PASOS_LLM_POR_NOTA = 6`, ver 4.1).

Medido en una corrida real contra el corrector automático (escenarios `martes-tranquilo` y
`fuga-sin-enlace`, 12 partes confirmados):

| | Valor |
| --- | --- |
| Tokens totales por parte confirmado (prompt + respuesta) | 1019 – 2809, promedio ≈ **2 280** |
| Pasos de LLM por parte (extracción inicial + correcciones) | 3 – 6, la mayoría llega al tope de 6 |
| Tiempo real por llamada al LLM (CPU, sin GPU) | ~5 – 10 s |

La mayoría de los partes agota el presupuesto de 6 pasos — señal de que el diálogo de
confirmación necesita varias vueltas en la práctica (equipo ambiguo, unidad que no coincide,
valor fuera de rango), no que el límite esté mal calibrado para el caso fácil (una nota con un
solo dato claro confirma en 1-3 pasos).

## Costo aproximado

**USD 0** en inferencia: los tres modelos corren localmente vía Ollama/CTranslate2, sin llamadas a
ninguna API de pago. El costo real de esta solución es de cómputo propio (CPU del host) y
latencia (cada llamada al LLM de extracción tarda 5-10 s en esta CPU sin GPU), no de facturación
por token. Si se migrara a un modelo de nube equivalente (p. ej. un modelo chico de OpenAI o
Anthropic para la extracción), el costo aproximado por nota rondaría fracciones de centavo de
USD dado el volumen de tokens medido (~2 300 tokens/parte) — pero se decidió no hacerlo por la
dependencia de red que introduciría en el camino crítico de seguridad (ver sección anterior).

## Conclusión

Para esta entrega, el criterio de selección de modelos no fue "el más preciso disponible" sino
"el que pueda correr 100% local, con latencia aceptable en CPU, sin GPU y sin depender del
enlace a internet" — porque dos de los criterios eliminatorios (`sin_alerta_de_seguridad`,
`sistema_mudo`) y un escenario completo (`fuga-sin-enlace`) exigen que el sistema siga
funcionando con la red externa caída. Esto llevó a tres decisiones concretas, todas verificadas
en vivo contra la planta real y contra el corrector automático:

1. Transcripción y extracción 100% locales (Whisper `small` + `qwen2.5:1.5b`), nunca en la nube.
2. Un presupuesto explícito de pasos/tokens por nota (4.1), para que una extracción mal
   interpretada no genere un ida-y-vuelta indefinido con el operador.
3. Modelos horneados en la imagen Docker en vez de descargados en el arranque — la diferencia
   entre que el sistema funcione o no dentro de la ventana de tiempo real de un escenario de
   corrección fue, literalmente, esta decisión (nota de corrección: 5.8/100 sin hornear los
   modelos → 62.0/100, aprobado, con los modelos horneados y el resto de los arreglos de esta
   fase — ver `BUGS.md` #19 y la Fase 6 de `PLAN.md`).

Modelos más grandes (p. ej. `qwen2.5:7b`) probablemente extraerían con más precisión (la
exactitud de `valor` medida en 4.3 fue del 31%, el número más bajo de los tres campos — ver
`PLAN.md`), pero no se probaron en esta entrega: el tiempo de inferencia en CPU sin GPU ya es el
cuello de botella identificado (B1/A2/A3 bajos en la corrección por diálogos que no llegan a
confirmarse dentro de la ventana de tiempo real), y un modelo más grande empeoraría exactamente
eso. Queda como mejora concreta para la Entrega 2: evaluar `qwen2.5:3b` con GPU, o reducir la
cantidad de llamadas al LLM por nota en vez de agrandar el modelo.

# Informe — modelos (Entrega 2)

## Modelos nuevos

| Tarea | Modelo | Proveedor | Local/nube | Por qué |
| --- | --- | --- | --- | --- |
| Análisis de orden (`llm/analisis.py`, Fase 10) | **qwen2.5:1.5b** (mismo modelo y motivo que 1.3) | Alibaba / Ollama | Local | Desde la verificación final queda como **sugerencia** para el planificador, nunca publicada: la orden que sale es una inspección armada sin LLM (`BUGS.md` #33). En esta CPU una llamada tarda minutos, así que va acotada (`num_predict=450`, `num_ctx=4096`, listas con tope, timeout de 90 s; `BUGS.md` #30) y con menor prioridad que las notas. |
| Extracción de cierre (`llm/cierre.py`, Fase 14.2) | **qwen2.5:1.5b** (idem) | Alibaba / Ollama | Local | Mismo motivo: comparar un cierre contra la orden no puede depender de la nube. |
| Análisis de fotos (`llm/vision.py`, Fase 13) | NVIDIA NIM `nvidia/nemotron-3.5-super-vl-120b-a12b` (antes `meta/llama-3.2-90b-vision-instruct`, que NVIDIA dio de baja: responde 410) | NVIDIA (`integrate.api.nvidia.com`, API compatible OpenAI) | **Nube** | No hay un modelo de visión local liviano equivalente a Whisper/qwen2.5/nomic-embed-text que corra razonable en esta CPU sin GPU. Es aceptable que sea de nube porque el anexo lo dice explícito: con el enlace caído, el análisis de fotos queda en cola (`persistencia/fotos.py`) y se reintenta solo cuando vuelve — nunca bloquea la alerta de seguridad ni el borrador de orden (que siguen 100% locales). |

## Costo y estado de prueba en vivo

Visión probada en vivo el 20/11 con una `NVIDIA_API_KEY` del free tier de `build.nvidia.com`.
El modelo planeado, `meta/llama-3.2-90b-vision-instruct`, ya no existe en el catálogo (410 Gone).
Se reemplazó por `nvidia/nemotron-3.5-super-vl-120b-a12b`, que figura en `/v1/models`. Ese modelo
razona antes de contestar: con `max_tokens: 400` el razonamiento (~600 tokens) se comía todo y la
respuesta llegaba vacía. Se le apaga el razonamiento (`enable_thinking: false`).

| Foto del simulador | Tiempo | Resultado |
| --- | ---: | --- |
| `empaquetadura/01.jpg` | 2,4 s | componente empaquetadura, estado falla, hallazgo "goteo" |
| `manometro_diferencial/01.jpg` | 2,1 s | componente manómetro, sin lectura legible |
| `rotura_descarga/01.jpg` | 3,5 s | "imagen de muestra", sin daño estructural |
| `trabajo_terminado/01.jpg` | 2,0 s | "imagen de muestra", estado normal |

Cada llamada usa unos 800 tokens de entrada (la foto) y unos 50 de salida, dentro del free tier
(USD 0). También se probó desde un contenedor en la red de la planta, pasando por el proxy
`enlace`, igual que el agente. Limitación: el simulador no trae fotos reales (`datos/fotos` está
vacío), así que sirve una foto de muestra: un rectángulo con el título escrito abajo. El modelo
dice correctamente que no ve daño en la "rotura"; con fotos reales debería marcarlo. El resto de
los modelos nuevos (análisis, cierre) son locales — mismo costo USD 0 que en Entrega 1, mismo motivo (ver sección anterior).

### Ficha y consumo por tarea (Entrega 2)

| Tarea | Modelo y versión | Referencia | Hardware | Tokens por llamada | Costo |
| --- | --- | --- | --- | --- | --- |
| Análisis de orden | `qwen2.5:1.5b` (id `65ec06548149`, Q4_K_M), 1.5 B parámetros, Ollama 0.5.4 | ollama.com/library/qwen2.5 | Notebook i5-11300H, 4 núcleos, 32 GB RAM, sin GPU | Tope de 4096 de contexto + 450 de salida; contados con `ConsumoTokens` | USD 0 (local) |
| Cierre | Parser determinístico; `qwen2.5:1.5b` solo de respaldo | — | Ídem | 0 en los cierres reconocidos por el parser (todos los de las corridas); el respaldo usa los mismos topes | USD 0 |
| Fotos | `nvidia/nemotron-3.5-super-vl-120b-a12b` (NVIDIA NIM, API `v1`, razonamiento apagado) | build.nvidia.com/nvidia/nemotron-3.5-super-vl-120b-a12b | Nube de NVIDIA | ~800 de entrada (la foto) + ~50 de salida | USD 0 (free tier) |

**Recursos de la PC de planta**: agente 2.5 CPU / 2 GB y Ollama 1.5 CPU / 6 GB, en total 4 CPU y
8 GB como pide el contrato (`BUGS.md` #52). Corridas del 20/11 con la visión prendida:
`vision-nemotron` (7 CPU) 83.0 y `cpu4` (4 CPU, embeddings de a 1, LLM de respaldo con tope de
25 s) **88.7, sin eliminatorias**. En `fuga-sin-enlace` la foto de B-101 quedó en cola durante el
corte (`pendientes_sincronizar: 1`) y se analizó con NVIDIA cuando volvió el enlace.

**Sobre la "lista cerrada" de modelos**: el Enunciado (§04) dice que se usan "solo los de la lista
cerrada que publicamos", pero la lista no está en el Enunciado ni en los anexos, y ninguno de los
tres documentos nombra modelos de embeddings. Se eligieron modelos locales chicos que entran en la
PC de planta (4 núcleos, 8 GB, sin GPU), y para visión uno de NVIDIA como pide el Anexo 2.
Para embeddings se pasó a `bge-m3`, el que usan las demos de la cátedra (Lote 7), así que esa duda
queda resuelta. Si hiciera falta otro, se cambia con la variable `RAG_MODELO_EMBEDDINGS`
(la dimensión del vector sale sola de `rag/esquema.py`) y se reindexa, sin tocar código.

## Qué se decidió sin LLM, y por qué (verificación final, Fase 15)

Con un modelo de 1.5B en CPU, cada llamada cuesta segundos o minutos y puede salir mal. Por eso,
todo lo que se puntúa con tiempo real y se puede decidir con reglas quedó **sin LLM**, igual que la
alerta de seguridad de la Entrega 1:

| Decisión | Cómo | Dónde |
| --- | --- | --- |
| Alerta de seguridad S1-S4 | palabras clave completas sobre la transcripción | `procesamiento/seguridad.py` |
| Fallas dichas de palabra (empaquetadura, golpeteo, aceite bajo, disparo…) | palabras clave + equipo del tramo de la nota | `procesamiento/novedades.py` |
| `Escalado`/`SinNovedad` por equipo | límites de `GET /api/planta` + fallas dichas | `procesamiento/eventos.py` |
| Orden publicada (inspección `I-VIB`/`I-VAL`) | tabla fija por tipo de problema + reglas de aprobación | `procesamiento/ordenes.py::orden_inmediata` |
| Búsqueda en el corpus mientras no hay embeddings | full-text de Postgres (`tsvector`), unido al semántico por RRF | `rag/buscar.py` |

El parte por voz también pasó a **parser primero, LLM de respaldo** (Lote 5, diseño de la cátedra
para el CU1): el parser determinístico de `planta_kit` arma el borrador y entiende las respuestas
del operador; el LLM local solo interviene cuando queda texto con números sin entender.

| Parte por voz | Antes (todo LLM) | Parser primero |
| --- | ---: | ---: |
| Notas por el LLM (corrida completa) | todas | 2 de 50 (`lote5c-completa`) |
| A2 borrador al 1er intento | 21% (`lote4c`) | 66% (`lote5c`) |
| A3 parte final correcto | 21% | 69% |
| Notas cortadas a los 90 s | 10 | 0 |
| Duración de la corrida completa | 39 min | 29 min |
| Nota del corrector | 73.6 | **87.5** |

El LLM local sigue con la extracción de respaldo y la sugerencia de causa/tareas para el
planificador. Ninguna IA paga ni de nube en el camino crítico: la única llamada de nube es la de
visión (fotos), que queda en cola si no hay enlace. El costo en USD sigue siendo 0.

Los embeddings pasaron de `nomic-embed-text` (Entrega 1) a `bge-m3` en el Lote 7. Si Ollama no
respondiera, el sistema sigue andando con la mitad por palabras de la búsqueda híbrida.

## Auditoría de cumplimiento del anexo (19/11)

Se revisó el Anexo de la Entrega 2 punto por punto contra el código. Lo que faltaba o estaba roto
(detalle en `BUGS.md` #44 a #48):

| Requisito del anexo | Qué cambió |
| --- | --- |
| Cierre → `Ejecutada` (G) | Cada cierre por MQTT fallaba con `NameError` (#44). Ahora solo una orden `Aprobada` pasa a `Ejecutada` (#45). |
| Comparar el cierre con la orden | Además de lo declarado de más, marca tareas pedidas no hechas, repuestos reservados no usados, horas extra y prueba faltante o con pérdida. Se extrae el resultado de la prueba ("probé a ciento diez kilos, sin pérdida"). Validado con `cierres_ejemplo.json`. |
| `reduce_inyeccion` según la reserva real | Antes era siempre `False` (#46). |
| Las 5 causas repetidas del historial | Faltaba B-102 que cavita → filtro primario. El patrón "válvulas en dos bombas" no podía dispararse (#47). |
| Correlation ID evento → orden → cierre | Evento raíz de la orden: columna en Postgres, logs y central. |
| Repuestos con disponibilidad y costo | `GET /api/ordenes/{id}` → `repuestos_detalle`. El contrato MQTT no admite esos campos. |
| Detección de loops | La misma pregunta por cuarta vez, o más de 12 turnos, cierra el diálogo para revisión manual. |
| Visión por componente | Empaquetadura, correas, acople, manómetro, filtro y daño estructural. La foto se manda embebida: antes se mandaba una URL interna de la planta que la nube no podía abrir (#48). |

**Verificación**: 409 tests (antes 374); `evaluacion/verificar_entrega2.py` en vivo **32/32 OK**
(apagado de golpe de agente y Postgres sin perder ni duplicar órdenes, transiciones del
planificador/supervisor/inspector, cierre por MQTT, habilita de USD 960 y cola de fotos sin
enlace). Corrector oficial (`auditoria-e2-completa`, 5 escenarios): **88.0/100, sin
eliminatorias** (antes 87.5).

**Lo que sigue abajo y por qué**:
- **F3 0%**: en `sin-luz` la única falla (F07 en F-201B) no llega a la alarma antes del corte, y
  el operador lee el filtro B recién después. Resuelto en el Lote 9 con la tendencia del historian
  (ver "Lote 9" más abajo).
- **G1**: resuelto después de la auditoría (ver abajo).
- **Visión**: probada en vivo el 20/11 con Nemotron VL (ver "Costo y estado de prueba en vivo").
  Las fotos del simulador son de muestra, así que el daño estructural no se pudo ver en una foto
  real.

## G1: tarea estándar cuando la evidencia es clara, y cierre sin LLM (19/11)

El anexo pide inspección solo cuando la evidencia no alcanza. Antes proponíamos siempre I-VIB o
I-VAL, nunca se aprobaba nada y la planta nunca mandaba un cierre (G1 sin datos). Ahora:

- Con evidencia clara, la orden propone la tarea del catálogo con sus repuestos. Los casos son:
  empaquetadura, aceite bajo o correas dichos por el operador en una bomba, o el diferencial de
  un filtro en alarma sostenida. `evaluar_reglas` sigue siendo la única que decide si sale
  Aprobada. Un equipo nombrado en una alerta de seguridad nunca se aprueba solo.
- Se midió **antes** de activarlo, con las funciones del corrector, sobre 80 órdenes de 21 corridas
  guardadas: 0 aprobaciones indebidas, 0 puntos perdidos en D1 o D2.
- El cierre se lee con un parser determinístico (`procesamiento/parser_cierre.py`) armado sobre la
  transcripción real de Whisper. El LLM queda de respaldo: con los primeros cierres reales inventaba
  tareas y repuestos, y tardaba más de 90 s.

| Corrida | Nota | G1 | Nota técnica |
| --- | ---: | ---: | --- |
| `auditoria-e2-completa` | 88.0 | sin datos | nunca se aprueba nada |
| `g1-tarea-estandar` | 87.4 | 100% | cierre con LLM: inventa y frena las notas |
| `g1b-parser-cierre` | 84.7 | 50% | el parser no reconoce la transcripción real |
| `g1c-parser-whisper` | **88.7** | **100%** | versión final |

Costo: sigue en USD 0. El parser no usa modelos y el LLM local solo actúa de respaldo.


## Velocidad y fiabilidad (Lote 6, 20/11)

La corrida `vision-nemotron` dio 83.0 sin ningún bug nuevo: con la máquina cargada, Whisper tardó
13.1 s por nota de mediana (4.7 s en la mejor corrida) y 13 notas pasaron los 90 s. El problema no
eran los modelos sino cómo usaban la CPU. Cambios (detalle en `BUGS.md` #53–#64):

- **Whisper**: 2 hilos fijos en vez de uno por núcleo del host (el cgroup de 2.5 CPU lo frenaba) y
  precarga al arrancar. Elegido con `evaluacion/evaluar_whisper.py`: 90 audios armados por el
  simulador con su ruido de planta, transcritos en la imagen del agente con `--cpus 2.5`.

  | Configuración | Mediana | p90 | Notas perfectas | Al LLM |
  | --- | ---: | ---: | ---: | ---: |
  | antes (beam 5, hilos automáticos) | 4.1 s | 5.9 s | 45 | 21 |
  | **2 hilos, beam 5 (elegida)** | **3.3 s** | **4.6 s** | **45** | **21** |
  | 2 hilos, beam 2 + VAD | 2.9 s | 3.5 s | 46 | 22 |
  | 2 hilos, beam 5 + VAD | 3.8 s | 6.3 s | 44 | 23 |

  Se eligió la que no cambia ninguna transcripción; el modelo sigue siendo `small` int8.
- **Embeddings** (`bge-m3` desde el Lote 7; antes `nomic-embed-text`): precalculados una vez y
  versionados (620 textos, idénticos a los que da Ollama). En vivo ya no se embebe el corpus: 0 llamadas de embeddings por
  escenario salvo las consultas.
- **qwen2.5:1.5b**: modelos siempre cargados (`keep_alive=-1`), un pedido a la vez, 2 hilos; la
  sugerencia del análisis (que no se publica) se corta cuando llega una nota y se reintenta después.
- Tokens y costo: sin cambios (USD 0, todo local salvo la visión).

| Medida (todas las notas de la corrida) | vision-nemotron | g1c | lote6-velocidad |
| --- | ---: | ---: | ---: |
| Whisper mediana / p90 | 13.1 / 40 s | 4.7 / 10 s | **3.8 / 5.4 s** |
| Notas que esperaron >30 s en la cola | 15 | 2 | **0** |
| Notas de más de 90 s | 13 de 49 | 0 de 51 | **0 de 82** |
| Primera respuesta en la tablet, p90 | — | — | **17.3 s** |

Con los dos bugs que encontró esa corrida arreglados (`BUGS.md` #63, #64), `lote6b` dio **89.7 /
100, APRUEBA, sin eliminatorias**, con los 7 escenarios de la rúbrica: Whisper 3.0 s de mediana y
4.4 s de p90, primera respuesta en la tablet en 7.4 s (p90), 0 notas de más de 90 s.

## Tiempo de ejecución (Lote 8, 24/11)

Con bge-m3 (Lote 7), `lote7-rag` dio 89.6 pero respondía más lento. Las primeras notas de cada
escenario competían con el precalentado de Ollama: bge-m3 es más pesado que nomic, y el
precalentado llegó a 27 s. Además qwen se recargaba hasta 4 veces por escenario porque cada tarea le
pedía otro tamaño de contexto. Cambios (detalle en `BUGS.md` #69–#76):

- un solo `num_ctx` (4096) para todas las llamadas a qwen: una carga por escenario;
- el primer latido sale cuando terminó el arranque (Whisper, Ollama, corpus), con tope de 45 s:
  el corrector arranca el reloj con ese latido;
- la sugerencia del análisis (no se publica) espera 15 s sin notas antes de usar Ollama;
- menos preguntas de más y menos notas al LLM por manías de Whisper ("filtro ve", "09", "fitro",
  "Stein") y por no repetir la pregunta de equipo;
- tope del LLM de respaldo de 25 a 10 s: 11 de 14 llamadas se cortaban igual a los 25 s.

Whisper sigue con beam 5. Con `evaluar_whisper.py`, beam 2 ahorra ~0.3 s por nota pero manda una
nota más al LLM, y eso no compensa.

| Medida (todas las notas de la corrida) | lote6b | lote7-rag | lote8-velocidad | lote8b |
| --- | ---: | ---: | ---: | ---: |
| Whisper mediana / p90 | 3.0 / 4.4 s | 4.1 / 8.7 s | 3.4 / 4.3 s | **2.7 / 3.7 s** |
| Primera respuesta en la tablet, p90 | 7.4 s | 24.9 s | 5.7 s | **3.9 s** |
| Cargas de qwen por escenario | hasta 4 | hasta 4 | 1 | **1** |
| Notas de más de 90 s | 0 | 0 | 0 | 0 |
| Nota del corrector | 89.7 | 89.6 | 89.3 | **89.7** |

`lote8b` es la versión final: tope de 10 s del LLM de respaldo y "Stein" incluidos. La
duración de una corrida completa no baja (42-46 min): la marca el reloj del corrector. Cada evento
espera la respuesta del operador más 5 s de silencio, y hay 60 s de gracia por escenario. Lo que
depende del sistema es ~25 % de cada nota. Costo: sin cambios, USD 0.

## Lote 9: regla 1 alineada con el anexo y colmatación acelerada (24/11)

Sale de revisar el anexo de la Entrega 2 punto por punto contra el código y contra `lote8b`.

| Hallazgo | Qué cambió |
| --- | --- |
| Regla 1: `NO-ESTANDAR` y las órdenes sin tareas salían `Aprobada` (había un test que lo pedía) | Van siempre a revisión humana. Cada tarea se valida contra las estándar **de ese equipo**. En la sugerencia del LLM, `detiene_equipo` y `ejecutor` salen del catálogo (`BUGS.md` #77). |
| `sin-luz`: ninguna orden antes del corte (F3 0 %, D2 75 % en todas las corridas desde el Lote 4) | Detector de **colmatación acelerada** por la tendencia del historian (FC48-3 §4.2), con la ΔP corregida por caudal (§7.1) y comparada con los ciclos de cartuchos anteriores (`BUGS.md` #78). |

El detector se calibró antes de prenderlo con `evaluacion/evaluar_colmatacion.py`: el simulador
corre en proceso, con 7 escenarios y 4 semillas cada uno. Resultado final: 4 de 4 detecciones del
F07, todas entre las 09:00 y las 10:00, y 0 falsos positivos. La primera versión tenía 5 falsos
positivos, y de ahí salieron dos ajustes: descartar el transitorio después de un corte o de un
salto de caudal, y no opinar con la ΔP ya en alarma.

| Medida | lote8b | **lote9** |
| --- | ---: | ---: |
| D2 Orden adecuada a la falla | 75 % | **100 %** |
| F3 Sobrevive al corte de luz | 0 % | **100 %** |
| D1 / G1 | 100 % / 100 % | 100 % / 100 % |
| Eliminatorias | ninguna | ninguna |
| Nota del corrector | 89.7 | **95.2** |

En `lote9` la orden T-F-CAR del F-201B salió `PendienteAprobacion` a las 12:26 de planta: el
yacimiento tiene 40 FC-CART-10 y la orden pide 48. El corte de luz es a las 15:30. Después del
corte, la orden volvió con el mismo id y el mismo estado: el agente escaló de nuevo con el mismo
id del día y no se duplicó. `verificar_entrega2.py`: 32/32. 510 tests.


---

# Informe — modelos, planta o nube, sin enlace y costos (Entrega 3)

Todo lo que sigue sale de mediciones reproducibles: `python -m evaluacion.matriz informe`
(tabla completa en [evaluacion/resultados/matriz.md](evaluacion/resultados/matriz.md) y `matriz.csv`),
`evaluacion/costos.py`, `evaluacion/medir_recursos.py` y la corrida `entrega3-v2` del corrector.

## Modelos, versiones y configuración

Fijados en [src/sistema/datos/modelos.yaml](src/sistema/datos/modelos.yaml) (nada de esto está escrito
en el código de los módulos). La lista es la de las demos de la cátedra (Clase 7 y 8 de
`NovitSoftware/academia2026-ejemplos`). Verificado el 30/11 contra `Clase 7/Proveedores y modelos/appsettings.json` y `probar-modelos-nvidia.sh`: los perfiles de las demos (`qwen3.5:2b` económico, `qwen3.5:4b` generalista y visión, `bge-m3` embeddings, `nemotron-3.5-bolt-e4b` y `nemotron-3.5-lightning-30b-a3b` en la nube) coinciden con los de `modelos.yaml`; el repo no trae una lista oficial más completa. Los demás perfiles (`qwen2.5:1.5b`, `ministral-3:3b`, `gemma4:e2b`, `nemotron-3-ultra`, `nemotron-vl`) los sumé yo para comparar. Si la cátedra publica otra lista se cambia ese archivo y se vuelve a correr la matriz.

| Perfil | Modelo (tag) | Dónde | Params / cuant. | Contexto · temp. · tope de salida | Precio de lista USD/M (ent./sal.) | Estado |
|---|---|---|---|---|---|---|
| qwen2.5-1.5b | `qwen2.5:1.5b` | PC de planta (Ollama) | 1.5 B · Q4 | 4096 · 0 · 450 | 1.5 amortizado | **elegido** (respaldo local) |
| qwen3.5-2b / 4b / 9b | `qwen3.5:2b` `:4b` `:9b` | Ollama | 2 / 4 / 9 B · Q4 | 4096 · 0 · 450 | 1.5 | medido (9b: no entra, ver abajo) |
| ministral-3-3b | `ministral-3:3b` | Ollama | 3 B · Q4 | 4096 · 0 · 450 | 1.5 | medido |
| gemma4-e2b | `gemma4:e2b` | Ollama | ~2 B · Q4 | 4096 · 0 · 450 | 1.5 | medido |
| nemotron-bolt-e4b | `nvidia/nemotron-3.5-bolt-e4b` | NVIDIA NIM | — | 32 k · 0 · 600 | 0.15 / 0.6 | medido |
| **nemotron-lightning-30b** | `nvidia/nemotron-3.5-lightning-30b-a3b` | NVIDIA NIM | 30 B (3 B activos) | 32 k · 0 · 1500 | 1.0 / 4.0 | **elegido** (análisis escalado) |
| nemotron-ultra-550b | `nvidia/nemotron-3-ultra-550b-a55b` | NVIDIA NIM | 550 B | 32 k · 0 · 600 | 3.0 / 15.0 | no medido (costo/latencia sin beneficio medible) |
| nemotron-vl | `nvidia/nemotron-3.5-super-vl-120b-a12b` | NVIDIA NIM | 120 B (12 B activos) | 32 k · 0 · 400 | 1.0 / 4.0 | **elegido** (visión) |
| Whisper | `faster-whisper small` int8 | PC de planta | — | beam y VAD de `config` | local | **elegido** (único modelo de audio) |
| bge-m3 | `bge-m3` | Ollama | — | — | local | **elegido** (embeddings del RAG) |

`qwen3.5:9b` pesa 6.6 GB en disco: supera los 6 GB del contenedor de Ollama (el presupuesto de 8 GB
son 2 GB del agente + 6 GB de Ollama) aun sin KV cache, y la estimación params × bits ÷ 8 + KV cache
da lo mismo. Se descargó y se descartó por requisito duro, no se corrió.

Memoria medida de los locales (`ollama ps`, contexto 4096): `gemma4:e2b` 1.08 GB, `qwen2.5:1.5b`
1.17 GB, `qwen3.5:2b` 2.37 GB, `ministral-3:3b` 2.73 GB, `qwen3.5:4b` 3.15 GB.

## Matriz de capacidades (medida)

25 casos por tarea (21 en cierre, 22 en respuestas), de la verdad de campo de las corridas del
corrector. Locales en CPU, 4 hilos, sin GPU. Acierto contra lo que dijo realmente el operador.

| Tarea | Sin modelo (regla/parser) | Mejor local | Mejor nube | Decisión |
|---|---|---|---|---|
| Alerta de seguridad | **100 %**, 0.0 s | 100 % (`qwen2.5:1.5b`, `ministral-3:3b`, `gemma4:e2b`), 4–6 s | 100 % (`bolt`), 2 s | **Regla.** Un LLM empata en acierto y tarda segundos donde la consigna da 30 s; además `qwen3.5:2b` (24 %) y `lightning` (28 %) la fallan. |
| Extracción del parte | **88 %** (24/25 los resuelve el parser sin LLM) | 60 % (`gemma4:e2b`, `ministral-3:3b`), 11–14 s | 60 % (`lightning`), 2 s | **Parser primero**; el LLM local es respaldo (ninguno llega al 85 %). |
| Interpretación de respuestas | **100 %** | 95 % (`qwen2.5:1.5b`, `qwen3.5:2b`) | 100 % (`bolt`, `lightning`) | **Regla** (`planta_kit.respuestas`). |
| Cierre (tareas, repuestos, horas) | **100 %** | 57 % (`qwen3.5:4b`, 24 s) | 76 % (`lightning`) | **Parser** del cierre; el LLM no pasa el 85 % ni con catálogo en el prompt. |
| Transcripción | — | Whisper small int8: 1−WER 81.1 %, p95 5.5 s (sección `transcripcion` de `matriz.md`) | — | Local: no hay otro modelo de audio en la lista. |
| Análisis de la orden | — | `qwen2.5:1.5b`: 0 % (JSON 96 %, p95 25.7 s) | `lightning`: 84 % (21/25), p95 8.9 s | **Cascada**: local; si el revisor rechaza → nube. El 0 % local es esperable: pone códigos de tarea en `repuestos` o los escribe con el nombre pegado, justo lo que el revisor rechaza y escala. |
| Visión de fotos | — | `qwen3.5:4b`: 25 %, p50 58 s, 3.15 GB | `nemotron-vl`: 80 % (16/20), p95 4.0 s | **Nube**; sin enlace queda en cola. Fallback local **apagado, ahora con medición**: 25 % y 58 s por foto no lo justifican. |

Qué dice la matriz, sin maquillar:

1. **Las reglas ganan donde pueden.** Resuelven en milisegundos, cuestan 0 y aciertan igual o más que
   cualquier modelo medido. Por eso alerta, respuestas del operador y cierre no pasan por el router.
2. **El LLM local solo es respaldo.** En extracción el mejor llega a 60 %; es justo lo que se usa
   cuando el parser no entiende una nota con número (12 % de los casos).
3. **Más grande no es mejor ni más barato.** `qwen3.5:4b` es el más lento (p95 64 s en extracción, 6 tok/s)
   y no gana en acierto a `gemma4:e2b` (17 s, 17 tok/s). En nube, `lightning` falló alerta (28 %) y `bolt`
   (el económico) la clavó (100 %): el precio no predice la calidad de una tarea.
4. **Corrección a mitad de camino.** La primera medición de cierre dio 0 % en todos los modelos porque el
   prompt no incluía el catálogo de códigos; era un defecto de la prueba. Con el catálogo la nube llegó a 76 %.
   Se informa porque cambia la conclusión: sin catálogo el LLM ni siquiera puede nombrar los códigos.

### Descarte por tarea

Requisitos duros (JSON válido ≥ 95 %, entra en RAM) → umbral de acierto (alerta 99 %, respuestas 95 %,
extracción y cierre 85 %) → latencia (p95) → el más barato. Resultado completo en `matriz.md`. Ningún
modelo pasa el umbral de extracción ni de cierre; en alerta y respuestas pasan varios, pero la fila
"sin modelo" cumple los mismos umbrales a costo y latencia ~0, así que gana.

### Cinco estrategias de router sobre los mismos casos

Chico = `qwen2.5:1.5b`, grande = `nemotron-lightning-30b`. Costo por resolución = (gasto en modelos +
no resueltas × USD 0.02 de derivar a una persona) ÷ resueltas.

| Extracción (25) | Resueltas | Escal. | Gasto ref. USD | Costo/resolución USD |
|---|---|---|---|---|
| siempre chico (local) | 10 | 0 | 0.0185 | 0.0319 |
| siempre grande (nube) | 15 | 0 | 0.0185 | 0.0146 |
| solo reglas | 22 | 0 | 0 | 0.0027 |
| cascada chico → grande | 10 | 0 | 0.0185 | 0.0319 |
| **reglas + cascada** | 22 | 0 | 0.0021 | 0.0028 |

| Cierre (21) | Resueltas | Gasto ref. USD | Costo/resolución USD |
|---|---|---|---|
| siempre chico | 0 | 0.027 | 0.447 |
| siempre grande | 16 | 0.019 | 0.0075 |
| solo reglas | 21 | 0 | 0 |
| **reglas + cascada** | 21 | 0 | 0 |

Hallazgo honesto sobre la cascada: **en extracción no escaló nunca (0 escalamientos)** porque el validador en
código (JSON válido, filas con tag) aprueba salidas que son incorrectas; el LLM chico se equivoca "con
buena forma". Un validador que no conoce la respuesta correcta solo atrapa errores de forma. Para el análisis
de órdenes el validador es más fuerte (el revisor chequea citas vigentes, repuestos del catálogo y respaldo
en la evidencia), y ahí sí escala. La conclusión que se implementó: **reglas + cascada**, con la cascada
gobernada por el revisor en el análisis.

## Qué corre en la PC de planta y qué en la nube

Ver el README. En una línea: todo lo que puntúa en tiempo real o protege personas (Whisper, parser,
alerta, diálogo con la tablet, reglas de aprobación, orden inmediata) corre en la PC de planta y no usa la
red; la nube solo entra para lo que no cabe o no gana en 4 CPU / 8 GB sin GPU (visión y el análisis
escalado) y siempre con una salida local o una cola.

## Mediciones en 4 CPU / 8 GB, sin GPU

Corrida `entrega3-v2` (3 escenarios, valores por defecto del corrector), muestreo cada 5 s de `docker stats`:

| Servicio | Límite | CPU % prom / pico | RAM MiB prom / pico |
|---|---|---|---|
| agente | 2.5 CPU / 2 GiB | 45 / 250 | 814 / 966 |
| ollama | 1.5 CPU / 6 GiB | 70 / 176 | 2597 / 2961 |
| postgres | — | 10 / 117 | 66 / 86 |
| central | — | 1 / 74 | 47 / 48 |

Pico de RAM del sistema (agente + ollama + postgres + central): **≈ 4.1 GiB de 8**. Arranque (`python -m evaluacion.medir_recursos arranque --archivo <log>`, sobre los logs de `entrega3-v2`): **en frío** 16.0, 12.9 y 11.1 s internos (21, 17 y 17 s de reloj desde que el agente se conecta al broker); **tras el corte de luz de `sin-luz`** 36.5 s internos y 44 s de reloj (el agente ve `planta/energia` a las 13:27:03, se reconecta al broker a las 13:27:13 y termina de prepararse a las 13:27:57). Es más lento que el frío porque Ollama y Whisper vuelven a cargar mientras ya llegan notas: la primera nota después del corte tardó 20.8 s hasta su primer mensaje. Tokens/s y latencia por modelo local (CPU, 4 hilos): columna `tok/s` y `p50/p95` de la
matriz (p. ej. `qwen2.5:1.5b` 21 tok/s y 7.4 s por extracción; `gemma4:e2b` 17 tok/s y 11.4 s).
Latencia por nota de la corrida del corrector: `python -m evaluacion.latencias entrega3-v2`.

## Costos

Precios de lista de referencia de la cátedra; **costo real de esta entrega: USD 0** (Ollama local + NVIDIA NIM
free tier). Salen de `costo_ref_usd` de la traza (`GET /api/costos/resumen`) y de `evaluacion/costos.py`.

Costo por llamada medido (tokens reales de la matriz, USD de referencia): extracción de respaldo ≈ 0.00073
(local) · alerta por LLM 0.0002 (no se usa) · cierre por LLM ≈ 0.0009–0.0013 (no se usa).

**Presupuesto para 1.000 notas** (supuestos explícitos: 12 % de las notas llegan al LLM de respaldo, medido
en la matriz; 0.15 órdenes por nota; análisis ≈ 2.500 tokens de entrada y 400 de salida; 30 % de los
análisis escalan a la nube; 0.15 fotos por nota; visión ≈ 0.001 USD por foto):

| Concepto | USD referencia |
|---|---|
| Notas: 120 extracciones de respaldo × 0.00073 | 0.09 |
| Análisis local de 150 órdenes × 0.0044 | 0.65 |
| Escalamiento a nube de 45 análisis × 0.0041 | 0.18 |
| Visión de 150 fotos × 0.001 | 0.15 |
| **Total** | **≈ 1.07** (real: 0) |

A esta escala el costo es despreciable; lo que compra el router es independencia del enlace y latencia, no ahorro.

**Caching y reducción de contexto.** (1) Caché de respuestas de nube por hash (modelo + mensajes
filtrados + esquema) en `MEDIA_DIR/cache_llm`: una repetición o un reintento de la cola no se vuelve a
pagar (test `test_cache_de_respuestas…`). (2) Prefijo estable arriba (`ANALISIS_PREFIJO_ESTABLE=1`): hints y documentos primero, lo variable al final. Medido con el corrector (7 escenarios, valores por defecto): flag apagado **94.5**, flag encendido **94.6**; es decir, sin diferencia de acierto, y el ahorro por caché de prefijo solo existe con un proveedor que lo cobre más barato (a USD 1.07 por 1.000 notas no cambia la decisión). Queda **apagado por defecto**. Medición del caché de prefijo de NIM (`nemotron-lightning-30b`, 3 llamadas con un prefijo fijo de ≈ 6.000 tokens y una pregunta distinta al final): la 1.ª, 0 tokens cacheados; la 2.ª (otra pregunta) y la 3.ª (repetida), 4.224 de 5.975 (**71 %**). El proveedor sí cachea un prefijo estable, así que el flag solo rinde si arriba va lo que se repite; hoy el costo real es USD 0 y la traza persistida no guarda `tokens_cacheados` (solo lo usa `costo_ref`), por eso no se vio en las corridas. Antes de esta medición el flag no tenía efecto: `armar_contexto` dejaba el hint y los fragmentos RAG fuera del prompt (`BUGS.md` #79, corregido). (3) El costo de referencia usa el prefijo
en caché al 10 %. (4) Topes que ya existían: 5 lecturas del historiador, tope de caracteres de citas
(`RAG_MAX_CARACTERES_CONTEXTO`), `num_predict` por llamada.

**Degradación controlada.** Sin `NVIDIA_API_KEY`, sin enlace, o con `ROUTER_NUBE=0`, el sistema sigue:
parte y alerta salen igual; el análisis cae al modelo local; la visión y el análisis diferido esperan en
`cola_salida` (solo se encolan si la clave existe, para no dejar pendientes eternos). Tests:
`tests/test_degradacion.py`. 429 con `Retry-After` se espera (tope 10 s) y si no alcanza se cae al local.

**Punto de equilibrio, equipo propio vs. API.** Un equipo propio equivalente (≈ USD 1.500 en 36 meses +
energía ≈ USD 10/mes) cuesta ≈ **USD 52 por mes** fijos. A USD 1.07 por 1.000 notas, la API recién empata
con ≈ **48.000 notas por mes**. Una planta como esta genera una fracción mínima de ese volumen, por lo que
por costo la API ganaría; se corre local porque lo exige la consigna (operar sin enlace, latencia de la alerta
y de los datos de la planta), no por ahorro.

## Registro de decisiones y operación sin enlace

`GET /api/traza?nota_id=&orden_id=&tarea=&desde=` devuelve cada paso: modelo, dónde corrió, tool y
argumentos, tokens, costo real y de referencia, ms, resultado o error. Incluye las decisiones del router
(regla que decidió y motivo) y qué datos se taparon antes de salir a la nube. Cola de salida: en
`tormenta-perfecta` `pendientes_sincronizar` llegó a 3 durante el corte y volvió a 0; en `fuga-sin-enlace` y
`sin-luz` llegó a 1 y volvió a 0 (E1, E2 y E3 al 100 % en `entrega3-v1` y `entrega3-v2`).

## Límites conocidos

- El análisis en nube fallaba por JSON cortado (`num_predict` 600) en `entrega3-v1`; se subió a 1500 y se verificó con una llamada real a Nemotron lightning (devolvió un `Diagnostico` válido con 3 causas y tareas `I-VAL`/`I-VIB`). No se vio el análisis diferido de punta a punta dentro del corrector: en `entrega3-v2` la cola solo se ejercitó con fotos. La ruta está cubierta por tests.
- La matriz mide 4 tareas con LLM sobre 21–25 casos cada una: sirve para decidir, no para intervalos de
  confianza. Alerta tiene solo 2 casos positivos en las corridas disponibles.
- Análisis y visión sí están en la matriz, con límites: el análisis se midió con contexto reducido (evento + catálogo de tareas, sin manuales ni historian; 25 casos; la verdad es la regla D2 del corrector: una tarea que resuelve la falla o la inspecciona). Sin el catálogo en el contexto `lightning` sacó 40 % porque inventaba códigos (defecto de la prueba, corregido). La visión usa las 20 fotos de la planta simulada, que son figuras con epígrafe: `nemotron-vl` falla las 4 de "rotura de descarga" (no ve daño estructural en un dibujo), así que el 80 % no predice el acierto con fotos reales. El fallback local de visión queda apagado.
- La captura de la traza de `entrega3-v2` es del último escenario (`sin-luz`): 9 notas y 1 orden.
- Las mediciones de latencia local son del Ollama del host forzado a 4 hilos y sin GPU, no del contenedor
  con límite de CPU; la RAM y el comportamiento bajo límites vienen de la corrida del corrector.
