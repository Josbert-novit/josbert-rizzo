"""Caché de respuestas de la nube por hash (Entrega 3, Fase 20.3).

El análisis en la nube de un mismo evento con la misma evidencia da lo mismo (temperatura 0): si el
corrector repite una corrida, o la cola de salida reintenta un pedido que ya había contestado, no se
vuelve a pagar. La clave es el hash de modelo + mensajes (ya filtrados) + esquema. Vive en disco
(`MEDIA_DIR/cache_llm`), así sobrevive a un reinicio; cualquier error de caché se ignora: la
caché nunca puede romper una llamada.
"""

import hashlib
import json
import logging
from pathlib import Path

from sistema.config import config

log = logging.getLogger(__name__)


def _carpeta() -> Path:
    return config.media_dir / "cache_llm"


def clave(modelo: str, mensajes: list[tuple[str, str]], esquema: dict | None) -> str:
    crudo = json.dumps([modelo, mensajes, esquema], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(crudo.encode("utf-8")).hexdigest()


def leer(k: str) -> dict | None:
    try:
        archivo = _carpeta() / f"{k}.json"
        return json.loads(archivo.read_text(encoding="utf-8")) if archivo.exists() else None
    except Exception:  # noqa: BLE001
        return None


def guardar(k: str, valor: dict) -> None:
    try:
        carpeta = _carpeta()
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / f"{k}.json").write_text(json.dumps(valor, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.debug("caché de respuestas: no se pudo guardar (%s)", e)
