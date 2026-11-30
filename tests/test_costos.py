"""Fase 20.2: costos por nota / orden y proyección a 1.000 notas desde la traza."""

import pytest

from evaluacion.costos import calcular, proyeccion, tabla_markdown


def _p(nota=None, orden=None, tin=0, tout=0, costo=0.0, donde="local", modelo="m"):
    return {"nota_id": nota, "orden_id": orden, "tokens_entrada": tin, "tokens_salida": tout,
            "costo_ref_usd": costo, "costo_usd": 0, "donde": donde, "modelo": modelo}


PASOS = [
    _p("N1", tin=1000, tout=100, costo=0.0017),
    _p("N2"),  # nota resuelta por el parser: sin LLM, costo 0
    _p("N3", tin=500, tout=50, costo=0.0008),
    _p(orden="O1", tin=4000, tout=400, costo=0.0056, donde="nube"),
    _p(orden="O2", tin=3000, tout=300, costo=0.004),
]


def test_costo_por_nota_y_por_orden():
    r = calcular(PASOS)
    assert r["notas_total"] == 3 and r["ordenes_total"] == 2
    assert r["nota"]["promedio"] == pytest.approx((0.0017 + 0 + 0.0008) / 3)
    assert r["orden"]["promedio"] == pytest.approx((0.0056 + 0.004) / 2)
    assert r["notas_con_llm"] == 2 and r["ordenes_con_nube"] == 1


def test_proyeccion_a_1000_notas_escala_con_la_mezcla_observada():
    r = calcular(PASOS)
    p = proyeccion(r, 1000)
    assert p["ordenes_estimadas"] == round(2 / 3 * 1000)
    assert p["ref_notas_usd"] == pytest.approx(r["nota"]["promedio"] * 1000)
    assert p["ref_total_usd"] == pytest.approx(p["ref_notas_usd"] + p["ref_ordenes_usd"])
    assert p["real_usd"] == 0.0
    assert p["pct_ordenes_a_la_nube"] == pytest.approx(50.0)


def test_la_tabla_informa_costo_real_cero_y_presupuesto():
    r = calcular(PASOS)
    t = tabla_markdown(r, proyeccion(r))
    assert "Presupuesto 1.000 notas" in t and "**0.00**" in t


def test_sin_datos_no_explota():
    r = calcular([])
    assert proyeccion(r)["ref_total_usd"] == 0
