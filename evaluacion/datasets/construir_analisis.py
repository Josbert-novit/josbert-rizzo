"""Dataset de la tarea *análisis de la orden* (Entrega 3, 4.1) con la verdad de campo del corrector.

Por cada falla real de la planta (`historia` de las corridas guardadas, salvo F10: sensor con deriva, que
no exige orden) toma el primer evento escalado del mismo equipo publicado después, tal como lo vio el
sistema (`sistema/eventos`), y como verdad las tareas que la rúbrica D2 acepta: las que *resuelven* ese
código de falla en el catálogo de la planta más la inspección (`I-VIB`, `I-VAL`).

    python -m evaluacion.datasets.construir_analisis      # escribe analisis.jsonl

Límite: la verdad es "una tarea que sirve", no la orden exacta; y el contexto que ve el modelo en la
matriz es el evento + el hint de falla, sin manuales ni historian (eso necesita la planta y Postgres).
"""

from __future__ import annotations

import glob
import importlib.util
import json
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[2]
CORRIDAS = RAIZ / "academia2026-tp" / "correccion" / "corridas"
INSPECCION = {"I-VIB", "I-VAL"}
IGNORADAS = {"F10"}


def _catalogo() -> dict:
    spec = importlib.util.spec_from_file_location("catalogo", RAIZ / "academia2026-tp" / "planta" / "sim" / "planta_sim" / "catalogo.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.TAREAS


def construir() -> list[dict]:
    tareas = _catalogo()
    casos, vistos = [], set()
    for archivo in sorted(glob.glob(str(CORRIDAS / "*" / "*.json"))):
        if archivo.endswith(("meta.json", "resultado.json")):
            continue
        try:
            datos = json.loads(Path(archivo).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(datos, dict) or "historia" not in datos or "registro" not in datos:
            continue
        origen = Path(archivo).parent.name + "/" + Path(archivo).stem
        eventos = [r["payload"] for r in datos["registro"] if r["topico"] == "sistema/eventos" and r.get("valido", True)]
        for f in (e for e in datos["historia"] if e["tipo"] == "falla" and e.get("codigo") not in IGNORADAS):
            desde = datetime.fromisoformat(f["ts"])
            ev = next((e for e in eventos if e.get("tipo") == "Escalado" and e.get("equipo") == f["equipo"]
                       and datetime.fromisoformat(e["ts"]) >= desde), None)
            if ev is None or (f["codigo"], ev["resumen"]) in vistos:
                continue
            vistos.add((f["codigo"], ev["resumen"]))
            sirve = sorted({t for t, d in tareas.items() if f["codigo"] in d["resuelve"]} | INSPECCION)
            casos.append({"id": f"{origen}:{f['id']}", "falla": f["codigo"], "equipo": f["equipo"], "tipo": ev["tipo"],
                          "ts": ev["ts"], "resumen": ev["resumen"], "esperado": sirve})
    return casos


if __name__ == "__main__":
    filas = construir()
    (AQUI / "analisis.jsonl").write_text("\n".join(json.dumps(f, ensure_ascii=False) for f in filas) + "\n", encoding="utf-8")
    print(f"analisis: {len(filas)} casos")
