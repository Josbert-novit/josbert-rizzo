from evaluacion.matriz_transcripcion import wer
from evaluacion.medir_recursos import arranques_etiquetados


def test_wer_ignora_formato_de_numeros_y_tildes():
    ref = "La uno está en ciento catorce kilogramos. Fueron tres coma cuatro horas."
    hip = "la 1 esta en 114 kilogramos, fueron 3,4 horas"
    assert wer(ref, hip) < 0.1


def test_wer_cuenta_palabras_mal_entendidas():
    assert wer("el primario me dio cero", "y primario medio cero") > 0.3
    assert wer("", "") == 0.0


def test_arranques_etiquetados_separa_frio_de_reinicio():
    log = (
        "agente-1 | 2026-11-30 13:25:05,799 INFO conectado al broker (rc=Success)\n"
        "agente-1 | 2026-11-30 13:25:22,185 INFO [preparar] arranque completo (Ollama) en 11.1 s más\n"
        "agente-1 | 2026-11-30 13:27:13,166 INFO conectado al broker (rc=Success)\n"
        "agente-1 | 2026-11-30 13:27:57,442 INFO [preparar] arranque completo (Ollama) en 36.5 s más\n"
    )
    frio, reinicio = arranques_etiquetados(log)
    assert frio["tipo"] == "frío" and frio["interno_s"] == 11.1 and frio["reloj_s"] == 17
    assert reinicio["tipo"] != "frío" and reinicio["interno_s"] == 36.5 and reinicio["reloj_s"] == 44
