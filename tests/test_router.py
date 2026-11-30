"""Fase 17: router con cascada, fallback local, 429 con Retry-After y filtro de datos."""

import httpx
import pytest
from planta_contrato import EventoSistema

from sistema.llm import proveedores
from sistema.llm.analisis import Diagnostico
from sistema.llm.filtro_salida import filtrar
from sistema.llm.router import AnalizadorRouter, Router
from sistema.persistencia import traza as persistencia


@pytest.fixture(autouse=True)
def _traza_en_memoria(monkeypatch):
    pasos: list[dict] = []
    monkeypatch.setattr(persistencia.escritor, "registrar", pasos.append)
    return pasos


def _router(enlace=True, clave="k", nube=True) -> Router:
    return Router(enlace=lambda: enlace, api_key=lambda: clave, habilitar_nube=lambda: nube)


class _Falso:
    def __init__(self, resultado="ok", error=None):
        self.llamadas, self._res, self._err = [], resultado, error

    def analizar(self, evento, consumo=None):
        self.llamadas.append(evento)
        if self._err:
            raise self._err
        return self._res


EVENTO = EventoSistema.model_validate({
    "id": "EVT-1", "ts": "2026-11-30T10:00:00+00:00", "tipo": "Escalado", "origen": "parte",
    "nota_ids": [], "equipo": "B-101", "resumen": "vibración alta",
})


def test_primer_paso_siempre_local():
    d = _router().para_analisis(0)
    assert d.donde == "local" and d.perfil.donde == "local"


def test_rechazo_del_validador_con_enlace_escala_a_nube():
    d = _router().para_analisis(1)
    assert d.donde == "nube" and d.perfil.donde == "nube" and d.regla == "cascada:validador-rechazo"


@pytest.mark.parametrize("kw", [{"enlace": False}, {"clave": ""}, {"nube": False}])
def test_sin_enlace_sin_clave_o_nube_apagada_no_escala(kw):
    d = _router(**kw).para_analisis(1)
    assert d.donde == "cola" and "no está disponible" in d.motivo


def test_vision_nube_con_enlace_y_cola_sin_enlace():
    assert _router().para_vision().donde == "nube"
    assert _router(enlace=False).para_vision().donde == "cola"


def test_analizador_primer_intento_usa_local_y_no_toca_la_nube():
    local, nube = _Falso("local"), _Falso("nube")
    a = AnalizadorRouter(None, None, None, router=_router(), local=local, nube=nube)
    assert a.analizar(EVENTO, intento=0) == "local" and not nube.llamadas


def test_rechazo_escala_a_la_nube_una_vez():
    local, nube = _Falso("local"), _Falso("nube")
    a = AnalizadorRouter(None, None, None, router=_router(), local=local, nube=nube)
    assert a.analizar(EVENTO, intento=1) == "nube" and len(nube.llamadas) == 1 and not local.llamadas


def test_sin_enlace_cae_al_local_y_encola_la_nube():
    local, encolados = _Falso("local"), []
    a = AnalizadorRouter(None, None, None, router=_router(enlace=False), local=local, nube=_Falso("nube"),
                         encolar_escalamiento=encolados.append)
    assert a.analizar(EVENTO, intento=1) == "local" and encolados == [EVENTO]


def test_fallo_de_la_nube_cae_al_local_con_motivo_en_la_traza(_traza_en_memoria):
    nube = _Falso(error=proveedores.ProveedorCaido("sin red"))
    local, encolados = _Falso("local"), []
    a = AnalizadorRouter(None, None, None, router=_router(), local=local, nube=nube,
                         encolar_escalamiento=encolados.append)
    assert a.analizar(EVENTO, intento=1) == "local" and encolados == [EVENTO]
    fallo = [p for p in _traza_en_memoria if p["paso"] == "fallo_nube"]
    assert fallo and "ProveedorCaido" in fallo[0]["resultado"]


def _resp(status, cuerpo=None, cabeceras=None):
    return httpx.Response(status, json=cuerpo or {}, headers=cabeceras or {})


_OK = {"choices": [{"message": {"content": '{"causas_probables": [], "borrador": null}'}}],
       "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


def test_429_respeta_retry_after_y_reintenta():
    respuestas, dormidos = [_resp(429, cabeceras={"Retry-After": "3"}), _resp(200, _OK)], []
    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="m", post=lambda *a, **k: respuestas.pop(0),
                                  dormir=dormidos.append)
    d = c.estructurado([("human", "hola")], Diagnostico)
    assert dormidos == [3.0] and d.borrador is None


def test_429_que_no_se_resuelve_levanta_saturado():
    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="m", dormir=lambda s: None,
                                  post=lambda *a, **k: _resp(429, cabeceras={"Retry-After": "999"}))
    with pytest.raises(proveedores.ProveedorSaturado):
        c.estructurado([("human", "hola")], Diagnostico)


def test_retry_after_tiene_tope():
    dormidos = []
    respuestas = [_resp(429, cabeceras={"Retry-After": "999"}), _resp(200, _OK)]
    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="m", dormir=dormidos.append,
                                  post=lambda *a, **k: respuestas.pop(0))
    c.estructurado([("human", "hola")], Diagnostico)
    assert dormidos == [proveedores.ESPERA_MAXIMA_429_S]


def test_error_de_red_marca_el_enlace_caido():
    from sistema.integraciones import enlace

    enlace.olvidar_caida()

    def falla(*a, **k):
        raise httpx.ConnectError("sin red")

    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="m", post=falla)
    with pytest.raises(proveedores.ProveedorCaido):
        c.estructurado([("human", "hola")], Diagnostico)
    assert enlace.enlace_arriba() is False
    enlace.olvidar_caida()


def test_si_rechaza_response_format_pide_el_json_en_el_prompt():
    cuerpos, respuestas = [], [_resp(400), _resp(200, _OK)]

    def post(url, headers, json, timeout):
        cuerpos.append(json)
        return respuestas.pop(0)

    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="m", post=post)
    c.estructurado([("human", "hola")], Diagnostico)
    assert "response_format" in cuerpos[0] and "response_format" not in cuerpos[1]
    assert "esquema" in cuerpos[1]["messages"][-1]["content"]


def test_traza_de_la_llamada_a_la_nube_lleva_tokens_y_donde(_traza_en_memoria):
    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="nvidia/nemotron-3.5-lightning-30b-a3b",
                                  post=lambda *a, **k: _resp(200, _OK))
    c.estructurado([("human", "hola")], Diagnostico, tarea="analisis")
    p = _traza_en_memoria[-1]
    assert (p["donde"], p["tokens_entrada"], p["tokens_salida"]) == ("nube", 100, 20)
    assert p["costo_ref_usd"] == pytest.approx((100 * 1.0 + 20 * 4.0) / 1e6)  # precio de lista generalista
    assert p["costo_usd"] == 0


def test_filtro_tapa_datos_personales_y_cuenta():
    r = filtrar("Operador Juan Pérez reportó vibración. Contacto juan@acme.com, tel +54 11 5555 1234. "
                "Parte: B-101 presion=112 psi a las 2026-11-30 10:15")
    assert "Juan" not in r.texto and "acme.com" not in r.texto and "5555" not in r.texto
    assert "B-101 presion=112 psi a las 2026-11-30 10:15" in r.texto  # lo técnico no se toca
    assert {"persona", "email", "telefono"} <= set(r.tapado)


def test_filtro_sin_datos_personales_no_cambia_nada():
    r = filtrar("Evento (Escalado, equipo=B-101): vibración 7.1 mm/s")
    assert not r.hubo_cambios


def test_sin_enlace_el_primer_pedido_ya_deja_el_analisis_de_nube_en_cola():
    # Es lo que hace subir `pendientes_sincronizar` durante el corte (E2).
    local, encolados = _Falso("local"), []
    a = AnalizadorRouter(None, None, None, router=_router(enlace=False), local=local,
                         encolar_escalamiento=encolados.append)
    assert a.analizar(EVENTO, intento=0) == "local" and encolados == [EVENTO]


def test_sin_clave_no_se_encola_nada_porque_la_nube_nunca_va_a_salir():
    encolados = []
    a = AnalizadorRouter(None, None, None, router=_router(enlace=False, clave=""), local=_Falso("local"),
                         encolar_escalamiento=encolados.append)
    a.analizar(EVENTO, intento=0)
    assert encolados == []


def test_cache_de_respuestas_evita_la_segunda_llamada_y_no_cuesta(monkeypatch, tmp_path, _traza_en_memoria):
    from sistema.config import config

    monkeypatch.setattr(config, "media_dir", tmp_path)
    llamadas = []

    def post(*a, **k):
        llamadas.append(1)
        return _resp(200, _OK)

    c = proveedores.ClienteOpenAI(base_url="http://x", modelo="m", post=post, usar_cache=True)
    c.estructurado([("human", "mismo contexto")], Diagnostico)
    c.estructurado([("human", "mismo contexto")], Diagnostico)
    assert len(llamadas) == 1
    ultimo = _traza_en_memoria[-1]
    assert ultimo["resultado"] == "cache" and ultimo["tokens_entrada"] == 0
