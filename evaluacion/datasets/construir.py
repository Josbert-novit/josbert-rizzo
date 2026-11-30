"""Arma los datasets de evaluación por tarea (Entrega 3, 4.1 — Fase 19.1) con lo que YA hay: la
verdad de campo de las corridas del corrector (`academia2026-tp/correccion/corridas/*/<escenario>.json`)
y la transcripción real de Whisper de cada nota (del log del agente). No se inventa nada.

    python -m evaluacion.datasets.construir          # escribe los .jsonl de esta carpeta

Tareas:
- `extraccion`: texto transcripto → valores (tag, valor) que dijo el operador.
- `alerta`: texto transcripto → S1..S4 o ninguna (las notas con peligro son pocas: la verdad dice cuáles).
- `respuestas`: respuesta del operador a una pregunta de desambiguación → equipo al que se refiere.
- `cierre`: relato de cierre de un contratista → tareas, repuestos y horas.
Transcripción, análisis de órdenes y visión se miden con otros datos: ver `evaluacion/matriz.py`.
"""

from __future__ import annotations

import glob
import json
import re
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[2]
CORRIDAS = RAIZ / "academia2026-tp" / "correccion" / "corridas"

_TRANSCRIPCION = re.compile(r"nota (\S+): audio=\S+ fotos=\d+ transcripcion='(.*?)' filas=")
_TAGS_POR_PREFIJO = {
    "B": ["B-101", "B-102", "B-103"],
    "F": ["F-201A", "F-201B"],
}


def _leer_corridas() -> list[tuple[str, dict, dict[str, str]]]:
    salida = []
    for archivo in sorted(glob.glob(str(CORRIDAS / "*" / "*.json"))):
        if archivo.endswith(("meta.json", "resultado.json")):
            continue
        try:
            datos = json.loads(Path(archivo).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(datos, dict) or "verdad" not in datos:
            continue
        log = Path(archivo).with_suffix(".log")
        transcripciones = dict(_TRANSCRIPCION.findall(log.read_text(encoding="utf-8", errors="replace"))) if log.exists() else {}
        salida.append((Path(archivo).parent.name + "/" + Path(archivo).stem, datos, transcripciones))
    return salida


def construir() -> dict[str, list[dict]]:
    extraccion, alerta, respuestas, cierre = [], [], [], []
    vistos: set[tuple[str, str]] = set()
    for origen, datos, transcripciones in _leer_corridas():
        for v in datos["verdad"]:
            if v.get("tipo") == "dialogo":
                correcta, texto = v.get("respuesta_correcta"), v.get("respuesta")
                if correcta and texto and ("resp", texto + correcta) not in vistos:
                    vistos.add(("resp", texto + correcta))
                    prefijo = correcta[0]
                    respuestas.append({
                        "id": f"{origen}:{v['mensaje_id'][:8]}", "pregunta": "¿A cuál equipo te referís?",
                        "candidatos": _TAGS_POR_PREFIJO.get(prefijo, [correcta]), "respuesta": texto, "esperado": correcta,
                    })
            elif v.get("tipo") == "cierre":
                texto = v.get("texto")
                if texto and ("cierre", texto) not in vistos:
                    vistos.add(("cierre", texto))
                    cierre.append({
                        "id": f"{origen}:{v['nota_id'][-24:]}", "texto": texto,
                        "esperado": {"tareas": v.get("tareas_dichas", []), "repuestos": v.get("repuestos_dichos", []),
                                     "horas": v.get("horas_dichas")},
                    })
            elif "items" in v:
                texto = transcripciones.get(v["nota_id"]) or v.get("texto")
                if not texto or ("nota", texto) in vistos:
                    continue
                vistos.add(("nota", texto))
                codigo = v.get("seguridad")
                alerta.append({"id": f"{origen}:{v['nota_id']}", "texto": texto, "esperado": codigo or "ninguna"})
                valores = [{"tag": i["tag"], "valor": i["valor"]} for i in v["items"] if i.get("valor") is not None]
                if valores and not codigo:
                    extraccion.append({"id": f"{origen}:{v['nota_id']}", "texto": texto, "esperado": valores})
    return {"extraccion": extraccion, "alerta": alerta, "respuestas": respuestas, "cierre": cierre}


def escribir() -> None:
    for tarea, filas in construir().items():
        (AQUI / f"{tarea}.jsonl").write_text(
            "\n".join(json.dumps(f, ensure_ascii=False) for f in filas) + "\n", encoding="utf-8"
        )
        positivas = f", {sum(f['esperado'] != 'ninguna' for f in filas)} con peligro" if tarea == "alerta" else ""
        print(f"{tarea}: {len(filas)} casos{positivas}")


if __name__ == "__main__":
    escribir()
