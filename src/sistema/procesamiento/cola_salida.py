"""Consumidor único de la cola de salida (Entrega 3, 4.2 — Fase 18).

Cuando vuelve el enlace, procesa lo que quedó encolado **en orden de `seq`** (el primero que entró,
el primero que sale), una cosa a la vez. Reglas:

- Sin enlace no hace nada: lo pendiente espera (y `pendientes_sincronizar` lo informa).
- Un manejador devuelve `True` (hecho) o `False` (falla transitoria: red, timeout, 5xx). Ante una
  falla transitoria se corta la vuelta —seguir con los de atrás rompería el orden— y se reintenta en
  la próxima; con tope de intentos, para que un trabajo imposible no deje `pendientes_sincronizar`
  arriba para siempre (E2 pide que vuelva a 0).
- Un tipo sin manejador, o una excepción permanente, deja el ítem `fallido` con el motivo.
- Idempotente: cada ítem tiene `clave` única; procesarlo dos veces no duplica el efecto.
"""

from __future__ import annotations

import logging
from typing import Callable

from sistema.integraciones.enlace import enlace_arriba
from sistema.llm.traza import paso
from sistema.persistencia import cola_salida

log = logging.getLogger(__name__)

Manejador = Callable[[object, dict], bool]  # (conn, item) -> hecho


def procesar(
    manejadores: dict[str, Manejador],
    *,
    enlace: Callable[[], bool] = enlace_arriba,
    conectar: Callable[[], object] = cola_salida.conectar,
    tope_intentos: int = cola_salida.MAX_INTENTOS,
) -> int:
    """Procesa la cola en orden. Devuelve cuántos ítems quedaron resueltos en esta vuelta."""
    if not enlace():
        return 0
    conn = conectar()
    hechos = 0
    try:
        for item in cola_salida.pendientes(conn):
            if not enlace():
                break  # el enlace se cayó a mitad de la vuelta: lo que sigue espera
            manejador = manejadores.get(item["tipo"])
            if manejador is None:
                cola_salida.marcar_fallido(conn, item["clave"], f"no hay manejador para el tipo {item['tipo']!r}")
                continue
            with paso("cola_salida", item["tipo"], args={"clave": item["clave"], "seq": item["seq"]}) as p:
                try:
                    hecho = manejador(conn, item)
                except Exception as error:  # noqa: BLE001 — se registra y se decide si reintentar
                    log.exception("cola de salida: falló %s", item["clave"])
                    p.resultado = f"error: {type(error).__name__}"
                    if cola_salida.registrar_intento_fallido(conn, item["clave"], f"{type(error).__name__}: {error}", tope_intentos):
                        continue  # llegó al tope: quedó fallido, se sigue con el próximo
                    break
                if not hecho:
                    p.resultado = "reintentar"
                    if cola_salida.registrar_intento_fallido(conn, item["clave"], "falla transitoria", tope_intentos):
                        continue
                    break
                cola_salida.marcar_hecho(conn, item["clave"])
                p.resultado = "hecho"
                hechos += 1
    finally:
        conn.close()
    return hechos
