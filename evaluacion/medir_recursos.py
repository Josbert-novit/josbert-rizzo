"""Mediciones de ejecución local dentro de 4 CPU / 8 GB, sin GPU (Entrega 3, 4.3 — Fase 20.4).

Entrega, para la tabla de mediciones del README:

- **RAM y CPU** de cada contenedor (`docker stats`) durante una corrida: promedio y pico, contra el
  límite del `docker-compose.yml` (agente 2.5 CPU / 2 GB, ollama 1.5 CPU / 6 GB = 4 CPU / 8 GB).
- **Modelos cargados** (`ollama ps`): tamaño en memoria y % en CPU/GPU de cada uno.
- **Tokens/s** de lectura del prompt y de generación por modelo local (de la traza: Ollama informa
  `prompt_eval_duration` y `eval_duration`; es lo mismo que muestra `ollama run --verbose`).
- **Latencia por nota** (p50/p95) y de cada paso, de la traza.
- **Arranque tras un corte de luz**: segundos hasta "arranque completo" en el log del agente.

    # en una terminal: la corrida (corregir.py ... o a mano); en otra:
    python -m evaluacion.medir_recursos muestrear --duracion 600 --salida evaluacion/resultados/recursos.json
    python -m evaluacion.medir_recursos informe --recursos evaluacion/resultados/recursos.json
    python -m evaluacion.medir_recursos arranque              # lee el log del agente
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

LIMITES = {"agente": ("2.5 CPU", "2 GiB"), "ollama": ("1.5 CPU", "6 GiB")}  # docker-compose.yml


def _p(v: list[float], q: float) -> float:
    if not v:
        return 0.0
    o = sorted(v)
    return o[min(len(o) - 1, int(round(q * (len(o) - 1))))]


def _mib(texto: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMG]i?B)", texto.strip())
    if not m:
        return 0.0
    valor, unidad = float(m[1]), m[2][0]
    return valor * {"K": 1 / 1024, "M": 1.0, "G": 1024.0}[unidad]


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60, check=False).stdout


def muestra_docker() -> list[dict]:
    salida = _docker("stats", "--no-stream", "--format", "{{json .}}")
    filas = []
    for linea in salida.splitlines():
        try:
            d = json.loads(linea)
        except json.JSONDecodeError:
            continue
        servicio = next((s for s in ("agente", "ollama", "central", "postgres") if s in d["Name"]), d["Name"])
        usada = d["MemUsage"].split("/")[0]
        filas.append({"servicio": servicio, "cpu_pct": float(d["CPUPerc"].rstrip("%") or 0), "ram_mib": _mib(usada)})
    return filas


def muestra_ollama_ps() -> list[dict]:
    contenedor = next((n for n in _docker("ps", "--format", "{{.Names}}").split() if "ollama" in n), None)
    if not contenedor:
        return []
    filas = []
    for linea in _docker("exec", contenedor, "ollama", "ps").splitlines()[1:]:
        cols = re.split(r"\s{2,}", linea.strip())
        if len(cols) >= 4:
            filas.append({"modelo": cols[0], "tamano": cols[2], "procesador": cols[3]})
    return filas


def muestrear(duracion: float, intervalo: float, salida: Path) -> None:
    muestras, ps, fin = [], {}, time.monotonic() + duracion
    while time.monotonic() < fin:
        for fila in muestra_docker():
            muestras.append({"t": time.time(), **fila})
        for m in muestra_ollama_ps():
            ps[m["modelo"]] = m
        salida.parent.mkdir(parents=True, exist_ok=True)
        salida.write_text(json.dumps({"muestras": muestras, "ollama_ps": list(ps.values())}), encoding="utf-8")
        time.sleep(intervalo)


def resumen_recursos(datos: dict) -> list[str]:
    por_servicio: dict[str, list[dict]] = defaultdict(list)
    for m in datos["muestras"]:
        por_servicio[m["servicio"]].append(m)
    lineas = ["| Servicio | Límite | CPU % prom / pico | RAM MiB prom / pico |", "|---|---|---|---|"]
    for servicio, ms in sorted(por_servicio.items()):
        cpu, ram = [m["cpu_pct"] for m in ms], [m["ram_mib"] for m in ms]
        lim = " / ".join(LIMITES.get(servicio, ("-", "-")))
        lineas.append(f"| {servicio} | {lim} | {statistics.mean(cpu):.0f} / {max(cpu):.0f} | {statistics.mean(ram):.0f} / {max(ram):.0f} |")
    pico_total = sum(max(m["ram_mib"] for m in ms) for ms in por_servicio.values())
    lineas.append(f"\nSuma de picos de RAM: **{pico_total / 1024:.2f} GiB** (límite de la consigna: 8 GB).")
    if datos.get("ollama_ps"):
        lineas += ["", "`ollama ps` (modelos cargados):", "", "| Modelo | Tamaño en memoria | Procesador |", "|---|---|---|"]
        lineas += [f"| {m['modelo']} | {m['tamano']} | {m['procesador']} |" for m in datos["ollama_ps"]]
    return lineas


def tokens_por_segundo(pasos: list[dict]) -> list[str]:
    """Lectura y generación por modelo local, de los tiempos que informa Ollama en la traza."""
    acum: dict[str, dict] = defaultdict(lambda: {"pe": 0, "pe_ms": 0.0, "ev": 0, "ev_ms": 0.0, "n": 0})
    for p in pasos:
        t = p.get("args") or {}
        if p.get("donde") != "local" or not p.get("modelo") or "eval_ms" not in t:
            continue
        a = acum[p["modelo"]]
        a["pe"] += p["tokens_entrada"]
        a["pe_ms"] += t.get("prompt_eval_ms", 0.0)
        a["ev"] += p["tokens_salida"]
        a["ev_ms"] += t["eval_ms"]
        a["n"] += 1
    lineas = ["| Modelo | Llamadas | Lectura (tok/s) | Generación (tok/s) |", "|---|---|---|---|"]
    for modelo, a in sorted(acum.items()):
        lectura = a["pe"] / (a["pe_ms"] / 1000) if a["pe_ms"] else 0
        generacion = a["ev"] / (a["ev_ms"] / 1000) if a["ev_ms"] else 0
        lineas.append(f"| {modelo} | {a['n']} | {lectura:.1f} | {generacion:.1f} |")
    return lineas


def latencia_por_nota(pasos: list[dict]) -> list[str]:
    por_nota: dict[str, float] = defaultdict(float)
    for p in pasos:
        if p.get("nota_id"):
            por_nota[p["nota_id"]] += p.get("ms") or 0.0
    v = [x / 1000 for x in por_nota.values()]
    if not v:
        return ["(sin notas en la traza)"]
    return [
        "| Notas | p50 (s) | p95 (s) | máx (s) |", "|---|---|---|---|",
        f"| {len(v)} | {_p(v, .5):.1f} | {_p(v, .95):.1f} | {max(v):.1f} |",
        "", "(suma de los pasos medidos de cada nota: Whisper, parser, LLM; no incluye la espera en cola — para eso `evaluacion/latencias.py`).",
    ]


def arranque_desde_log(texto: str) -> list[float]:
    return [float(m[1]) for m in re.finditer(r"arranque completo \(.*?\) en ([\d.]+) s", texto)]


_LINEA_TS = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")


def arranques_etiquetados(texto: str) -> list[dict]:
    """Cada arranque del agente con su tipo: el primero es en frío; los siguientes, reinicios (en
    `sin-luz`, el reinicio tras el corte). Da el tiempo interno (`arranque completo ... en X s`) y el de
    reloj desde que el agente se conecta al broker hasta que termina de prepararse."""
    from datetime import datetime

    def ts(linea: str):
        m = _LINEA_TS.search(linea)
        return datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S") if m else None

    salida, conexion = [], None
    for linea in texto.splitlines():
        if "conectado al broker" in linea:
            conexion = ts(linea)
        m = re.search(r"arranque completo \(.*?\) en ([\d.]+) s", linea)
        if m:
            fin = ts(linea)
            reloj = (fin - conexion).total_seconds() if fin and conexion else None
            salida.append({"tipo": "frío" if not salida else "tras reinicio/corte", "interno_s": float(m[1]), "reloj_s": reloj})
            conexion = None
    return salida


def _traza(url: str) -> list[dict]:
    with urllib.request.urlopen(f"{url.rstrip('/')}/api/traza?limite=5000", timeout=30) as r:  # noqa: S310
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("muestrear")
    m.add_argument("--duracion", type=float, default=300)
    m.add_argument("--intervalo", type=float, default=5)
    m.add_argument("--salida", type=Path, default=Path("evaluacion/resultados/recursos.json"))
    i = sub.add_parser("informe")
    i.add_argument("--recursos", type=Path, default=Path("evaluacion/resultados/recursos.json"))
    i.add_argument("--url", default="http://localhost:8200")
    a = sub.add_parser("arranque")
    a.add_argument("--servicio", default="agente")
    a.add_argument("--archivo", type=Path, help="leer un log ya guardado (p. ej. corridas/<x>/sin-luz.log) en vez de docker compose logs")
    args = ap.parse_args()
    if args.cmd == "muestrear":
        muestrear(args.duracion, args.intervalo, args.salida)
    elif args.cmd == "informe":
        print("\n".join(resumen_recursos(json.loads(args.recursos.read_text(encoding="utf-8")))))
        pasos = _traza(args.url)
        print("\nTokens/s:\n\n" + "\n".join(tokens_por_segundo(pasos)))
        print("\nLatencia por nota:\n\n" + "\n".join(latencia_por_nota(pasos)))
    else:
        if args.archivo:
            log = args.archivo.read_text(encoding="utf-8", errors="replace")
        else:
            log = subprocess.run(["docker", "compose", "logs", args.servicio], capture_output=True, text=True, check=False).stdout
        arranques = arranques_etiquetados(log)
        if not arranques:
            print("arranque completo: no se encontró en el log")
        for a_ in arranques:
            reloj = f"{a_['reloj_s']:.0f} s" if a_["reloj_s"] is not None else "—"
            print(f"arranque {a_['tipo']}: interno {a_['interno_s']:.1f} s · de reloj desde el broker {reloj}")


if __name__ == "__main__":
    main()
