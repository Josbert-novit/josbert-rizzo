"""Fase 18: la cola de salida se procesa en orden, es idempotente y no deja pendientes eternos."""

import pytest

from sistema.persistencia import cola_salida as real
from sistema.procesamiento import cola_salida as consumidor


class AlmacenFalso:
    """Mismo contrato que `persistencia/cola_salida.py`, en memoria."""

    MAX_INTENTOS = real.MAX_INTENTOS

    def __init__(self):
        self.filas: dict[str, dict] = {}
        self._seq = 0

    def conectar(self):
        return self

    def close(self):
        pass

    def encolar(self, conn, clave, tipo, payload):
        if clave in self.filas:
            return False
        self._seq += 1
        self.filas[clave] = {"seq": self._seq, "clave": clave, "tipo": tipo, "payload": payload,
                             "estado": "pendiente", "intentos": 0, "error": None}
        return True

    def pendientes(self, conn, tipo=None):
        return sorted((f for f in self.filas.values() if f["estado"] == "pendiente" and tipo in (None, f["tipo"])),
                      key=lambda f: f["seq"])

    def contar_pendientes(self, conn, tipo=None):
        return len(self.pendientes(conn, tipo))

    def marcar_hecho(self, conn, clave):
        self.filas[clave]["estado"] = "hecho"

    def marcar_fallido(self, conn, clave, error):
        self.filas[clave].update(estado="fallido", error=error)

    def registrar_intento_fallido(self, conn, clave, error, tope=real.MAX_INTENTOS):
        f = self.filas[clave]
        f["intentos"] += 1
        f["error"] = error
        if f["intentos"] >= tope:
            self.marcar_fallido(conn, clave, error)
            return True
        return False


@pytest.fixture
def almacen(monkeypatch):
    a = AlmacenFalso()
    monkeypatch.setattr(consumidor, "cola_salida", a)
    monkeypatch.setattr(consumidor, "paso", lambda *a, **k: _SinTraza())
    return a


class _SinTraza:
    resultado = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _procesar(almacen, manejadores, enlace=lambda: True, **kw):
    return consumidor.procesar(manejadores, enlace=enlace, conectar=almacen.conectar, **kw)


def test_procesa_en_orden_de_seq(almacen):
    for n in ("a", "b", "c"):
        almacen.encolar(None, n, "foto", {"n": n})
    vistos = []
    hechos = _procesar(almacen, {"foto": lambda conn, it: vistos.append(it["payload"]["n"]) or True})
    assert vistos == ["a", "b", "c"] and hechos == 3 and almacen.contar_pendientes(None) == 0


def test_mezcla_tipos_respeta_el_orden_global(almacen):
    almacen.encolar(None, "f1", "foto", {})
    almacen.encolar(None, "e1", "analisis_nube", {})
    almacen.encolar(None, "f2", "foto", {})
    vistos = []
    reg = lambda conn, it: vistos.append(it["clave"]) or True  # noqa: E731
    _procesar(almacen, {"foto": reg, "analisis_nube": reg})
    assert vistos == ["f1", "e1", "f2"]


def test_sin_enlace_no_procesa_nada_y_queda_pendiente(almacen):
    almacen.encolar(None, "a", "foto", {})
    assert _procesar(almacen, {"foto": lambda c, i: True}, enlace=lambda: False) == 0
    assert almacen.contar_pendientes(None) == 1


def test_idempotente_por_clave(almacen):
    assert almacen.encolar(None, "analisis_nube:EVT-1", "analisis_nube", {}) is True
    assert almacen.encolar(None, "analisis_nube:EVT-1", "analisis_nube", {}) is False
    assert almacen.contar_pendientes(None) == 1


def test_falla_transitoria_corta_la_vuelta_para_no_romper_el_orden(almacen):
    for n in ("a", "b", "c"):
        almacen.encolar(None, n, "foto", {"n": n})
    vistos = []

    def manejador(conn, it):
        vistos.append(it["payload"]["n"])
        return it["payload"]["n"] != "b"  # b falla de forma transitoria

    assert _procesar(almacen, {"foto": manejador}) == 1
    assert vistos == ["a", "b"]  # c no se intenta: seguiría rompiendo el orden
    assert [f["clave"] for f in almacen.pendientes(None)] == ["b", "c"]
    # La vuelta siguiente reintenta b y, si sale, sigue con c.
    assert _procesar(almacen, {"foto": lambda c, i: True}) == 2 and almacen.contar_pendientes(None) == 0


def test_reintentos_con_tope_dejan_fallido_y_siguen(almacen):
    almacen.encolar(None, "mala", "foto", {})
    almacen.encolar(None, "buena", "foto", {})
    manejador = lambda conn, it: it["clave"] != "mala"  # noqa: E731
    for _ in range(3):
        _procesar(almacen, {"foto": manejador}, tope_intentos=3)
    assert almacen.filas["mala"]["estado"] == "fallido"
    assert almacen.filas["buena"]["estado"] == "hecho"
    assert almacen.contar_pendientes(None) == 0  # `pendientes_sincronizar` vuelve a 0


def test_excepcion_cuenta_como_intento_y_tipo_desconocido_falla(almacen):
    almacen.encolar(None, "x", "raro", {})
    _procesar(almacen, {})
    assert almacen.filas["x"]["estado"] == "fallido" and "manejador" in almacen.filas["x"]["error"]

    almacen.encolar(None, "y", "foto", {})

    def explota(conn, it):
        raise RuntimeError("timeout")

    _procesar(almacen, {"foto": explota})
    assert almacen.filas["y"]["intentos"] == 1 and almacen.filas["y"]["estado"] == "pendiente"


def test_enlace_que_cae_a_mitad_de_la_vuelta_corta(almacen):
    for n in ("a", "b"):
        almacen.encolar(None, n, "foto", {"n": n})
    estados = iter([True, True, False])  # enlace inicial, antes de a, antes de b (caído)
    _procesar(almacen, {"foto": lambda c, i: True}, enlace=lambda: next(estados))
    assert [f["clave"] for f in almacen.pendientes(None)] == ["b"]


def test_el_ddl_de_la_cola_es_persistente_y_ordenada():
    # Es lo que sobrevive al corte de luz: tabla propia, `seq` serial y clave única.
    assert "seq BIGSERIAL PRIMARY KEY" in real.DDL and "clave TEXT NOT NULL UNIQUE" in real.DDL


def test_corte_de_enlace_de_punta_a_punta_con_analisis_diferido_y_fotos(almacen):
    """Lo que pide E del anexo: durante el corte `pendientes` sube y no sale nada; al volver el enlace
    sale todo en orden (análisis en nube y fotos mezclados) y `pendientes` vuelve a 0."""
    estado = {"enlace": False}
    salio = []

    def analisis(conn, item):
        salio.append(("analisis", item["payload"]["evento"]["id"]))
        return True

    def foto(conn, item):
        salio.append(("foto", item["payload"]["id"]))
        return True

    manejadores = {"analisis_nube": analisis, "foto": foto}
    almacen.encolar(None, "analisis_nube:EVT-1", "analisis_nube", {"evento": {"id": "EVT-1"}})
    almacen.encolar(None, "foto:F-1", "foto", {"id": "F-1"})
    almacen.encolar(None, "analisis_nube:EVT-2", "analisis_nube", {"evento": {"id": "EVT-2"}})

    # Corte: nada sale, la cola es visible y no se pierde nada.
    assert _procesar(almacen, manejadores, enlace=lambda: estado["enlace"]) == 0
    assert almacen.contar_pendientes(None) == 3 and salio == []

    # Sigue entrando trabajo durante el corte; un reintento de lo mismo no duplica.
    assert almacen.encolar(None, "foto:F-2", "foto", {"id": "F-2"})
    assert not almacen.encolar(None, "analisis_nube:EVT-1", "analisis_nube", {"evento": {"id": "EVT-1"}})
    assert almacen.contar_pendientes(None) == 4

    # Vuelve el enlace: sale todo, en el orden en que entró, y queda en cero.
    estado["enlace"] = True
    assert _procesar(almacen, manejadores, enlace=lambda: estado["enlace"]) == 4
    assert salio == [("analisis", "EVT-1"), ("foto", "F-1"), ("analisis", "EVT-2"), ("foto", "F-2")]
    assert almacen.contar_pendientes(None) == 0
