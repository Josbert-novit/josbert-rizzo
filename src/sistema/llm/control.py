"""Presupuesto de pasos y tokens por nota (4.1).

Cada nota (incluidas sus correcciones durante el diálogo de confirmación, 1.7) puede disparar
varias llamadas al LLM de extracción. Sin un tope, una nota mal interpretada que el operador
nunca termina de confirmar podría generar un ida-y-vuelta indefinido. `ConsumoTokens` cuenta
pasos y tokens reales (de `generation_info` de Ollama, vía callback de LangChain — no una
estimación) por nota; `verificar_presupuesto` corta el ciclo y escala a revisión humana en vez de
seguir preguntando.

El consumo también sirve para el INFORME.md (Fase 6.2): como el modelo es local, no hay costo en
USD, pero sí tiene sentido reportar cuántos tokens/pasos insume interpretar una nota típica.
"""

import threading
import time
from dataclasses import dataclass

from langchain_core.callbacks import BaseCallbackHandler

MAX_PASOS_LLM_POR_NOTA = 6  # 1 extracción inicial + hasta 5 correcciones del operador

# (Lote 6, D3: se borró `ceder_turno_si_hay_orden_en_curso`, la cesión de turno de las notas al
# análisis de órdenes del bug #27, revertida en la Fase 15 (H8) y sin uso desde entonces. La
# prioridad ahora es al revés: una nota corta la sugerencia del LLM, ver `llm/ollama.py`.)


class TrabajoUrgente:
    """Cuenta los trabajos con apuro en curso (nota, respuesta del operador, análisis de orden,
    cierre) — Entrega 2, hallazgo H1 de la Fase 15. Mientras haya al menos uno, la indexación de
    embeddings en segundo plano (`rag/indexar.py`) no manda su próximo lote a Ollama.

    Contador y no un `Event`: notas y órdenes corren en pools distintos y pueden solaparse; con un
    `Event`, el primero que termina lo apagaría aunque el otro siga corriendo. Antes la indexación
    solo se pausaba durante un análisis de orden, y en el corrector real (corrida v6) 28 de 45
    notas se cortaron a los 90 s: competían por el Ollama de CPU contra 701 embeddings."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._en_curso = 0
        self._libre_desde = time.monotonic()

    def __enter__(self) -> "TrabajoUrgente":
        with self._lock:
            self._en_curso += 1
        return self

    def __exit__(self, *_exc) -> None:
        with self._lock:
            self._en_curso -= 1
            if self._en_curso == 0:
                self._libre_desde = time.monotonic()

    def activo(self) -> bool:
        with self._lock:
            return self._en_curso > 0

    def quieto_hace(self) -> float:
        """Segundos desde que terminó el último trabajo urgente (0 si hay uno en curso)."""
        with self._lock:
            if self._en_curso > 0:
                return 0.0
            return time.monotonic() - self._libre_desde


trabajo_urgente = TrabajoUrgente()


class PresupuestoAgotado(Exception):
    """Se superó el presupuesto de pasos de LLM para esta nota."""


@dataclass
class ConsumoTokens:
    pasos: int = 0
    tokens_prompt: int = 0
    tokens_respuesta: int = 0

    def registrar(self, prompt: int, respuesta: int) -> None:
        self.pasos += 1
        self.tokens_prompt += prompt
        self.tokens_respuesta += respuesta

    @property
    def tokens_totales(self) -> int:
        return self.tokens_prompt + self.tokens_respuesta


class _CallbackConsumo(BaseCallbackHandler):
    """Cuenta tokens en `ConsumoTokens` y, si se le dice la tarea, deja un paso en la traza
    (Entrega 3, Fase 16): modelo, tokens reales de Ollama, ms y error si lo hubo."""

    def __init__(self, consumo: ConsumoTokens, tarea: str | None = None, modelo: str | None = None,
                 donde: str = "local") -> None:
        self._consumo = consumo
        self._tarea, self._modelo, self._donde = tarea, modelo, donde
        self._inicio: float | None = None

    def on_llm_start(self, *args, **kwargs) -> None:
        self._inicio = time.perf_counter()

    on_chat_model_start = on_llm_start

    def _emitir(self, prompt: int, respuesta: int, error: str | None, tiempos: dict | None = None) -> None:
        if not self._tarea:
            return
        from sistema.llm import traza

        p = traza.Paso(tarea=self._tarea, paso="llm", modelo=self._modelo, donde=self._donde)
        ctx = traza._contexto.get()
        p.nota_id, p.orden_id, p.evento_id = ctx.get("nota_id"), ctx.get("orden_id"), ctx.get("evento_id")
        p.tokens(prompt, respuesta)
        p.error = error
        p.args = tiempos or None  # prompt_eval_ms / eval_ms de Ollama: salen los tokens/s de lectura y generación
        p.resultado = "error" if error else "ok"
        p.ms = (time.perf_counter() - self._inicio) * 1000 if self._inicio else 0.0
        traza.registrar(p)

    def on_llm_end(self, response, **kwargs) -> None:
        prompt_total = resp_total = 0
        tiempos: dict = {}
        for generations in response.generations:
            for g in generations:
                info = getattr(g, "generation_info", None) or {}
                pe, ev = info.get("prompt_eval_count", 0) or 0, info.get("eval_count", 0) or 0
                for clave, destino in (("prompt_eval_duration", "prompt_eval_ms"), ("eval_duration", "eval_ms"),
                                       ("load_duration", "carga_ms")):
                    if info.get(clave):  # Ollama informa nanosegundos
                        tiempos[destino] = tiempos.get(destino, 0.0) + info[clave] / 1e6
                self._consumo.registrar(pe, ev)
                prompt_total += pe
                resp_total += ev
        self._emitir(prompt_total, resp_total, None, tiempos)

    def on_llm_error(self, error, **kwargs) -> None:
        self._emitir(0, 0, f"{type(error).__name__}: {error}"[:500])


def config_de_callback(consumo: ConsumoTokens, tarea: str | None = None, modelo: str | None = None,
                       donde: str = "local") -> dict:
    """`config=` para pasarle a `Runnable.invoke(...)` y que registre el consumo de esta llamada.
    Con `tarea`/`modelo` además deja el paso en la traza persistida."""
    return {"callbacks": [_CallbackConsumo(consumo, tarea, modelo, donde)]}


def verificar_presupuesto(consumo: ConsumoTokens) -> None:
    if consumo.pasos >= MAX_PASOS_LLM_POR_NOTA:
        raise PresupuestoAgotado(
            f"se alcanzaron las {consumo.pasos} llamadas al LLM (máximo {MAX_PASOS_LLM_POR_NOTA}) para esta nota"
        )
