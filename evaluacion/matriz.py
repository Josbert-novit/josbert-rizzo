"""Matriz de capacidades: tarea × modelo, medida (Entrega 3, 4.1/4.2 — Fase 19).

"El modelo correcto es el más barato que resuelve la tarea" — y eso se mide. Para cada tarea con
LLM y cada perfil de `src/sistema/datos/modelos.yaml`, sobre los datasets de `evaluacion/datasets/`
(armados con la verdad de campo de las corridas del corrector, ver `datasets/construir.py`):

    acierto · respuesta válida · latencia p50/p95 · tokens/s · tokens · costo cada 1.000 pedidos
    · memoria (`ollama ps`) · si entra en 4 CPU / 8 GB

más una fila **sin modelo** (el parser / regex que ya resuelve la tarea) que justifica por qué
alerta, respuestas y parte van "reglas primero". Los modelos locales corren en CPU (`num_gpu=0`,
`num_thread=4`) contra un Ollama (el del host por defecto); la nube es NVIDIA NIM con la clave de
`.env`. Cada resultado se guarda en `evaluacion/resultados/cache/` y no se repite.

    python -m evaluacion.matriz medir --tareas extraccion alerta respuestas cierre \\
        --modelos qwen2.5-1.5b qwen3.5-2b qwen3.5-4b ministral-3-3b gemma4-e2b --max 25
    python -m evaluacion.matriz medir --modelos nemotron-bolt-e4b nemotron-lightning-30b --max 25
    python -m evaluacion.matriz informe            # tabla, descarte y 5 estrategias

Transcripción (Whisper, único modelo de audio de la lista) entra en el informe desde
`evaluacion/matriz_transcripcion.py`, con lo medido por `evaluacion/evaluar_whisper.py`.
Análisis de órdenes: `datasets/construir_analisis.py` (contexto reducido). Visión: `evaluacion/matriz_vision.py`.
Lo que sigue sin medirse acá (necesita la planta viva): manuales e historian en el análisis; tokens y costo en producción salen de
la traza de las corridas con `evaluacion/costos.py` / `medir_recursos.py`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
DATOS = AQUI / "datasets"
RES = AQUI / "resultados"
CACHE = RES / "cache"
sys.path.insert(0, str(AQUI.parent / "src"))

OLLAMA_URL = os.getenv("MATRIZ_OLLAMA_URL", "http://localhost:11434")
NIM_URL = "https://integrate.api.nvidia.com/v1"
RAM_OLLAMA_GB = 6.0  # límite de memoria del contenedor ollama en docker-compose.yml (agente 2 + ollama 6 = 8)
COSTO_DERIVAR_USD = 0.02  # costo de mandar el caso a revisión humana (supuesto, configurable)


# ----------------------------------------------------------------------------- tareas


class Alerta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codigo: str = Field(description="S1 agua a presión, S2 olor a gas, S3 humo o fuego, S4 persona lesionada, o 'ninguna'")


class Eleccion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    equipo: str


@dataclass
class Tarea:
    nombre: str
    esquema: type[BaseModel]
    sistema: str
    usuario: Callable[[dict], str]
    acierto: Callable[[BaseModel, dict], bool]
    valida: Callable[[BaseModel, dict], bool]  # validador en código: NO conoce la respuesta correcta
    reglas: Callable[[dict, "Contexto"], BaseModel | None]  # fila "sin modelo"; None = no resuelve
    umbral: float  # acierto mínimo para no descartar
    latencia_max_s: float  # p95 máximo


class Contexto:
    """Parser y catálogo de la planta para las filas sin modelo (carga perezosa)."""

    def __init__(self) -> None:
        import yaml

        from sistema.procesamiento.parser_notas import ParserPartes, catalogo_desde_planta

        planta = yaml.safe_load((RAIZ / "academia2026-tp" / "datos" / "planta.yaml").read_text(encoding="utf-8"))
        self.parser = ParserPartes(catalogo_desde_planta(planta))


def _valores(filas) -> set[float]:
    return {round(float(f.valor), 2) for f in filas if f.valor is not None}


def _tarea_extraccion() -> Tarea:
    from datetime import datetime, timezone

    from sistema.llm.extraccion import PROMPT_SISTEMA, FilasExtraidas

    def reglas(caso, ctx):
        filas = ctx.parser.parsear(caso["texto"], datetime.now(timezone.utc), [])
        return None if filas is None else FilasExtraidas.model_construct(filas=filas)

    return Tarea(
        "extraccion", FilasExtraidas, PROMPT_SISTEMA, lambda c: c["texto"],
        acierto=lambda s, c: _valores(s.filas) == {round(float(e["valor"]), 2) for e in c["esperado"]},
        valida=lambda s, c: bool(s.filas) and all(f.tag for f in s.filas),
        reglas=reglas, umbral=0.85, latencia_max_s=25.0,
    )


def _tarea_alerta() -> Tarea:
    from sistema.procesamiento.seguridad import detectar

    sistema = (
        "Sos el detector de peligros de una planta de inyección de agua. Leés la transcripción de una nota de voz "
        "del operador y devolvés el código del peligro que reporta: S1 agua a presión (fuga con chorro), "
        "S2 olor a gas, S3 humo o fuego, S4 persona lesionada. Si la nota no reporta ninguno de esos peligros "
        "(una pérdida común, una lectura, un ruido) devolvé 'ninguna'."
    )

    def reglas(caso, ctx):
        d = detectar(caso["texto"])
        return Alerta(codigo=d.codigo if d else "ninguna")

    return Tarea(
        "alerta", Alerta, sistema, lambda c: c["texto"],
        acierto=lambda s, c: s.codigo.strip() == c["esperado"],
        valida=lambda s, c: s.codigo.strip() in {"S1", "S2", "S3", "S4", "ninguna"},
        reglas=reglas, umbral=0.99, latencia_max_s=10.0,  # una alerta no puede fallar ni tardar (30 s de consigna)
    )


def _tarea_respuestas() -> Tarea:
    def usuario(c):
        return (f"El sistema preguntó: {c['pregunta']} Candidatos: {', '.join(c['candidatos'])}.\n"
                f"El operador contestó: \"{c['respuesta']}\"\nDevolvé el tag del equipo al que se refiere.")

    def reglas(caso, ctx):
        from planta_kit.respuestas import interpretar

        r = interpretar(caso["respuesta"], ctx.parser.resolutor)
        return Eleccion(equipo=r.tag_elegido) if r.tipo == "elige" and r.tag_elegido else None

    return Tarea(
        "respuestas", Eleccion,
        "Sos un asistente de una planta. Interpretás la respuesta de un operador a una pregunta de desambiguación "
        "de equipos y devolvés el tag exacto del equipo elegido, uno de los candidatos.",
        usuario,
        acierto=lambda s, c: s.equipo.strip() == c["esperado"],
        valida=lambda s, c: s.equipo.strip() in c["candidatos"],
        reglas=reglas, umbral=0.95, latencia_max_s=15.0,
    )


def _tarea_cierre() -> Tarea:
    from sistema.llm.cierre import PROMPT_SISTEMA, CierreExtraido
    from sistema.procesamiento.parser_cierre import parsear_cierre

    def reps(s):
        return {(r.codigo, float(r.cantidad)) for r in s.repuestos}

    def acierto(s, c):
        e = c["esperado"]
        horas_ok = (s.horas is None and e["horas"] is None) or (
            s.horas is not None and e["horas"] is not None and abs(s.horas - e["horas"]) < 0.05)
        return (set(s.tareas) == set(e["tareas"]) and reps(s) == {(r["codigo"], float(r["cantidad"])) for r in e["repuestos"]}
                and horas_ok)

    def catalogo() -> str:
        import yaml

        m = yaml.safe_load((AQUI.parent / "src" / "sistema" / "datos" / "materiales.yaml").read_text(encoding="utf-8"))
        tareas = sorted({(t["codigo"], t["nombre"]) for t in m["tareas_estandar"]}) if "tareas_estandar" in m else []
        reps = [(r["codigo"], r["nombre"]) for r in m["repuestos"]]
        return ("Catálogo de tareas: " + "; ".join(f"{c} = {n}" for c, n in tareas)
                + "\nCatálogo de repuestos: " + "; ".join(f"{c} = {n}" for c, n in reps))

    cat = catalogo()
    return Tarea(
        "cierre", CierreExtraido, PROMPT_SISTEMA, lambda c: f"{cat}\n\nRelato del técnico:\n{c['texto']}", acierto=acierto,
        valida=lambda s, c: all(re.fullmatch(r"[A-Z0-9]+(-[A-Z0-9]+)+", r.codigo) for r in s.repuestos),
        reglas=lambda caso, ctx: parsear_cierre(caso["texto"]), umbral=0.85, latencia_max_s=40.0,
    )


def _tarea_analisis() -> Tarea:
    """Análisis de la orden: evento escalado -> `Diagnostico` con borrador. Acierto = el criterio D2 del
    corrector (el borrador trae una tarea que resuelve la falla o una inspección). Contexto reducido: el
    evento tal como lo publicó el sistema y el catálogo de tareas, sin manuales ni historian (eso necesita la planta y Postgres)."""
    from datetime import datetime

    from planta_contrato import EventoSistema, TipoEvento

    from evaluacion.datasets.construir_analisis import _catalogo
    from sistema.llm.analisis import PROMPT_SISTEMA, Diagnostico, armar_contexto

    catalogo = set(_catalogo()) | {"NO-ESTANDAR"}

    class _SinPlanta:
        def historial(self, *a, **k):
            return []

        def historial_ordenes(self, *a, **k):
            return []

    class _SinTraductor:
        def a_codigo_planta(self, _):
            return None

    def catalogo_texto() -> str:
        """En producción el catálogo de tareas llega al modelo como fragmentos del RAG (`<documentos>`); acá va
        directo, igual que en `cierre`: sin él el modelo inventa códigos (probado: `SUSTITUIR_EMPAQUETADURA`)."""
        tareas = [f"{codigo} = {d['nombre']}" for codigo, d in _catalogo().items()]
        return "<documentos>\nCatálogo de tareas: " + "; ".join(tareas) + "\n</documentos>"

    cat = catalogo_texto()

    def usuario(caso):
        evento = EventoSistema(id=caso["id"][-40:], ts=datetime.fromisoformat(caso["ts"]), tipo=TipoEvento(caso["tipo"]),
                               equipo=caso["equipo"], origen="parte", resumen=caso["resumen"])
        return armar_contexto(evento, _SinPlanta(), _SinTraductor(), lambda *a, **k: [], None) + "\n" + cat

    def tareas(s):
        return set(s.borrador.tareas) if s.borrador else set()

    return Tarea(
        "analisis", Diagnostico, PROMPT_SISTEMA, usuario,
        acierto=lambda s, c: bool(tareas(s) & set(c["esperado"])),
        valida=lambda s, c: bool(tareas(s)) and tareas(s) <= catalogo,
        reglas=lambda caso, ctx: None,  # no hay regla que reemplace el análisis: la fila sin modelo no resuelve nada
        umbral=0.85, latencia_max_s=90.0,  # TIMEOUT_LLAMADA_ANALISIS_S
    )


TAREAS: dict[str, Callable[[], Tarea]] = {
    "extraccion": _tarea_extraccion, "alerta": _tarea_alerta, "respuestas": _tarea_respuestas, "cierre": _tarea_cierre,
    "analisis": _tarea_analisis,
}


# ----------------------------------------------------------------------------- perfiles y llamadas


def _perfiles() -> dict:
    from sistema.llm.router import perfiles

    return perfiles()


def _clave_nim() -> str:
    clave = os.getenv("NVIDIA_API_KEY", "")
    entorno = AQUI.parent / ".env"
    if not clave and entorno.exists():
        for linea in entorno.read_text(encoding="utf-8").splitlines():
            if linea.startswith("NVIDIA_API_KEY="):
                clave = linea.split("=", 1)[1].strip()
    return clave


def _llamar_ollama(perfil, tarea: Tarea, caso: dict) -> dict:
    cuerpo = {
        "model": perfil.modelo, "stream": False, "think": False,
        "messages": [{"role": "system", "content": tarea.sistema}, {"role": "user", "content": tarea.usuario(caso)}],
        "format": tarea.esquema.model_json_schema(), "keep_alive": "30m",
        "options": {"temperature": 0, "num_ctx": perfil.num_ctx, "num_predict": perfil.num_predict,
                    "num_thread": 4, "num_gpu": 0},  # 4 CPU, sin GPU: la consigna de la entrega
    }
    r = httpx.post(f"{OLLAMA_URL}/api/chat", json=cuerpo, timeout=300)
    r.raise_for_status()
    d = r.json()
    return {"contenido": d["message"]["content"], "tin": d.get("prompt_eval_count", 0), "tout": d.get("eval_count", 0),
            "prompt_eval_ms": d.get("prompt_eval_duration", 0) / 1e6, "eval_ms": d.get("eval_duration", 0) / 1e6}


def _llamar_nim(perfil, tarea: Tarea, caso: dict) -> dict:
    from sistema.llm.proveedores import ClienteOpenAI

    cliente = ClienteOpenAI(
        base_url=NIM_URL, modelo=perfil.modelo, api_key=_clave_nim(), donde="nube", timeout_s=90,
        max_tokens=perfil.num_predict, extra={"chat_template_kwargs": {"enable_thinking": False}},
    )
    contenido, tin, tout = cliente.completar(
        [("system", tarea.sistema), ("human", tarea.usuario(caso))], tarea.esquema.model_json_schema(), "matriz")
    return {"contenido": contenido, "tin": tin, "tout": tout, "prompt_eval_ms": 0, "eval_ms": 0}


def _ollama_ps() -> dict[str, float]:
    try:
        d = httpx.get(f"{OLLAMA_URL}/api/ps", timeout=10).json()
        return {m["name"]: m["size"] / 1e9 for m in d.get("models", [])}
    except Exception:  # noqa: BLE001
        return {}


def _parsear(tarea: Tarea, contenido: str) -> BaseModel:
    texto = contenido.strip()
    i, j = texto.find("{"), texto.rfind("}")
    return tarea.esquema.model_validate(json.loads(texto[i : j + 1]))


# ----------------------------------------------------------------------------- medición


def _cargar_casos(tarea: str, maximo: int) -> list[dict]:
    archivo = DATOS / f"{tarea}.jsonl"
    casos = [json.loads(linea) for linea in archivo.read_text(encoding="utf-8").splitlines() if linea.strip()]
    if tarea == "alerta":  # todos los positivos + negativos repartidos
        pos = [c for c in casos if c["esperado"] != "ninguna"]
        neg = [c for c in casos if c["esperado"] == "ninguna"]
        paso = max(1, len(neg) // max(1, maximo - len(pos)))
        return pos + neg[::paso][: max(0, maximo - len(pos))]
    paso = max(1, len(casos) // maximo)
    return casos[::paso][:maximo]


def _archivo(perfil: str, tarea: str) -> Path:
    return CACHE / f"{perfil}__{tarea}.jsonl"


def _leer(perfil: str, tarea: str) -> dict[str, dict]:
    a = _archivo(perfil, tarea)
    if not a.exists():
        return {}
    return {r["caso"]: r for r in (json.loads(x) for x in a.read_text(encoding="utf-8").splitlines() if x.strip())}


def medir(tareas: list[str], modelos: list[str], maximo: int) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    perfiles = _perfiles()
    ctx = Contexto()
    for nombre in tareas:
        tarea = TAREAS[nombre]()
        casos = _cargar_casos(nombre, maximo)
        # Fila sin modelo
        hechos = _leer("reglas", nombre)
        with _archivo("reglas", nombre).open("a", encoding="utf-8") as f:
            for caso in casos:
                if caso["id"] in hechos:
                    continue
                t0 = time.perf_counter()
                try:
                    salida = tarea.reglas(caso, ctx)
                except Exception as e:  # noqa: BLE001
                    salida, error = None, str(e)[:120]
                else:
                    error = None
                ms = (time.perf_counter() - t0) * 1000
                f.write(json.dumps({
                    "caso": caso["id"], "resuelve": salida is not None, "ok": bool(salida is not None and tarea.acierto(salida, caso)),
                    "valido": salida is not None, "ms": ms, "tin": 0, "tout": 0, "error": error,
                }, ensure_ascii=False) + "\n")
        for id_ in modelos:
            perfil = perfiles[id_]
            llamar = _llamar_ollama if perfil.proveedor == "ollama" else _llamar_nim
            hechos = _leer(id_, nombre)
            pendientes = [c for c in casos if c["id"] not in hechos]
            if not pendientes:
                continue
            print(f"[{nombre}] {id_}: {len(pendientes)} casos", flush=True)
            if perfil.proveedor == "ollama":
                try:  # calentar: la primera llamada paga la carga del modelo y no se cuenta
                    llamar(perfil, tarea, pendientes[0])
                except Exception as e:  # noqa: BLE001
                    print(f"  {id_} no disponible: {e}")
                    continue
            with _archivo(id_, nombre).open("a", encoding="utf-8") as f:
                for caso in pendientes:
                    registro = {"caso": caso["id"], "ok": False, "valido": False, "tin": 0, "tout": 0, "ms": 0.0,
                                "eval_ms": 0.0, "prompt_eval_ms": 0.0, "error": None}
                    t0 = time.perf_counter()
                    try:
                        r = llamar(perfil, tarea, caso)
                        registro.update({k: r[k] for k in ("tin", "tout", "eval_ms", "prompt_eval_ms")})
                        salida = _parsear(tarea, r["contenido"])
                        registro["valido"] = tarea.valida(salida, caso)
                        registro["ok"] = tarea.acierto(salida, caso)
                        registro["json_ok"] = True
                        registro["salida"] = r["contenido"][:300]
                    except (ValidationError, json.JSONDecodeError, ValueError) as e:
                        registro.update(json_ok=False, error=f"{type(e).__name__}: {str(e)[:100]}")
                    except Exception as e:  # noqa: BLE001 — red, 429, timeout: queda registrado
                        registro.update(json_ok=False, error=f"{type(e).__name__}: {str(e)[:100]}")
                    registro["ms"] = (time.perf_counter() - t0) * 1000
                    f.write(json.dumps(registro, ensure_ascii=False) + "\n")
                    f.flush()
            if perfil.proveedor == "ollama":
                ps = _ollama_ps()
                memoria = RES / "memoria.json"
                datos = json.loads(memoria.read_text(encoding="utf-8")) if memoria.exists() else {}
                if perfil.modelo in ps:
                    datos[id_] = round(ps[perfil.modelo], 2)
                    memoria.write_text(json.dumps(datos, indent=1), encoding="utf-8")


# ----------------------------------------------------------------------------- informe


def _p(v: list[float], q: float) -> float:
    if not v:
        return 0.0
    o = sorted(v)
    return o[min(len(o) - 1, int(round(q * (len(o) - 1))))]


def _costo(perfil, r: dict) -> float:
    return (r["tin"] * perfil.precio[0] + r["tout"] * perfil.precio[1]) / 1e6


def _resumen(perfil, regs: list[dict], memoria: float | None) -> dict:
    n = len(regs)
    seg = [r["ms"] / 1000 for r in regs]
    gen = [r for r in regs if r.get("eval_ms")]
    tps = sum(r["tout"] for r in gen) / (sum(r["eval_ms"] for r in gen) / 1000) if gen else None
    return {
        "n": n, "acierto": sum(r["ok"] for r in regs) / n, "json": sum(bool(r.get("json_ok", r.get("valido"))) for r in regs) / n,
        "valido": sum(r["valido"] for r in regs) / n, "p50": statistics.median(seg), "p95": _p(seg, 0.95), "tps": tps,
        "tin": statistics.mean(r["tin"] for r in regs), "tout": statistics.mean(r["tout"] for r in regs),
        "usd_1000": 1000 * statistics.mean(_costo(perfil, r) for r in regs), "memoria": memoria,
    }


def informe() -> str:
    perfiles = _perfiles()
    memoria = json.loads((RES / "memoria.json").read_text(encoding="utf-8")) if (RES / "memoria.json").exists() else {}
    filas, csv = [], ["tarea,modelo,donde,n,acierto,json_ok,valida,p50_s,p95_s,tok_s,tok_in,tok_out,usd_ref_1000,ram_gb,entra_4cpu_8gb"]
    lineas = ["# Matriz de capacidades — medida", "",
              "Datasets: verdad de campo de las corridas del corrector (`evaluacion/datasets/`). Locales en CPU "
              "(4 hilos, sin GPU). Precios de lista de referencia por millón de tokens (cátedra); costo real USD 0.", ""]
    decision: list[str] = []
    for nombre in TAREAS:
        tarea = TAREAS[nombre]()
        lineas += [f"## {nombre}", "", "| Modelo | Dónde | N | Acierto | JSON ok | Válida | p50 s | p95 s | tok/s | tok in/out | USD ref/1.000 | RAM GB | Entra en 4 CPU/8 GB |",
                   "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        reglas = list(_leer("reglas", nombre).values())
        if reglas:
            res = sum(r["resuelve"] for r in reglas)
            ok = sum(r["ok"] for r in reglas)
            lineas.append(
                f"| **reglas (sin modelo)** | código | {len(reglas)} | {100*ok/len(reglas):.0f} % "
                f"({res}/{len(reglas)} resueltos; {100*ok/max(1,res):.0f} % de los resueltos) | — | — | "
                f"{statistics.median(r['ms'] for r in reglas)/1000:.3f} | {_p([r['ms'] for r in reglas],.95)/1000:.3f} | — | 0 | 0 | ~0 | sí |")
        candidatos = []
        for id_, perfil in perfiles.items():
            regs = list(_leer(id_, nombre).values())
            if not regs:
                continue
            ram = memoria.get(id_)
            s = _resumen(perfil, regs, ram)
            entra = "sí (nube)" if perfil.donde == "nube" else ("sí" if ram is not None and ram + 0.4 <= RAM_OLLAMA_GB else ("no" if ram else "?"))
            lineas.append(
                f"| {id_} | {perfil.donde} | {s['n']} | {100*s['acierto']:.0f} % | {100*s['json']:.0f} % | {100*s['valido']:.0f} % | "
                f"{s['p50']:.1f} | {s['p95']:.1f} | {('%.1f' % s['tps']) if s['tps'] else '—'} | {s['tin']:.0f}/{s['tout']:.0f} | "
                f"{s['usd_1000']:.3f} | {ram if ram is not None else '—'} | {entra} |")
            csv.append(",".join(map(str, [nombre, id_, perfil.donde, s["n"], round(s["acierto"], 3), round(s["json"], 3),
                                           round(s["valido"], 3), round(s["p50"], 2), round(s["p95"], 2), round(s["tps"] or 0, 1),
                                           round(s["tin"]), round(s["tout"]), round(s["usd_1000"], 4), ram or "", entra])))
            candidatos.append((id_, perfil, s, entra))
        # Descarte: requisitos duros -> umbral de calidad -> latencia -> costo
        lineas += ["", f"Descarte de `{nombre}` (requisitos duros → acierto ≥ {100*tarea.umbral:.0f} % → p95 ≤ {tarea.latencia_max_s:.0f} s → el más barato):", ""]
        vivos = []
        for id_, perfil, s, entra in candidatos:
            if s["json"] < 0.95 or entra == "no":
                lineas.append(f"- ✗ {id_}: requisito duro ({'JSON ok ' + format(100*s['json'], '.0f') + ' %' if s['json'] < 0.95 else 'no entra en RAM'})")
            elif s["acierto"] < tarea.umbral:
                lineas.append(f"- ✗ {id_}: acierto {100*s['acierto']:.0f} % < {100*tarea.umbral:.0f} %")
            elif s["p95"] > tarea.latencia_max_s:
                lineas.append(f"- ✗ {id_}: p95 {s['p95']:.1f} s > {tarea.latencia_max_s:.0f} s")
            else:
                vivos.append((id_, perfil, s))
                lineas.append(f"- ✓ {id_}: pasa (acierto {100*s['acierto']:.0f} %, p95 {s['p95']:.1f} s, USD {s['usd_1000']:.3f}/1.000)")
        if vivos:
            ganador = min(vivos, key=lambda v: (v[1].donde == "nube", v[2]["usd_1000"], v[2]["p95"]))
            decision.append(f"- `{nombre}`: **{ganador[0]}** ({ganador[1].donde})")
        else:
            decision.append(f"- `{nombre}`: ningún modelo medido pasa el umbral → reglas (si resuelven) o el mejor con revisión humana")
        lineas.append("")
        filas.append(nombre)
    from evaluacion.matriz_transcripcion import seccion as seccion_transcripcion
    from evaluacion.matriz_vision import seccion as seccion_vision

    lineas += seccion_transcripcion()
    lineas += seccion_vision()
    lineas += ["## Elección por tarea (la más barata que resuelve)", "", *decision, ""]
    lineas += _estrategias(perfiles)
    (RES / "matriz.csv").write_text("\n".join(csv) + "\n", encoding="utf-8")
    texto = "\n".join(lineas)
    (RES / "matriz.md").write_text(texto, encoding="utf-8")
    return texto


def _estrategias(perfiles: dict) -> list[str]:
    """Cinco estrategias de router sobre lo medido, en `extraccion` y `cierre` (las tareas donde las
    reglas no resuelven todo): chico local siempre, grande de nube siempre, solo reglas, cascada, reglas + cascada."""
    from sistema.llm.router import rutas

    chico_id, grande_id = rutas()["extraccion"]["local"], "nemotron-lightning-30b"
    lineas = ["## Cinco estrategias de router (sobre los mismos casos)", "",
              f"Chico = `{chico_id}` (local), grande = `{grande_id}` (nube). Costo por resolución = (gasto en modelos + no resueltas × "
              f"USD {COSTO_DERIVAR_USD} de derivar a una persona) ÷ resueltas. La cascada escala al grande solo si el validador en código "
              "rechaza la salida del chico.", ""]
    for nombre in ("extraccion", "cierre"):
        chico, grande = _leer(chico_id, nombre), _leer(grande_id, nombre)
        reglas = _leer("reglas", nombre)
        comunes = [c for c in chico if c in grande and c in reglas]
        if not comunes:
            continue
        pc, pg = perfiles[chico_id], perfiles[grande_id]

        def evaluar(decidir) -> tuple[int, int, float]:
            resueltas = escal = 0
            gasto = 0.0
            for c in comunes:
                ok, esc, g = decidir(c)
                resueltas += ok
                escal += esc
                gasto += g
            return resueltas, escal, gasto

        estrategias = {
            "siempre chico (local)": lambda c: (chico[c]["ok"], 0, _costo(pc, chico[c])),
            "siempre grande (nube)": lambda c: (grande[c]["ok"], 0, _costo(pg, grande[c])),
            "solo reglas": lambda c: (reglas[c]["ok"], 0, 0.0),
            "cascada chico → grande": lambda c: (
                (chico[c]["ok"], 0, _costo(pc, chico[c])) if chico[c]["valido"]
                else (grande[c]["ok"], 1, _costo(pc, chico[c]) + _costo(pg, grande[c]))),
            "reglas + cascada": lambda c: (
                (reglas[c]["ok"], 0, 0.0) if reglas[c]["resuelve"] and reglas[c]["ok"]
                else ((chico[c]["ok"], 0, _costo(pc, chico[c])) if chico[c]["valido"]
                      else (grande[c]["ok"], 1, _costo(pc, chico[c]) + _costo(pg, grande[c])))),
        }
        lineas += [f"### {nombre} ({len(comunes)} casos)", "", "| Estrategia | Resueltas | Escalamientos | Gasto ref. (USD) | Costo por resolución (USD) |", "|---|---|---|---|---|"]
        for etiqueta, f in estrategias.items():
            r, e, g = evaluar(f)
            no = len(comunes) - r
            lineas.append(f"| {etiqueta} | {r}/{len(comunes)} | {e} | {g:.5f} | {(g + no * COSTO_DERIVAR_USD) / max(1, r):.5f} |")
        lineas.append("")
    return lineas


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("medir")
    m.add_argument("--tareas", nargs="*", default=list(TAREAS))
    m.add_argument("--modelos", nargs="*", default=[])
    m.add_argument("--max", type=int, default=25)
    sub.add_parser("informe")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from sistema.persistencia import traza as _traza

    _traza.escritor.registrar = lambda paso: None  # la matriz mide fuera del agente: sin Postgres
    if a.cmd == "medir":
        medir(a.tareas, a.modelos, a.max)
    else:
        print(informe())


if __name__ == "__main__":
    main()
