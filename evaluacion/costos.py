"""Costos desde la traza persistida (Entrega 3, 4.3 — Fase 20.2).

Lee `GET /api/traza` de la central (o un JSON ya exportado) y calcula, con los precios de lista de
referencia de la cátedra (`src/sistema/datos/modelos.yaml`) y también el costo real (USD 0: modelos
locales en Ollama y NVIDIA NIM free tier):

- costo por nota y por orden (promedio, mediana y p95);
- presupuesto para 1.000 notas, con la mezcla real observada (notas que van al LLM de respaldo,
  órdenes que van a análisis, cuántas escalan a la nube);
- comparación contra mandar TODO a la nube con un perfil generalista y contra el mix actual.

    python -m evaluacion.costos                       # contra http://localhost:8200
    python -m evaluacion.costos --url http://host:8200 --notas 1000
    python -m evaluacion.costos --archivo traza.json  # offline
"""

from __future__ import annotations

import argparse
import json
import statistics
import urllib.request
from collections import defaultdict

PRECIO_GENERALISTA_NUBE = (1.0, 4.0)  # USD por millón de tokens (entrada, salida), Clase 7 de la cátedra


def _p(valores: list[float], q: float) -> float:
    if not valores:
        return 0.0
    o = sorted(valores)
    return o[min(len(o) - 1, int(round(q * (len(o) - 1))))]


def _estadisticas(por_clave: dict[str, float]) -> dict:
    v = list(por_clave.values())
    return {
        "n": len(v), "total": sum(v), "promedio": (sum(v) / len(v)) if v else 0.0,
        "mediana": statistics.median(v) if v else 0.0, "p95": _p(v, 0.95), "max": max(v, default=0.0),
    }


def calcular(pasos: list[dict]) -> dict:
    por_nota: dict[str, float] = defaultdict(float)
    por_orden: dict[str, float] = defaultdict(float)
    tokens_nota: dict[str, int] = defaultdict(int)
    tokens_orden: dict[str, int] = defaultdict(int)
    nota_con_llm: set[str] = set()
    notas: set[str] = set()
    ordenes_con_nube: set[str] = set()
    ordenes: set[str] = set()
    real = 0.0
    nube_tokens = [0, 0]
    todo_nube = 0.0
    for p in pasos:
        costo = float(p.get("costo_ref_usd") or 0)
        real += float(p.get("costo_usd") or 0)
        tin, tout = int(p.get("tokens_entrada") or 0), int(p.get("tokens_salida") or 0)
        if p.get("nota_id"):
            notas.add(p["nota_id"])
            por_nota[p["nota_id"]] += costo
            tokens_nota[p["nota_id"]] += tin + tout
            if p.get("modelo") and tin + tout > 0:
                nota_con_llm.add(p["nota_id"])
        if p.get("orden_id"):
            ordenes.add(p["orden_id"])
            por_orden[p["orden_id"]] += costo
            tokens_orden[p["orden_id"]] += tin + tout
            if p.get("donde") == "nube" and tin + tout > 0:
                ordenes_con_nube.add(p["orden_id"])
        if p.get("donde") == "nube":
            nube_tokens[0] += tin
            nube_tokens[1] += tout
        todo_nube += (tin * PRECIO_GENERALISTA_NUBE[0] + tout * PRECIO_GENERALISTA_NUBE[1]) / 1e6
    return {
        "pasos": len(pasos),
        "nota": _estadisticas(por_nota),
        "orden": _estadisticas(por_orden),
        "notas_total": len(notas), "notas_con_llm": len(nota_con_llm),
        "ordenes_total": len(ordenes), "ordenes_con_nube": len(ordenes_con_nube),
        "tokens_por_nota_prom": (sum(tokens_nota.values()) / len(tokens_nota)) if tokens_nota else 0.0,
        "tokens_por_orden_prom": (sum(tokens_orden.values()) / len(tokens_orden)) if tokens_orden else 0.0,
        "costo_real_usd": real,
        "costo_ref_total_usd": sum(por_nota.values()) + sum(por_orden.values()),
        "costo_ref_todo_nube_usd": todo_nube,
        "tokens_nube": {"entrada": nube_tokens[0], "salida": nube_tokens[1]},
    }


def proyeccion(resumen: dict, notas: int = 1000) -> dict:
    """Presupuesto para `notas` notas con la mezcla observada. Las órdenes se escalan por la
    relación órdenes/notas medida; el costo por nota ya incluye solo lo de la nota."""
    n = max(1, resumen["notas_total"])
    ordenes_por_nota = resumen["ordenes_total"] / n
    por_nota = resumen["nota"]["promedio"] * notas
    por_orden = resumen["orden"]["promedio"] * ordenes_por_nota * notas
    todo_nube = (resumen["costo_ref_todo_nube_usd"] / n) * notas
    return {
        "notas": notas, "ordenes_estimadas": round(ordenes_por_nota * notas),
        "ref_notas_usd": por_nota, "ref_ordenes_usd": por_orden, "ref_total_usd": por_nota + por_orden,
        "real_usd": 0.0 if resumen["costo_real_usd"] == 0 else (resumen["costo_real_usd"] / n) * notas,
        "ref_si_todo_a_la_nube_usd": todo_nube,
        "pct_notas_al_llm": 100 * resumen["notas_con_llm"] / n,
        "pct_ordenes_a_la_nube": 100 * resumen["ordenes_con_nube"] / max(1, resumen["ordenes_total"]),
    }


def tabla_markdown(resumen: dict, proy: dict) -> str:
    n, o = resumen["nota"], resumen["orden"]
    f = lambda x: f"{x:.6f}"  # noqa: E731
    return "\n".join([
        "| Métrica | Valor |", "|---|---|",
        f"| Notas / órdenes en la traza | {resumen['notas_total']} / {resumen['ordenes_total']} |",
        f"| Costo por nota (ref., USD) prom / p95 | {f(n['promedio'])} / {f(n['p95'])} |",
        f"| Costo por orden (ref., USD) prom / p95 | {f(o['promedio'])} / {f(o['p95'])} |",
        f"| Tokens por nota / por orden (prom.) | {resumen['tokens_por_nota_prom']:.0f} / {resumen['tokens_por_orden_prom']:.0f} |",
        f"| Notas que llegan al LLM de respaldo | {proy['pct_notas_al_llm']:.1f} % |",
        f"| Órdenes con análisis en la nube | {proy['pct_ordenes_a_la_nube']:.1f} % |",
        f"| **Presupuesto 1.000 notas (ref.)** | **USD {proy['ref_total_usd']:.4f}** (notas {proy['ref_notas_usd']:.4f} + órdenes {proy['ref_ordenes_usd']:.4f}) |",
        f"| Mismos tokens, todo a un modelo generalista de nube (ref.) | USD {proy['ref_si_todo_a_la_nube_usd']:.4f} |",
        f"| **Costo real (USD)** | **{proy['real_usd']:.2f}** (Ollama local + NVIDIA NIM free tier) |",
    ])


def _cargar(url: str | None, archivo: str | None) -> list[dict]:
    if archivo:
        with open(archivo, encoding="utf-8") as f:
            return json.load(f)
    with urllib.request.urlopen(f"{url.rstrip('/')}/api/traza?limite=5000", timeout=30) as r:  # noqa: S310
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8200")
    ap.add_argument("--archivo")
    ap.add_argument("--notas", type=int, default=1000)
    args = ap.parse_args()
    resumen = calcular(_cargar(args.url, args.archivo))
    print(tabla_markdown(resumen, proyeccion(resumen, args.notas)))


if __name__ == "__main__":
    main()
