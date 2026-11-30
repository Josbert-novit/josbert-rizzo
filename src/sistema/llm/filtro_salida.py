"""Filtro de datos antes de salir a la nube (Entrega 3, Fase 17.2b).

Lo que viaja a un proveedor externo se reduce a lo que el análisis necesita: el equipo, las
lecturas, las citas de los manuales. Se tapan los datos personales (nombres de operadores y
contratistas, mails, teléfonos, DNI, legajos) y la traza registra QUÉ se tapó, no el valor. Se
corre sobre el texto del contexto armado por `llm/analisis.py::armar_contexto` justo antes de
mandarlo, así lo que se guarda y se muestra en la planta sigue completo.

Los nombres propios se detectan con patrones (rol + nombre: "operador Juan Pérez", "contratista
ACME SA", "Ejecutor: ...") y con la lista opcional `FILTRO_NOMBRES` (separada por comas) para
nombres concretos que la planta quiera vedar siempre.
"""

import os
import re
from dataclasses import dataclass, field

_NOMBRE = r"[A-ZÁÉÍÓÚÑ][\wáéíóúñ'.-]+(?:\s+(?:de|del|la|los)?\s*[A-ZÁÉÍÓÚÑ][\wáéíóúñ'.-]+){0,3}"

_PATRONES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    # Solo formatos de teléfono reales: no confundir con fechas ISO ni con lecturas del historiador.
    ("telefono", re.compile(r"\+\d[\d\s-]{8,14}\d|\d{2,4}[\s-]\d{4}[\s-]\d{4}"), "[TELEFONO]"),
    ("dni", re.compile(r"\b(?:DNI|CUIL|CUIT)\s*:?\s*[\d.\-]{7,13}\b", re.IGNORECASE), "[DOCUMENTO]"),
    ("legajo", re.compile(r"\b(?:legajo|leg\.)\s*:?\s*\w+\b", re.IGNORECASE), "[LEGAJO]"),
    (
        "persona",
        re.compile(
            rf"\b((?i:operador(?:a)?|ejecutor(?:a)?|contratista|técnico|tecnico|supervisor(?:a)?|"
            rf"responsable|firmante|reportó|reporto)\s*:?\s+)({_NOMBRE})"
        ),
        r"\1[PERSONA]",
    ),
)


@dataclass
class Resultado:
    texto: str
    tapado: dict[str, int] = field(default_factory=dict)

    @property
    def hubo_cambios(self) -> bool:
        return bool(self.tapado)


def _nombres_configurados() -> list[str]:
    return [n.strip() for n in (os.getenv("FILTRO_NOMBRES") or "").split(",") if n.strip()]


def filtrar(texto: str) -> Resultado:
    """Devuelve el texto sin datos personales y un conteo de lo tapado por categoría."""
    tapado: dict[str, int] = {}
    for categoria, patron, reemplazo in _PATRONES:
        texto, n = patron.subn(reemplazo, texto)
        if n:
            tapado[categoria] = tapado.get(categoria, 0) + n
    for nombre in _nombres_configurados():
        texto, n = re.subn(re.escape(nombre), "[PERSONA]", texto, flags=re.IGNORECASE)
        if n:
            tapado["persona"] = tapado.get("persona", 0) + n
    return Resultado(texto, tapado)
