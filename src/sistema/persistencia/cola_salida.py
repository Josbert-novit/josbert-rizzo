"""Cola de salida persistida y en orden (Entrega 3, 4.2 — Fase 18).

Todo lo que necesita el enlace a internet y no pudo salir (fotos para visión, análisis de órdenes
en la nube) queda acá, en Postgres, en vez de en memoria: sobrevive a un reinicio (corte de luz) y
se procesa **en orden de llegada** (`seq`) cuando vuelve el enlace. Mismo esqueleto que
`planta_kit/cola.py`.

- `clave` única: encolar dos veces lo mismo (el evento que escala dos veces, la foto que llega por
  dos caminos) no duplica el trabajo.
- `estado`: `pendiente` → `hecho` o `fallido` (error permanente o tope de intentos). Lo único que
  cuenta como pendiente de sincronizar es lo `pendiente`.
"""

import json

import psycopg

from sistema.persistencia import conexion

DDL = """
CREATE TABLE IF NOT EXISTS cola_salida (
    seq BIGSERIAL PRIMARY KEY,
    clave TEXT NOT NULL UNIQUE,
    tipo TEXT NOT NULL,
    payload JSONB NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente',
    intentos INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    creada_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    resuelta_en TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS cola_salida_pendiente_idx ON cola_salida (seq) WHERE estado = 'pendiente';
"""

MAX_INTENTOS = 5


def conectar() -> psycopg.Connection:
    return conexion.conectar("cola_salida", DDL)


def encolar(conn: psycopg.Connection, clave: str, tipo: str, payload: dict) -> bool:
    """`True` si entró; `False` si ya estaba (idempotente por `clave`)."""
    fila = conn.execute(
        """
        INSERT INTO cola_salida (clave, tipo, payload) VALUES (%s, %s, %s::jsonb)
        ON CONFLICT (clave) DO NOTHING RETURNING seq
        """,
        (clave, tipo, json.dumps(payload, ensure_ascii=False, default=str)),
    ).fetchone()
    return fila is not None


def pendientes(conn: psycopg.Connection, tipo: str | None = None) -> list[dict]:
    """En orden de `seq`: el primero que entró es el primero que sale."""
    filtro, params = ("AND tipo = %s", (tipo,)) if tipo else ("", ())
    filas = conn.execute(
        f"SELECT seq, clave, tipo, payload, intentos FROM cola_salida WHERE estado = 'pendiente' {filtro} ORDER BY seq",
        params,
    ).fetchall()
    return [{"seq": s, "clave": c, "tipo": t, "payload": p, "intentos": i} for s, c, t, p, i in filas]


def contar_pendientes(conn: psycopg.Connection, tipo: str | None = None) -> int:
    filtro, params = ("AND tipo = %s", (tipo,)) if tipo else ("", ())
    fila = conn.execute(f"SELECT count(*) FROM cola_salida WHERE estado = 'pendiente' {filtro}", params).fetchone()
    return fila[0] if fila else 0


def marcar_hecho(conn: psycopg.Connection, clave: str) -> None:
    conn.execute(
        "UPDATE cola_salida SET estado = 'hecho', resuelta_en = now(), error = NULL WHERE clave = %s", (clave,)
    )


def marcar_fallido(conn: psycopg.Connection, clave: str, error: str) -> None:
    conn.execute(
        "UPDATE cola_salida SET estado = 'fallido', resuelta_en = now(), error = %s WHERE clave = %s",
        (error[:500], clave),
    )


def registrar_intento_fallido(conn: psycopg.Connection, clave: str, error: str, tope: int = MAX_INTENTOS) -> bool:
    """Suma un intento. Devuelve `True` si llegó al tope y quedó `fallido` (no se reintenta más)."""
    fila = conn.execute(
        "UPDATE cola_salida SET intentos = intentos + 1, error = %s WHERE clave = %s RETURNING intentos",
        (error[:500], clave),
    ).fetchone()
    if fila and fila[0] >= tope:
        marcar_fallido(conn, clave, f"tope de {tope} intentos: {error}")
        return True
    return False
