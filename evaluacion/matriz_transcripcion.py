"""Fila de la matriz para la tarea *transcripción* (Entrega 3, 4.1).

Whisper es el único modelo de audio de la lista, así que no compite: se mide para completar la
matriz con las mismas columnas que las demás tareas (acierto, latencia, costo, memoria, si entra
en 4 CPU / 8 GB). Usa lo que ya midió `evaluar_whisper.py`:

- `datos_local/whisper_bench/manifiesto.json`: texto de referencia de cada nota (el que se
  sintetizó a audio con la voz y el ruido de planta).
- `datos_local/whisper_bench/transcripciones_<config>.json`: lo que devolvió Whisper, con segundos
  de CPU y duración del audio.

Acierto = 1 − WER (tasa de error de palabras, con minúsculas, sin tildes ni puntuación y con los números
escritos en palabras, para no castigar diferencias de formato que el parser no ve). Latencia = segundos de transcripción por nota.

    python -m evaluacion.matriz_transcripcion
"""

from __future__ import annotations

import json
import re
import statistics
import sys
import unicodedata
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "src"))
from planta_kit.numeros import numero_a_palabras  # noqa: E402
CARPETA = AQUI.parent / "datos_local" / "whisper_bench"
RES = AQUI / "resultados"
CONFIG_PRODUCCION = "h2-b5"  # 2 hilos, beam 5, sin VAD: lo que fija config.py (WHISPER_HILOS/BEAM/VAD)
RAM_AGENTE_PICO_GB = 0.94  # pico del agente en `entrega3-v2` (966 MiB), Whisper incluido
LATENCIA_MAX_S = 10.0  # la transcripción corre antes de la alerta (30 s de consigna)


_NUMERO = re.compile(r"\d+(?:[.,]\d+)?")


def _numero_en_palabras(m: re.Match) -> str:
    """Whisper escribe "114" donde la referencia dice "ciento catorce": ambos lados van a palabras
    para no contar como error una diferencia de formato que el parser de números entiende igual."""
    entero, _, decimal = m.group().replace(".", ",").partition(",")
    texto = numero_a_palabras(int(entero))
    return f" {texto} coma {numero_a_palabras(int(decimal))} " if decimal else f" {texto} "


def _normalizar(texto: str) -> list[str]:
    texto = _NUMERO.sub(_numero_en_palabras, texto)
    s = unicodedata.normalize("NFD", texto.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9ñ ]+", " ", s).split()


def wer(referencia: str, hipotesis: str) -> float:
    """Distancia de edición a nivel palabra sobre largo de la referencia."""
    r, h = _normalizar(referencia), _normalizar(hipotesis)
    if not r:
        return 0.0 if not h else 1.0
    fila = list(range(len(h) + 1))
    for i, pr in enumerate(r, 1):
        nueva = [i]
        for j, ph in enumerate(h, 1):
            nueva.append(min(fila[j] + 1, nueva[j - 1] + 1, fila[j - 1] + (pr != ph)))
        fila = nueva
    return fila[-1] / len(r)


def _p(valores: list[float], q: float) -> float:
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, int(round(q * (len(ordenados) - 1))))]


def medir(config: str) -> dict | None:
    archivo = CARPETA / f"transcripciones_{config}.json"
    manifiesto_ruta = CARPETA / "manifiesto.json"
    if not archivo.exists() or not manifiesto_ruta.exists():
        return None
    manifiesto = {n["clave"]: n for n in json.loads(manifiesto_ruta.read_text(encoding="utf-8"))}
    res = json.loads(archivo.read_text(encoding="utf-8"))
    errores, tiempos, audio = [], [], []
    for clave, r in res.items():
        n = manifiesto.get(clave)
        if n is None:
            continue
        errores.append(wer(n["texto"], r["texto"]))
        tiempos.append(r["s"])
        audio.append(r["audio_s"])
    if not errores:
        return None
    return {
        "config": config, "n": len(errores), "acierto": 1 - statistics.mean(errores),
        "p50": statistics.median(tiempos), "p95": _p(tiempos, 0.95), "x_audio": sum(tiempos) / sum(audio),
    }


def seccion() -> list[str]:
    configs = sorted(p.stem.removeprefix("transcripciones_") for p in CARPETA.glob("transcripciones_*.json"))
    filas = [m for c in configs if (m := medir(c))]
    if not filas:
        return ["## transcripcion", "", "Sin datos: correr `evaluacion/evaluar_whisper.py generar` y `transcribir` (ver su docstring).", ""]
    lineas = [
        "## transcripcion", "",
        "Whisper `small` int8 (faster-whisper): único modelo de audio de la lista, no compite. Acierto = 1 − WER contra el "
        "texto que se sintetizó a audio (90 notas con la voz y el ruido de planta). Costo de nube: 0 (local). "
        f"RAM: pico del agente completo, Whisper incluido (`entrega3-v2`).", "",
        "| Configuración | Dónde | N | Acierto (1−WER) | p50 s | p95 s | s de CPU por s de audio | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for m in filas:
        marca = " **(producción)**" if m["config"] == CONFIG_PRODUCCION else ""
        lineas.append(
            f"| {m['config']}{marca} | local | {m['n']} | {100*m['acierto']:.1f} % | {m['p50']:.1f} | {m['p95']:.1f} | "
            f"{m['x_audio']:.2f} | 0 | {RAM_AGENTE_PICO_GB} | sí |")
    prod = next((m for m in filas if m["config"] == CONFIG_PRODUCCION), None)
    if prod:
        veredicto = "pasa" if prod["p95"] <= LATENCIA_MAX_S else f"p95 {prod['p95']:.1f} s > {LATENCIA_MAX_S:.0f} s"
        lineas += ["", f"Elección: **Whisper small int8, configuración `{CONFIG_PRODUCCION}`** (local, sin alternativa en la lista): "
                       f"acierto {100*prod['acierto']:.1f} %, p95 {prod['p95']:.1f} s por nota ({veredicto})."]
    return lineas + [""]


if __name__ == "__main__":
    print("\n".join(seccion()))
