"""Registro persistido y consultable de cada decisión (Entrega 3, 4.4 — Fase 16).

Una fila por paso: qué modelo (o regla, o tool) se usó, con qué argumentos, cuántos tokens, cuánto
costó (precio de lista de referencia y costo real) y cuánto tardó. Mismo esqueleto que `ordenes.py`.

La escritura es **best-effort y fuera del camino crítico**: `registrar()` solo encola en memoria y
un hilo inserta en lote. Nunca espera a Postgres dentro de `on_message` (lección de BUGS #22): si la
base está caída el paso se descarta con un aviso, el parte y la alerta salen igual.
"""

import json
import logging
import queue
import threading
import time
from datetime import datetime, timezone

import psycopg

from sistema.persistencia import conexion

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS traza_pasos (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    nota_id TEXT,
    orden_id TEXT,
    evento_id TEXT,
    tarea TEXT NOT NULL,
    paso TEXT NOT NULL,
    modelo TEXT,
    donde TEXT NOT NULL DEFAULT 'local',
    tool TEXT,
    args JSONB,
    tokens_entrada INTEGER NOT NULL DEFAULT 0,
    tokens_salida INTEGER NOT NULL DEFAULT 0,
    costo_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
    costo_ref_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
    ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    resultado TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS traza_pasos_nota_idx ON traza_pasos (nota_id);
CREATE INDEX IF NOT EXISTS traza_pasos_orden_idx ON traza_pasos (orden_id);
CREATE INDEX IF NOT EXISTS traza_pasos_ts_idx ON traza_pasos (ts);
"""

COLUMNAS = (
    "ts", "nota_id", "orden_id", "evento_id", "tarea", "paso", "modelo", "donde", "tool", "args",
    "tokens_entrada", "tokens_salida", "costo_usd", "costo_ref_usd", "ms", "resultado", "error",
)
_NUMERICAS = ("tokens_entrada", "tokens_salida", "costo_usd", "costo_ref_usd", "ms")


def conectar() -> psycopg.Connection:
    return conexion.conectar("traza", DDL)


def _json(valor) -> str | None:
    if valor is None:
        return None
    return json.dumps(valor, ensure_ascii=False, default=str)


def _fila(p: dict) -> list:
    fila = {c: p.get(c) for c in COLUMNAS}
    fila["ts"] = p.get("ts") or datetime.now(timezone.utc)
    fila["donde"] = p.get("donde") or "local"
    fila["args"] = _json(p.get("args"))
    for c in _NUMERICAS:
        fila[c] = p.get(c) or 0
    return [fila[c] for c in COLUMNAS]


def insertar(conn: psycopg.Connection, pasos: list[dict]) -> None:
    marcas = ", ".join("%s::jsonb" if c == "args" else "%s" for c in COLUMNAS)
    sql = f"INSERT INTO traza_pasos ({', '.join(COLUMNAS)}) VALUES ({marcas})"
    with conn.cursor() as cur:
        cur.executemany(sql, [_fila(p) for p in pasos])


def consultar(
    conn: psycopg.Connection, *, nota_id: str | None = None, orden_id: str | None = None,
    desde: str | None = None, tarea: str | None = None, limite: int = 500,
) -> list[dict]:
    condiciones, params = [], []
    for col, val in (("nota_id", nota_id), ("orden_id", orden_id), ("tarea", tarea)):
        if val:
            condiciones.append(f"{col} = %s")
            params.append(val)
    if desde:
        condiciones.append("ts >= %s::timestamptz")
        params.append(desde)
    donde = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
    params.append(max(1, min(limite, 5000)))
    filas = conn.execute(
        f"SELECT id, {', '.join(COLUMNAS)} FROM traza_pasos {donde} ORDER BY id DESC LIMIT %s", params
    ).fetchall()
    cols = ("id", *COLUMNAS)
    salida = []
    for f in filas:
        d = dict(zip(cols, f))
        d["ts"] = d["ts"].isoformat()
        salida.append(d)
    return list(reversed(salida))


def resumen_costos(conn: psycopg.Connection) -> dict:
    """Agregados para `GET /api/costos/resumen`: por tarea y por modelo, más totales."""

    def agrupar(expr: str, nombre: str) -> list[dict]:
        filas = conn.execute(
            f"""SELECT {expr}, count(*), coalesce(sum(tokens_entrada),0), coalesce(sum(tokens_salida),0),
                       coalesce(sum(costo_usd),0), coalesce(sum(costo_ref_usd),0),
                       coalesce(avg(ms),0), coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY ms),0)
                FROM traza_pasos GROUP BY 1 ORDER BY 1"""
        ).fetchall()
        return [
            {nombre: f[0], "pasos": f[1], "tokens_entrada": f[2], "tokens_salida": f[3],
             "costo_usd": f[4], "costo_ref_usd": f[5], "ms_prom": f[6], "ms_p95": f[7]}
            for f in filas
        ]

    tot = conn.execute(
        "SELECT count(*), coalesce(sum(costo_usd),0), coalesce(sum(costo_ref_usd),0), "
        "count(DISTINCT nota_id), count(DISTINCT orden_id) FROM traza_pasos"
    ).fetchone()
    return {
        "total": {"pasos": tot[0], "costo_usd": tot[1], "costo_ref_usd": tot[2],
                  "notas": tot[3], "ordenes": tot[4]},
        "por_tarea": agrupar("tarea", "tarea"),
        "por_modelo": agrupar("coalesce(modelo, tool, paso)", "modelo"),
    }


def metricas_payload(conn: psycopg.Connection, sistema: str) -> dict | None:
    """Payload de `sistema/metricas` (`ConsumoTokens` del contrato de la planta): tokens por modelo
    sumados de la traza persistida. `None` si todavía no hubo llamadas a un modelo."""
    filas = conn.execute(
        """SELECT modelo, sum(tokens_entrada), sum(tokens_salida), sum(ms)
           FROM traza_pasos WHERE modelo IS NOT NULL AND tokens_entrada + tokens_salida > 0
           GROUP BY modelo ORDER BY modelo"""
    ).fetchall()
    if not filas:
        return None
    modelos = [
        {"modelo": m, "tokens_entrada": int(te), "tokens_salida": int(ts_), "tokens_total": int(te + ts_),
         "tokens_por_segundo": round(ts_ / (ms / 1000), 2) if ms and ts_ else None, "velocidad_estimada": False}
        for m, te, ts_, ms in filas
    ]
    entrada = sum(m["tokens_entrada"] for m in modelos)
    salida = sum(m["tokens_salida"] for m in modelos)
    ms_total = sum(f[3] for f in filas)
    return {
        "ts": datetime.now(timezone.utc).isoformat(), "sistema": sistema,
        "tokens_entrada": entrada, "tokens_salida": salida, "tokens_total": entrada + salida,
        "tokens_por_segundo": round(salida / (ms_total / 1000), 2) if ms_total and salida else None,
        "velocidad_estimada": False, "modelos": modelos,
    }


class Escritor:
    """Cola en memoria + hilo que inserta en lote. `registrar()` no bloquea nunca."""

    def __init__(self, tope: int = 5000, lote: int = 50, espera_s: float = 1.0) -> None:
        self._cola: queue.Queue[dict] = queue.Queue(maxsize=tope)
        self._lote, self._espera = lote, espera_s
        self._hilo: threading.Thread | None = None
        self._lock = threading.Lock()
        self.descartados = 0

    def registrar(self, paso: dict) -> None:
        self._arrancar()
        try:
            self._cola.put_nowait(paso)
        except queue.Full:
            self.descartados += 1

    def _arrancar(self) -> None:
        with self._lock:
            if self._hilo is None or not self._hilo.is_alive():
                self._hilo = threading.Thread(target=self._bucle, name="traza-escritor", daemon=True)
                self._hilo.start()

    def _bucle(self) -> None:
        conn = None
        while True:
            lote = [self._cola.get()]
            try:
                while len(lote) < self._lote:
                    lote.append(self._cola.get(timeout=self._espera))
            except queue.Empty:
                pass
            try:
                if conn is None or conn.closed:
                    conn = conectar()
                insertar(conn, lote)
            except Exception as exc:  # best-effort: la traza no puede tirar abajo al agente
                log.warning("traza: no se pudieron guardar %d pasos: %s", len(lote), exc)
                self.descartados += len(lote)
                try:
                    if conn is not None:
                        conn.close()
                except Exception:
                    pass
                conn = None

    def vaciar(self, timeout: float = 5.0) -> None:
        """Espera a que se vacíe la cola (tests y apagado)."""
        fin = time.monotonic() + timeout
        while not self._cola.empty() and time.monotonic() < fin:
            time.sleep(0.05)


escritor = Escritor()
