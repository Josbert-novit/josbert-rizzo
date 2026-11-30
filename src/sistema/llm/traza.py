"""Context manager `paso(...)` para registrar cada decisión del agente (Fase 16.2).

    with paso("analisis", "analizar", modelo="qwen3.5:4b", nota_id=...) as p:
        resultado = chat.invoke(...)
        p.tokens(prompt, respuesta)
        p.resultado = "ok"

Mide los ms, toma tokens/costo y encola el registro (`persistencia/traza.py`) sin bloquear. Si el
bloque falla, el error queda anotado y la excepción sigue su camino. Mismo patrón que
`planta_kit/presupuesto.py` (traza por paso), adaptado al agente.

Costos: `costo_ref_usd` = precio de lista de referencia de la cátedra (Clase 7/8) por millón de
tokens; `costo_usd` = lo que realmente se pagó (0: Ollama local + NVIDIA NIM free tier).
"""

import contextvars
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

from sistema.persistencia import traza as persistencia

# modelo -> (USD por millón de tokens de entrada, de salida). Lo completa `llm/router.py` al cargar
# `datos/modelos.yaml`; lo que no esté se valúa como local amortizado (Clase 8: USD 1.5/M).
PRECIOS_REF: dict[str, tuple[float, float]] = {}
PRECIO_LOCAL_REF = 1.5
PREFIJO_CACHE_FACTOR = 0.10  # prefijo en caché al 10 % (Clase 8)

# Contexto de la nota/orden/evento en curso: así no hay que pasar ids por cada capa.
_contexto: contextvars.ContextVar[dict] = contextvars.ContextVar("traza_contexto", default={})


@contextmanager
def contexto(**ids: str | None) -> Iterator[None]:
    """`with contexto(nota_id=..., orden_id=...)`: los pasos de adentro heredan esos ids."""
    token = _contexto.set({**_contexto.get(), **{k: v for k, v in ids.items() if v}})
    try:
        yield
    finally:
        _contexto.reset(token)


def costo_referencia(modelo: str | None, tokens_entrada: int, tokens_salida: int, tokens_cacheados: int = 0) -> float:
    pin, pout = PRECIOS_REF.get(modelo or "", (PRECIO_LOCAL_REF, PRECIO_LOCAL_REF))
    nuevos = max(0, tokens_entrada - tokens_cacheados)
    return (nuevos * pin + tokens_cacheados * pin * PREFIJO_CACHE_FACTOR + tokens_salida * pout) / 1_000_000


@dataclass
class Paso:
    tarea: str
    paso: str
    modelo: str | None = None
    donde: str = "local"
    tool: str | None = None
    args: Any = None
    resultado: str | None = None
    error: str | None = None
    nota_id: str | None = None
    orden_id: str | None = None
    evento_id: str | None = None
    tokens_entrada: int = 0
    tokens_salida: int = 0
    tokens_cacheados: int = 0
    costo_usd: float = 0.0
    ms: float = 0.0
    extra: dict = field(default_factory=dict)

    def tokens(self, entrada: int, salida: int, cacheados: int = 0) -> None:
        self.tokens_entrada += entrada or 0
        self.tokens_salida += salida or 0
        self.tokens_cacheados += cacheados or 0

    def como_dict(self) -> dict:
        usa_modelo = bool(self.modelo)
        return {
            "ts": datetime.now(timezone.utc), "nota_id": self.nota_id, "orden_id": self.orden_id,
            "evento_id": self.evento_id, "tarea": self.tarea, "paso": self.paso, "modelo": self.modelo,
            "donde": self.donde, "tool": self.tool, "args": self.args,
            "tokens_entrada": self.tokens_entrada, "tokens_salida": self.tokens_salida,
            "costo_usd": self.costo_usd,
            "costo_ref_usd": costo_referencia(
                self.modelo, self.tokens_entrada, self.tokens_salida, self.tokens_cacheados
            ) if usa_modelo else 0.0,
            "ms": self.ms, "resultado": self.resultado, "error": self.error,
        }


def registrar(p: Paso) -> None:
    persistencia.escritor.registrar(p.como_dict())


@contextmanager
def paso(tarea: str, nombre: str, *, modelo: str | None = None, donde: str = "local", tool: str | None = None,
         args: Any = None, **ids: str | None) -> Iterator[Paso]:
    ctx = {**_contexto.get(), **{k: v for k, v in ids.items() if v}}
    p = Paso(tarea=tarea, paso=nombre, modelo=modelo, donde=donde, tool=tool, args=args,
             nota_id=ctx.get("nota_id"), orden_id=ctx.get("orden_id"), evento_id=ctx.get("evento_id"))
    inicio = time.perf_counter()
    try:
        yield p
    except BaseException as exc:
        p.error = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        p.ms = (time.perf_counter() - inicio) * 1000
        try:
            registrar(p)
        except Exception:
            pass
