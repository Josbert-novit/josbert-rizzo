"""Fase 20.5: degradación controlada. Sin clave y sin enlace el parte y la alerta salen igual; el
análisis cae al modelo local y lo que necesita la nube queda en la cola, sin romper nada."""

import pytest
from planta_contrato import EventoSistema

from evaluacion.medir_recursos import arranque_desde_log, resumen_recursos, tokens_por_segundo
from sistema.llm.router import AnalizadorRouter, Router
from sistema.persistencia import traza as persistencia
from sistema.procesamiento.seguridad import detectar

EVENTO = EventoSistema.model_validate({
    "id": "EVT-9", "ts": "2026-11-30T10:00:00+00:00", "tipo": "Escalado", "origen": "parte",
    "nota_ids": [], "equipo": "B-101", "resumen": "vibración alta",
})


@pytest.fixture(autouse=True)
def _sin_postgres(monkeypatch):
    monkeypatch.setattr(persistencia.escritor, "registrar", lambda p: None)


class _Local:
    def analizar(self, evento, consumo=None):
        return "diagnostico-local"


def test_la_alerta_de_seguridad_no_depende_de_la_nube_ni_del_enlace():
    # Regla en código: es lo que tiene que seguir saliendo en `tormenta-perfecta` (4 h sin enlace).
    assert detectar("hay olor a gas en la bomba dos").codigo == "S2"


@pytest.mark.parametrize("enlace,clave", [(False, "k"), (True, ""), (False, "")])
def test_el_analisis_cae_a_local_sin_clave_o_sin_enlace(enlace, clave):
    encolados = []
    a = AnalizadorRouter(
        None, None, None, local=_Local(), encolar_escalamiento=encolados.append,
        router=Router(enlace=lambda: enlace, api_key=lambda: clave, habilitar_nube=lambda: True),
    )
    assert a.analizar(EVENTO, intento=0) == "diagnostico-local"
    assert a.analizar(EVENTO, intento=1) == "diagnostico-local"  # el segundo intento tampoco rompe
    # Solo se encola si la nube es alcanzable en principio (hay clave) y lo que falta es el enlace.
    assert bool(encolados) == (not enlace and bool(clave))


def test_nube_apagada_por_configuracion_es_todo_local():
    a = AnalizadorRouter(
        None, None, None, local=_Local(),
        router=Router(enlace=lambda: True, api_key=lambda: "k", habilitar_nube=lambda: False),
    )
    assert a.analizar(EVENTO, intento=1) == "diagnostico-local"


def test_informe_de_recursos_y_tokens_por_segundo():
    datos = {"muestras": [
        {"servicio": "ollama", "cpu_pct": 120.0, "ram_mib": 3000.0},
        {"servicio": "ollama", "cpu_pct": 150.0, "ram_mib": 3500.0},
        {"servicio": "agente", "cpu_pct": 60.0, "ram_mib": 1200.0},
    ], "ollama_ps": [{"modelo": "qwen2.5:1.5b", "tamano": "1.9 GB", "procesador": "100% CPU"}]}
    t = "\n".join(resumen_recursos(datos))
    assert "3500" in t and "4.59 GiB" in t and "qwen2.5:1.5b" in t

    pasos = [{"donde": "local", "modelo": "qwen2.5:1.5b", "tokens_entrada": 1000, "tokens_salida": 100,
              "args": {"prompt_eval_ms": 500.0, "eval_ms": 2000.0}}]
    assert "| qwen2.5:1.5b | 1 | 2000.0 | 50.0 |" in "\n".join(tokens_por_segundo(pasos))


def test_arranque_se_lee_del_log():
    log = "x arranque completo (Ollama precalentado, corpus indexado) en 41.3 s más\n"
    assert arranque_desde_log(log) == [41.3]
