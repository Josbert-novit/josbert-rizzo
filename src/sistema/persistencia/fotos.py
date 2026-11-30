"""Fotos pendientes de análisis de visión (Fase 13.2), ahora sobre la cola de salida persistida.

Mismo motivo que `ordenes.py`: cuando no hay enlace (`enlace_arriba()`), el análisis de una foto no
puede bloquear nada (ni la alerta de seguridad ni el borrador de orden), así que se encola en vez
de esperar. Desde la Entrega 3 (Fase 18) no tiene tabla propia: es el tipo `foto` de
`persistencia/cola_salida.py` — una única cola, en orden, para todo lo que espera al enlace. La API
(`encolar`, `pendientes`, `marcar_resuelta`, `contar_sin_resolver`) no cambió.
"""

import psycopg

from sistema.persistencia import cola_salida

TIPO = "foto"


def _clave(foto_id: str) -> str:
    return f"{TIPO}:{foto_id}"


def conectar() -> psycopg.Connection:
    # Lote 6 (B5/B6): con timeouts y el DDL una sola vez por proceso (ver `conexion.py`).
    return cola_salida.conectar()


def encolar(conn: psycopg.Connection, foto_id: str, url: str, orden_id: str | None = None) -> None:
    cola_salida.encolar(conn, _clave(foto_id), TIPO, {"id": foto_id, "url": url, "orden_id": orden_id})


def pendientes(conn: psycopg.Connection) -> list[dict]:
    return [
        {"id": f["payload"]["id"], "url": f["payload"]["url"], "orden_id": f["payload"].get("orden_id")}
        for f in cola_salida.pendientes(conn, TIPO)
    ]


def marcar_resuelta(conn: psycopg.Connection, foto_id: str) -> None:
    cola_salida.marcar_hecho(conn, _clave(foto_id))


def contar_sin_resolver(conn: psycopg.Connection) -> int:
    return cola_salida.contar_pendientes(conn, TIPO)
