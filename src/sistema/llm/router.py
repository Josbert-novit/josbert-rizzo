"""Router de modelos con escalamiento (Entrega 3, 4.1/4.2 — Fase 17).

"El modelo correcto es el más barato que resuelve la tarea." Estrategia **reglas + cascada**:

1. **Reglas primero**: lo que ya resuelve código sin modelo (alerta de seguridad, parser del parte,
   parser de respuestas y de cierre, reglas de aprobación) no pasa por el router.
2. **Local chico para lo frecuente**: extracción de respaldo y cierre de respaldo, siempre local.
3. **Cascada para el análisis de orden**: el modelo local propone; un **validador en código que no
   conoce la respuesta correcta** (`procesamiento/revisor.py`: citas vigentes, repuestos del
   catálogo, respaldo en la evidencia) lo acepta o lo rechaza. Solo si lo rechaza se escala UNA vez
   a la nube — y solo si hay enlace y clave. Sin enlace el fallback es el modelo local (si tampoco
   pasa el validador queda la orden de inspección que pide revisión humana) y el escalamiento a la
   nube se encola para cuando vuelva el enlace (`persistencia/cola_salida.py`).
4. **Visión**: nube; sin enlace, la foto se encola (y el fallback local solo si la matriz lo avala).

Cada decisión deja un paso `router` en la traza con la regla que decidió y el motivo. Los
perfiles, precios y rutas salen de `datos/modelos.yaml`; acá no hay nombres de modelos.

Invariantes (no se tocan): el modelo —local o de nube— nunca decide el `estado` de una orden
(`evaluar_reglas` es el único), la orden inmediata de inspección se arma en código sin LLM y la
sugerencia del análisis no se publica por MQTT. El router solo cambia DE DÓNDE sale la sugerencia.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable

import yaml
from planta_contrato import EventoSistema

from sistema.config import config
from sistema.integraciones.enlace import enlace_arriba
from sistema.llm import traza
from sistema.llm.analisis import Analizador, Diagnostico
from sistema.llm.control import ConsumoTokens
from sistema.llm.filtro_salida import filtrar
from sistema.llm.proveedores import BASE_URL_NIM, ChatEstructuradoOpenAI, ClienteOpenAI, ErrorProveedor

log = logging.getLogger(__name__)

_ARCHIVO = Path(__file__).resolve().parent.parent / "datos" / "modelos.yaml"


@dataclass(frozen=True)
class Perfil:
    id: str
    proveedor: str
    modelo: str
    donde: str
    precio: tuple[float, float]
    num_ctx: int = 4096
    temperatura: float = 0.0
    num_predict: int = 450
    params_b: float | None = None
    bits: int | None = None
    vision: bool = False
    estado: str = "medir"
    nota: str = ""


@lru_cache(maxsize=1)
def cargar_datos() -> dict:
    return yaml.safe_load(_ARCHIVO.read_text(encoding="utf-8"))


def perfiles() -> dict[str, Perfil]:
    resultado = {}
    for id_, p in cargar_datos()["perfiles"].items():
        resultado[id_] = Perfil(
            id=id_, proveedor=p["proveedor"], modelo=p["modelo"], donde=p["donde"],
            precio=tuple(p["precio"]), num_ctx=p.get("num_ctx", 4096), temperatura=p.get("temperatura", 0.0),
            num_predict=p.get("num_predict", 450), params_b=p.get("params_b"), bits=p.get("bits"),
            vision=bool(p.get("vision")), estado=p.get("estado", "medir"), nota=p.get("nota", ""),
        )
    return resultado


def rutas() -> dict[str, dict]:
    return cargar_datos()["rutas"]


def registrar_precios() -> None:
    """Pasa los precios de lista de referencia a la traza (`costo_ref_usd`)."""
    for p in perfiles().values():
        traza.PRECIOS_REF[p.modelo] = p.precio


registrar_precios()


@dataclass
class Decision:
    tarea: str
    donde: str  # "local" | "nube" | "cola"
    perfil: Perfil | None
    regla: str
    motivo: str
    extra: dict = field(default_factory=dict)


class Router:
    def __init__(
        self,
        *,
        enlace: Callable[[], bool] = enlace_arriba,
        api_key: Callable[[], str] = lambda: config.nvidia_api_key,
        habilitar_nube: Callable[[], bool] = lambda: config.router_nube_habilitada,
    ) -> None:
        self._enlace, self._api_key, self._habilitar = enlace, api_key, habilitar_nube
        self._perfiles = perfiles()
        self._rutas = rutas()

    def perfil(self, id_: str) -> Perfil:
        return self._perfiles[id_]

    def nube_disponible(self) -> tuple[bool, str]:
        if not self._habilitar():
            return False, "nube deshabilitada por configuración"
        if not self._api_key():
            return False, "sin NVIDIA_API_KEY"
        if not self._enlace():
            return False, "sin enlace"
        return True, "enlace y clave disponibles"

    def _registrar(self, d: Decision) -> Decision:
        with traza.paso(
            "router", "decidir", modelo=None, donde=d.donde,
            args={"tarea": d.tarea, "regla": d.regla, "perfil": d.perfil.id if d.perfil else None, **d.extra},
        ) as p:
            p.resultado = d.motivo
        return d

    def para_analisis(self, intento: int) -> Decision:
        """`intento` 0: primer pedido (local). `intento` >= 1: el validador rechazó el anterior."""
        ruta = self._rutas["analisis"]
        local = self._perfiles[ruta["local"]]
        if intento == 0:
            return self._registrar(Decision(
                "analisis", "local", local, "cascada:primer-paso",
                "el más barato que alcanza: se prueba primero el local",
            ))
        if not ruta.get("escalar_si_rechaza"):
            return self._registrar(Decision("analisis", "local", local, "cascada", "sin escalamiento configurado"))
        ok, por_que = self.nube_disponible()
        if ok:
            return self._registrar(Decision(
                "analisis", "nube", self._perfiles[ruta["nube"]], "cascada:validador-rechazo",
                "el validador rechazó la salida local: se escala a la nube una vez",
            ))
        return self._registrar(Decision(
            "analisis", "cola", None, "cascada:sin-nube",
            f"el validador rechazó la salida local pero la nube no está disponible ({por_que}): "
            "queda la orden de inspección y el escalamiento se encola",
            extra={"fallback": local.id},
        ))

    def para_vision(self) -> Decision:
        ruta = self._rutas["vision"]
        ok, por_que = self.nube_disponible()
        if ok:
            return self._registrar(Decision(
                "vision", "nube", self._perfiles[ruta["nube"]], "vision:nube", "visión multimodal en la nube",
            ))
        if ruta.get("fallback_habilitado") and ruta.get("fallback"):
            return self._registrar(Decision(
                "vision", "local", self._perfiles[ruta["fallback"]], "vision:fallback-local",
                f"{por_que}: fallback local (la matriz lo avala)",
            ))
        return self._registrar(Decision(
            "vision", "cola", None, "vision:sin-nube", f"{por_que}: la foto queda en la cola de salida",
        ))


def _cliente_nube(perfil: Perfil) -> ClienteOpenAI:
    return ClienteOpenAI(
        base_url=BASE_URL_NIM, modelo=perfil.modelo, api_key=config.nvidia_api_key, donde="nube",
        timeout_s=config.timeout_analisis_nube_s, temperatura=perfil.temperatura, max_tokens=perfil.num_predict,
        # Nemotron razona antes de contestar: sin esto el razonamiento se come `max_tokens`.
        extra={"chat_template_kwargs": {"enable_thinking": False}}, usar_cache=True,
    )


def _filtro_con_traza(texto: str) -> str:
    resultado = filtrar(texto)
    with traza.paso("router", "filtro_salida", args={"tapado": resultado.tapado}) as p:
        p.resultado = "sin cambios" if not resultado.hubo_cambios else f"tapado: {resultado.tapado}"
    return resultado.texto


class AnalizadorRouter:
    """Mismo contrato que `Analizador` (`analizar(evento, consumo)`), con la cascada del router.
    `procesar_evento_escalado` le pasa `intento` (0, 1, ...): el segundo pedido existe porque el
    revisor rechazó el primero."""

    acepta_intento = True

    def __init__(
        self,
        http,
        traductor,
        buscar_citas,
        *,
        router: Router | None = None,
        local: Analizador | None = None,
        nube: Analizador | None = None,
        encolar_escalamiento: Callable[[EventoSistema], None] | None = None,
    ) -> None:
        self.router = router or Router()
        self._local = local or Analizador(http, traductor, buscar_citas)
        self._nube = nube
        self._http, self._traductor, self._buscar_citas = http, traductor, buscar_citas
        self._encolar = encolar_escalamiento

    def _analizador_nube(self, perfil: Perfil) -> Analizador:
        if self._nube is None:
            chat = ChatEstructuradoOpenAI(_cliente_nube(perfil), Diagnostico, "analisis", filtro=_filtro_con_traza)
            self._nube = Analizador(self._http, self._traductor, self._buscar_citas, chat=chat)
        return self._nube

    def analizar(self, evento: EventoSistema, consumo: ConsumoTokens | None = None, intento: int = 0) -> Diagnostico:
        decision = self.router.para_analisis(intento)
        if intento == 0 and self._encolar:
            # Sin enlace (pero con clave y nube habilitada) el análisis de nube queda diferido: se
            # encola desde el primer pedido, así `pendientes_sincronizar` sube durante el corte y el
            # análisis de mejor calidad sale, en orden, cuando vuelve el enlace.
            ok, por_que = self.router.nube_disponible()
            if not ok and por_que == "sin enlace":
                self._encolar(evento)
        if decision.donde == "nube":
            try:
                return self._analizador_nube(decision.perfil).analizar(evento, consumo)
            except ErrorProveedor as e:
                # La nube no contestó (429 sin resolver, red, JSON inválido): fallback al modelo
                # local, con el motivo en la traza, y el escalamiento queda en la cola de salida.
                with traza.paso("router", "fallo_nube", donde="nube", modelo=decision.perfil.modelo) as p:
                    p.resultado = f"{type(e).__name__}: {e}"[:300]
                if self._encolar:
                    self._encolar(evento)
        if decision.donde == "cola":
            # Sin nube: el fallback es el modelo local (mismo camino que antes de la Entrega 3). Se
            # encola el escalamiento solo si lo que falta es el enlace (con clave y nube habilitada);
            # sin clave nunca va a salir y quedaría pendiente para siempre.
            if self._encolar and self.router.nube_disponible()[1] == "sin enlace":
                self._encolar(evento)
        return self._local.analizar(evento, consumo)


class AnalizadorSoloNube:
    """Para el consumidor de la cola de salida: el análisis diferido se hace SIEMPRE en la nube, y
    un error del proveedor se propaga (no se reemplaza por una orden de inspección) para que la cola
    lo reintente."""

    acepta_intento = False

    def __init__(self, http, traductor, buscar_citas, router: Router | None = None) -> None:
        self._interno = AnalizadorRouter(http, traductor, buscar_citas, router=router)

    def analizar(self, evento: EventoSistema, consumo: ConsumoTokens | None = None) -> Diagnostico:
        perfil = self._interno.router.perfil(rutas()["analisis"]["nube"])
        return self._interno._analizador_nube(perfil).analizar(evento, consumo)


def crear_analizador(http, traductor, buscar_citas, encolar_escalamiento=None) -> AnalizadorRouter:
    return AnalizadorRouter(http, traductor, buscar_citas, encolar_escalamiento=encolar_escalamiento)
