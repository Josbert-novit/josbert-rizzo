"""Matriz de capacidades: tarea *visión de fotos* (Entrega 3, 4.1).

Dataset: las 20 fotos que trae la planta simulada (`/data/media/fotos/<categoria>/NN.jpg`, 5 categorías
× 4), con la categoría como verdad de campo. Se copian a `datos_local/fotos_bench/` (no se versionan):

    docker cp planta-sim-1:/data/media/fotos/. datos_local/fotos_bench/

Qué cuenta como acierto, según la categoría de la foto (sobre el `AnalisisFoto` que devuelve el modelo con
el prompt real de `sistema.llm.vision`):

    correas / empaquetadura / manometro_diferencial -> `componente` = correas / empaquetadura / manometro
    rotura_descarga                                 -> `danio_estructural` = true
    trabajo_terminado                               -> `danio_estructural` = false y `estado` != falla

Compara los perfiles con `vision: true` de `modelos.yaml`: `nemotron-vl` (nube, el elegido) y `qwen3.5-4b`
(local, CPU 4 hilos, el fallback hoy apagado). Cada resultado se guarda en `resultados/cache/` y no se repite.

    python -m evaluacion.matriz_vision medir [--modelos nemotron-vl qwen3.5-4b] [--max 20]
    python -m evaluacion.matriz_vision informe
"""

from __future__ import annotations

import argparse
import base64
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "src"))
sys.path.insert(0, str(AQUI.parent))
from evaluacion import matriz as _m  # noqa: E402

FOTOS = AQUI.parent / "datos_local" / "fotos_bench"
DATASET = AQUI / "datasets" / "vision.jsonl"
UMBRAL = 0.75
LATENCIA_MAX_S = 60.0  # la foto no está en el camino crítico (cola de salida), pero 60 s es el timeout del cliente


def _casos(maximo: int) -> list[dict]:
    casos = [json.loads(x) for x in DATASET.read_text(encoding="utf-8").splitlines() if x.strip()]
    paso = max(1, len(casos) // maximo)
    return casos[::paso][:maximo]


def acierto(salida, caso: dict) -> bool:
    e = caso["esperado"]
    if "componente" in e:
        return salida.componente == e["componente"]
    if e.get("danio_estructural") is True:
        return salida.danio_estructural is True
    return salida.danio_estructural is False and salida.estado != e.get("estado_no", "falla")


def _foto_b64(caso: dict) -> str:
    return base64.b64encode((FOTOS / caso["foto"]).read_bytes()).decode()


def _llamar_ollama(perfil, caso: dict) -> dict:
    from sistema.llm.vision import AnalisisFoto, PROMPT

    cuerpo = {
        "model": perfil.modelo, "stream": False, "think": False, "keep_alive": "30m",
        "messages": [{"role": "user", "content": PROMPT, "images": [_foto_b64(caso)]}],
        "format": AnalisisFoto.model_json_schema(),
        "options": {"temperature": 0, "num_ctx": perfil.num_ctx, "num_predict": perfil.num_predict, "num_thread": 4, "num_gpu": 0},
    }
    r = httpx.post(f"{_m.OLLAMA_URL}/api/chat", json=cuerpo, timeout=900)
    r.raise_for_status()
    d = r.json()
    return {"contenido": d["message"]["content"], "tin": d.get("prompt_eval_count", 0), "tout": d.get("eval_count", 0),
            "eval_ms": d.get("eval_duration", 0) / 1e6}


def _llamar_nim(perfil, caso: dict) -> dict:
    from sistema.llm.vision import PROMPT

    cuerpo = {
        "model": perfil.modelo, "temperature": 0, "max_tokens": perfil.num_predict,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _foto_b64(caso)}}]}],
        "chat_template_kwargs": {"enable_thinking": False},
    }
    r = httpx.post(f"{_m.NIM_URL}/chat/completions", headers={"Authorization": f"Bearer {_m._clave_nim()}"}, json=cuerpo, timeout=90)
    r.raise_for_status()
    d = r.json()
    u = d.get("usage", {})
    return {"contenido": d["choices"][0]["message"].get("content") or "", "tin": u.get("prompt_tokens", 0),
            "tout": u.get("completion_tokens", 0), "eval_ms": 0}


def medir(modelos: list[str], maximo: int) -> None:
    from sistema.llm.vision import AnalisisFoto, _extraer_json

    _m.CACHE.mkdir(parents=True, exist_ok=True)
    perfiles = _m._perfiles()
    casos = _casos(maximo)
    for id_ in modelos:
        perfil = perfiles[id_]
        hechos = _m._leer(id_, "vision")
        with _m._archivo(id_, "vision").open("a", encoding="utf-8") as f:
            for caso in casos:
                if caso["id"] in hechos:
                    continue
                t0 = time.perf_counter()
                reg = {"caso": caso["id"], "categoria": caso["categoria"]}
                try:
                    llamada = (_llamar_nim if perfil.proveedor == "nim" else _llamar_ollama)(perfil, caso)
                    reg.update(tin=llamada["tin"], tout=llamada["tout"], eval_ms=llamada["eval_ms"])
                    try:
                        salida = AnalisisFoto.model_validate(_extraer_json(llamada["contenido"]))
                        reg.update(json_ok=True, valido=True, ok=acierto(salida, caso),
                                   componente=salida.componente, danio=salida.danio_estructural, estado=salida.estado)
                    except Exception as e:  # noqa: BLE001
                        reg.update(json_ok=False, valido=False, ok=False, error=str(e)[:120])
                except Exception as e:  # noqa: BLE001
                    reg.update(tin=0, tout=0, eval_ms=0, json_ok=False, valido=False, ok=False, error=f"{type(e).__name__}: {str(e)[:100]}")
                reg["ms"] = (time.perf_counter() - t0) * 1000
                f.write(json.dumps(reg, ensure_ascii=False) + "\n")
                f.flush()
                print(f"{id_:<14} {caso['id']:<28} {'ok ' if reg['ok'] else 'MAL'} {reg['ms']/1000:6.1f} s {reg.get('error', '')}", flush=True)
        _m._ollama_ps()  # calienta la lectura; la memoria se toma una vez al final
        if perfil.donde == "local":
            memoria = json.loads((_m.RES / "memoria.json").read_text(encoding="utf-8")) if (_m.RES / "memoria.json").exists() else {}
            ps = _m._ollama_ps()
            if perfil.modelo in ps:
                memoria[f"{id_}@vision"] = round(ps[perfil.modelo], 2)
                (_m.RES / "memoria.json").write_text(json.dumps(memoria, indent=1), encoding="utf-8")


def seccion() -> list[str]:
    perfiles = _m._perfiles()
    memoria = json.loads((_m.RES / "memoria.json").read_text(encoding="utf-8")) if (_m.RES / "memoria.json").exists() else {}
    lineas = [
        "## vision", "",
        "Dataset: las 20 fotos de la planta simulada (5 categorías × 4: correas, empaquetadura, manómetro diferencial, rotura de "
        "descarga, trabajo terminado); la verdad es la categoría. Acierto: componente correcto en las tres primeras, daño "
        "estructural en la rotura, y sin daño ni falla en el trabajo terminado. Prompt real de `llm/vision.py`.", "",
        "| Modelo | Dónde | N | Acierto | JSON ok | p50 s | p95 s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    hubo, resumen = False, []
    for id_, perfil in perfiles.items():
        regs = list(_m._leer(id_, "vision").values())
        if not (perfil.vision and regs):
            continue
        hubo = True
        ram = memoria.get(f"{id_}@vision") or memoria.get(id_)
        s = _m._resumen(perfil, regs, ram)
        entra = "sí (nube)" if perfil.donde == "nube" else ("sí" if ram is not None and ram + 0.4 <= _m.RAM_OLLAMA_GB else ("no" if ram else "?"))
        lineas.append(f"| {id_} | {perfil.donde} | {s['n']} | {100*s['acierto']:.0f} % | {100*s['json']:.0f} % | {s['p50']:.1f} | "
                      f"{s['p95']:.1f} | {s['tin']:.0f}/{s['tout']:.0f} | {s['usd_1000']:.3f} | {ram if ram is not None else '—'} | {entra} |")
        fallos = [r["caso"] for r in regs if not r["ok"]]
        resumen.append((id_, perfil, s, entra, fallos))
    if not hubo:
        return ["## vision", "", "Sin datos: correr `python -m evaluacion.matriz_vision medir` (ver su docstring).", ""]
    lineas += ["", f"Descarte de `vision` (requisitos duros → acierto ≥ {100*UMBRAL:.0f} % → p95 ≤ {LATENCIA_MAX_S:.0f} s → el más barato):", ""]
    vivos = []
    for id_, perfil, s, entra, fallos in resumen:
        if s["json"] < 0.95 or entra == "no":
            lineas.append(f"- ✗ {id_}: requisito duro ({'JSON ok ' + format(100*s['json'], '.0f') + ' %' if s['json'] < 0.95 else 'no entra en RAM'})")
        elif s["acierto"] < UMBRAL:
            lineas.append(f"- ✗ {id_}: acierto {100*s['acierto']:.0f} % < {100*UMBRAL:.0f} %")
        elif s["p95"] > LATENCIA_MAX_S:
            lineas.append(f"- ✗ {id_}: p95 {s['p95']:.1f} s > {LATENCIA_MAX_S:.0f} s")
        else:
            vivos.append((id_, perfil, s))
            lineas.append(f"- ✓ {id_}: pasa (acierto {100*s['acierto']:.0f} %, p95 {s['p95']:.1f} s)")
        if fallos:
            lineas.append(f"  - fotos falladas por {id_}: {', '.join(fallos)}")
    if vivos:
        ganador = min(vivos, key=lambda v: (v[1].donde == "nube", v[2]["usd_1000"], v[2]["p95"]))
        lineas += ["", f"Elección: **{ganador[0]}** ({ganador[1].donde})."]
    return lineas + [""]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("medir")
    m.add_argument("--modelos", nargs="*", default=["nemotron-vl", "qwen3.5-4b"])
    m.add_argument("--max", type=int, default=20)
    sub.add_parser("informe")
    a = ap.parse_args()
    if a.cmd == "medir":
        medir(a.modelos, a.max)
    else:
        print("\n".join(seccion()))


if __name__ == "__main__":
    main()
