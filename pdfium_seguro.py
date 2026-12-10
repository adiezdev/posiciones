"""
Único punto de entrada a pdfium (pypdfium2).

pdfium no admite llamadas simultáneas desde varios hilos, y la API los
tiene: varios trabajos a la vez (TRABAJOS_PARALELOS) y /pagina/N.png
mientras un trabajo corre. Sin candado el proceso muere con SIGSEGV o
SIGABRT y se lleva el contenedor.

La regla: ningún objeto de pdfium vive fuera de `abrir`. Liberar también es
una llamada a pdfium, así que al salir se cierra el documento, que cierra
con él sus páginas y textos, todavía con el candado cogido. Lo que sale de
aquí (imágenes PIL, cadenas, números) ya no depende de pdfium.
"""

from __future__ import annotations

import ctypes
import threading
from contextlib import contextmanager
from pathlib import Path

# Reentrante: quien ya tiene un documento abierto puede llamar a una función
# que abre otro (p. ej. `_pagina_gris`) sin bloquearse a sí mismo.
CANDADO = threading.RLock()


@contextmanager
def abrir(ruta: Path):
    """El documento, con el candado cogido mientras se use."""
    import pypdfium2 as pdfium

    with CANDADO:
        doc = pdfium.PdfDocument(str(ruta))
        try:
            yield doc
        finally:
            doc.close()


def imagen(pagina, escala: float, modo: str):
    """
    La página renderizada como imagen PIL con memoria propia. Se llama
    dentro de `abrir`. El mapa de bits se libera aquí: si se dejara al
    recolector, se liberaría en cualquier hilo y sin candado.
    """
    bitmapa = pagina.render(scale=escala)
    try:
        # `convert` copia siempre, también al mismo modo: la imagen deja de
        # apuntar al búfer de pdfium.
        return bitmapa.to_pil().convert(modo)
    finally:
        bitmapa.close()


def renderizar(ruta: Path, indice: int, escala: float, modo: str = "L"):
    """Una página del PDF como imagen PIL. IndexError si no existe."""
    with abrir(ruta) as doc:
        if not 0 <= indice < len(doc):
            raise IndexError(indice)
        return imagen(doc[indice], escala, modo)


def contar_paginas(ruta: Path) -> int:
    with abrir(ruta) as doc:
        return len(doc)


def fuente(textpage, indice: int) -> str:
    """Nombre de la fuente del carácter `indice`. Se llama dentro de `abrir`."""
    from pypdfium2 import raw

    buf = ctypes.create_string_buffer(128)
    banderas = ctypes.c_int()
    raw.FPDFText_GetFontInfo(textpage.raw, indice, buf, 128,
                             ctypes.byref(banderas))
    return buf.value.decode("latin1", "replace")
