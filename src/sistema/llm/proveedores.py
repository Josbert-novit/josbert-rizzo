"""Cliente único compatible con OpenAI para todos los proveedores (Entrega 3, Fase 17.2).

Ollama (`/v1`) y NVIDIA NIM hablan el mismo protocolo (`/chat/completions`), así que el router usa
una sola interfaz y el perfil elige el destino (mismo criterio que `Comun/Proveedores.cs` de las
demos de la cátedra). Qué resuelve:

- **Salida estructurada**: `response_format` con JSON Schema; si el proveedor lo rechaza (400/422),
  se reintenta pidiendo el JSON en el prompt y se valida igual con Pydantic.
- **429 con `Retry-After`**: se respeta la espera (con tope) y se reintenta; si no alcanza, se
  levanta `ProveedorSaturado` y el router cae al modelo chico local.
- **Fallo de red**: se marca el enlace como caído al instante (`integraciones/enlace.marcar_caido`)
  en vez de esperar al próximo chequeo del latido, y se levanta `ProveedorCaido`.
- **Traza**: cada llamada deja su paso con modelo, dónde corrió, tokens reales y ms.
"""

import json
import logging
import time
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from sistema.integraciones import enlace
from sistema.llm import cache
from sistema.llm.traza import paso

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

BASE_URL_NIM = "https://integrate.api.nvidia.com/v1"
ESPERA_MAXIMA_429_S = 10.0  # tope a lo que se acepta esperar por un Retry-After


class ErrorProveedor(Exception):
    """Base: el router lo trata como 'este modelo no contestó, probar el siguiente'."""


class ProveedorCaido(ErrorProveedor):
    """Sin red / timeout / DNS: se marcó el enlace caído."""


class ProveedorSaturado(ErrorProveedor):
    """429 que no se resolvió esperando el `Retry-After`."""


class RespuestaInvalida(ErrorProveedor):
    """Contestó, pero no con un JSON que valide contra el esquema."""


def _json_de(contenido: str) -> dict:
    texto = contenido.strip()
    if texto.startswith("```"):
        texto = texto.strip("`").removeprefix("json").strip()
    inicio, fin = texto.find("{"), texto.rfind("}")
    if inicio == -1 or fin == -1:
        raise RespuestaInvalida(f"la respuesta no es un JSON: {contenido[:120]!r}")
    return json.loads(texto[inicio : fin + 1])


class ClienteOpenAI:
    def __init__(
        self, *, base_url: str, modelo: str, api_key: str = "", donde: str = "nube",
        timeout_s: float = 60.0, temperatura: float = 0.0, max_tokens: int | None = None,
        extra: dict | None = None, usar_cache: bool = False, post=httpx.post, dormir=time.sleep,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self.modelo, self.donde = modelo, donde
        self._api_key, self._timeout, self._temp, self._max_tokens = api_key, timeout_s, temperatura, max_tokens
        self._extra = extra or {}
        self._post, self._dormir, self._usar_cache = post, dormir, usar_cache

    # ---------------------------------------------------------------- bajo nivel
    def _cuerpo(self, mensajes: list[tuple[str, str]], esquema: dict | None) -> dict:
        roles = {"system": "system", "human": "user", "ai": "assistant"}
        cuerpo: dict = {
            "model": self.modelo,
            "messages": [{"role": roles.get(r, r), "content": c} for r, c in mensajes],
            "temperature": self._temp,
            **self._extra,
        }
        if self._max_tokens:
            cuerpo["max_tokens"] = self._max_tokens
        if esquema is not None:
            cuerpo["response_format"] = {
                "type": "json_schema", "json_schema": {"name": "respuesta", "schema": esquema},
            }
        return cuerpo

    def _enviar(self, cuerpo: dict) -> httpx.Response:
        cabeceras = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        for intento in (0, 1):
            try:
                r = self._post(f"{self._base_url}/chat/completions", headers=cabeceras, json=cuerpo,
                               timeout=self._timeout)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.ProxyError, httpx.NetworkError) as e:
                if self.donde == "nube":
                    enlace.marcar_caido()
                raise ProveedorCaido(f"{self.modelo}: {type(e).__name__}") from e
            if r.status_code == 429:
                espera = min(float(r.headers.get("Retry-After", "2") or 2), ESPERA_MAXIMA_429_S)
                if intento == 1:
                    raise ProveedorSaturado(f"{self.modelo}: 429 tras esperar {espera:.0f} s")
                log.warning("%s: 429, espera %.1f s (Retry-After)", self.modelo, espera)
                self._dormir(espera)
                continue
            return r
        raise ProveedorSaturado(f"{self.modelo}: 429")  # inalcanzable; por tipado

    # ---------------------------------------------------------------- alto nivel
    def completar(self, mensajes: list[tuple[str, str]], esquema: dict | None = None,
                  tarea: str = "llm") -> tuple[str, int, int]:
        """Devuelve (contenido, tokens_entrada, tokens_salida). Deja un paso en la traza."""
        with paso(tarea, "llm", modelo=self.modelo, donde=self.donde) as p:
            k = cache.clave(self.modelo, mensajes, esquema) if self._usar_cache else None
            guardado = cache.leer(k) if k else None
            if guardado is not None:
                p.resultado = "cache"  # no se llamó al proveedor: 0 tokens, 0 costo
                return guardado["contenido"], 0, 0
            r = self._enviar(self._cuerpo(mensajes, esquema))
            if esquema is not None and r.status_code in (400, 422):
                # El proveedor no soporta response_format: se pide el JSON en el prompt.
                pedido = [*mensajes, ("human", "Respondé SOLO con un JSON que cumpla este esquema: "
                                      + json.dumps(esquema, ensure_ascii=False))]
                r = self._enviar(self._cuerpo(pedido, None))
            if r.status_code >= 400:
                raise ErrorProveedor(f"{self.modelo}: HTTP {r.status_code}")
            datos = r.json()
            contenido = (datos["choices"][0]["message"].get("content") or "").strip()
            uso = datos.get("usage") or {}
            entrada, salida = int(uso.get("prompt_tokens") or 0), int(uso.get("completion_tokens") or 0)
            cacheados = int((uso.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
            p.tokens(entrada, salida, cacheados)
            p.resultado = "ok"
            if not contenido:
                raise RespuestaInvalida(f"{self.modelo}: respuesta vacía")
            if k:
                cache.guardar(k, {"contenido": contenido})
            return contenido, entrada, salida

    def estructurado(self, mensajes: list[tuple[str, str]], modelo_salida: type[T], tarea: str = "llm") -> T:
        contenido, _, _ = self.completar(mensajes, modelo_salida.model_json_schema(), tarea)
        try:
            return modelo_salida.model_validate(_json_de(contenido))
        except (ValidationError, json.JSONDecodeError, RespuestaInvalida) as e:
            raise RespuestaInvalida(f"{self.modelo}: {type(e).__name__}: {str(e)[:200]}") from e


class ChatEstructuradoOpenAI:
    """Adaptador al protocolo `ChatEstructurado` de `llm/analisis.py` (`invoke(mensajes, config)`),
    para que el mismo `Analizador` corra con un modelo local o de nube. `filtro` recibe el texto del
    usuario y devuelve el que sale (el filtro de datos sensibles antes de la nube)."""

    def __init__(self, cliente: ClienteOpenAI, modelo_salida: type[BaseModel], tarea: str, filtro=None) -> None:
        self._cliente, self._salida, self._tarea, self._filtro = cliente, modelo_salida, tarea, filtro

    def invoke(self, mensajes: list[tuple[str, str]], config: dict | None = None):
        if self._filtro is not None:
            mensajes = [(r, self._filtro(c)) if r == "human" else (r, c) for r, c in mensajes]
        return self._cliente.estructurado(mensajes, self._salida, self._tarea)
