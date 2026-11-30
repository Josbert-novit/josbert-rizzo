"""Fase 16: el registro de decisiones mide, serializa y nunca bloquea."""

import time

import pytest

from sistema.llm import traza
from sistema.persistencia import traza as persistencia


@pytest.fixture
def capturado(monkeypatch):
    pasos: list[dict] = []
    monkeypatch.setattr(persistencia.escritor, "registrar", pasos.append)
    return pasos


def test_paso_mide_ms_y_tokens(capturado):
    with traza.paso("analisis", "llm", modelo="qwen3.5:4b", nota_id="N1") as p:
        time.sleep(0.02)
        p.tokens(1000, 200)
        p.resultado = "ok"
    (fila,) = capturado
    assert fila["ms"] >= 15
    assert (fila["tokens_entrada"], fila["tokens_salida"]) == (1000, 200)
    assert fila["nota_id"] == "N1" and fila["donde"] == "local"
    assert fila["costo_usd"] == 0 and fila["costo_ref_usd"] == pytest.approx(1200 * 1.5 / 1e6)


def test_error_queda_registrado_y_se_propaga(capturado):
    with pytest.raises(ValueError):
        with traza.paso("cierre", "llm", modelo="m"):
            raise ValueError("boom")
    assert capturado[0]["error"].startswith("ValueError: boom")


def test_args_de_tool_y_contexto_heredado(capturado):
    with traza.contexto(orden_id="OT-1", evento_id="EV-9"):
        with traza.paso("analisis", "tool", tool="buscar_manual", args={"equipo": "B-101", "k": 3}):
            pass
    fila = capturado[0]
    assert fila["tool"] == "buscar_manual" and fila["args"] == {"equipo": "B-101", "k": 3}
    assert (fila["orden_id"], fila["evento_id"]) == ("OT-1", "EV-9")
    assert fila["costo_ref_usd"] == 0  # un paso sin modelo (regla/tool) no tiene costo de tokens


def test_precio_de_lista_y_prefijo_en_cache(monkeypatch):
    monkeypatch.setitem(traza.PRECIOS_REF, "nube-gen", (1.0, 4.0))
    sin = traza.costo_referencia("nube-gen", 10_000, 500)
    con = traza.costo_referencia("nube-gen", 10_000, 500, tokens_cacheados=8_000)
    assert sin == pytest.approx((10_000 * 1.0 + 500 * 4.0) / 1e6)
    assert con < sin


def test_filas_serializan_args_y_numericos():
    fila = persistencia._fila({"tarea": "t", "paso": "p", "args": {"a": "ñ"}, "ms": None})
    cols = persistencia.COLUMNAS
    assert fila[cols.index("args")] == '{"a": "ñ"}'
    assert fila[cols.index("ms")] == 0 and fila[cols.index("donde")] == "local"


def test_registrar_no_bloquea_con_postgres_caido(monkeypatch):
    def caido():
        raise RuntimeError("postgres caido")

    monkeypatch.setattr(persistencia, "conectar", caido)
    esc = persistencia.Escritor(espera_s=0.01)
    inicio = time.perf_counter()
    for _ in range(100):
        esc.registrar({"tarea": "t", "paso": "p"})
    assert time.perf_counter() - inicio < 0.5
    esc.vaciar(2.0)
    time.sleep(0.2)
    assert esc.descartados == 100
