"""
pdfium desde varios hilos a la vez no tumba el proceso.

pdfium no admite llamadas simultáneas, y la API las hace: dos trabajos en
paralelo, o un trabajo y /pagina/N.png. Sin el candado de `pdfium_seguro` el
proceso moría con SIGSEGV o SIGABRT. Como lo que se prueba es que no se
caiga, la carga corre en un proceso hijo y se mira cómo termina.

Ejecutar: python pruebas/test_pdfium_hilos.py
"""

import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

VUELTAS = 6
HILOS = 3


def _hijo(carpeta: Path) -> None:
    import partitura
    import pdfium_seguro
    import superponer as S

    pdf = carpeta / "partitura.pdf"
    musica = partitura.cargar(carpeta / "export.musicxml")

    def trabajo(i: int) -> None:
        # Lo que hace un trabajo de la vía A, con su propia copia del PDF.
        for vuelta in range(VUELTAS):
            d = carpeta / ("%d-%d" % (i, vuelta))
            d.mkdir()
            copia = d / "partitura.pdf"
            copia.write_bytes(pdf.read_bytes())
            plano = S.preparar(musica, pdf=copia)
            S.estampar(copia, d / "resultado.pdf", plano, diag=[])
            S.limpiar_cache_paginas(d)

    def revisar() -> None:
        # Lo que hace /pagina/N.png mientras tanto.
        for _ in range(VUELTAS * 10):
            pdfium_seguro.renderizar(pdf, 0, 1.5, "RGB")

    hilos = [threading.Thread(target=trabajo, args=(i,)) for i in range(HILOS)]
    hilos.append(threading.Thread(target=revisar))
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()


def sin_pdfium_fuera_del_candado() -> None:
    """Ningún módulo del producto llama a pdfium sin pasar por el candado."""
    sueltos = [p.name for p in RAIZ.glob("*.py")
               if p.name != "pdfium_seguro.py"
               and re.search(r"^\s*(import pypdfium2|from pypdfium2)",
                             p.read_text(encoding="utf-8"), re.M)]
    assert not sueltos, "usan pypdfium2 sin pasar por pdfium_seguro: %s" % sueltos


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--hijo":
        _hijo(Path(sys.argv[2]))
        return

    sin_pdfium_fuera_del_candado()

    from sintetico import Caso

    carpeta = Path(tempfile.mkdtemp(prefix="pdfium-hilos-"))
    Caso(paginas=2, sistemas=3, compases=3, cabezas_texto=True).generar(carpeta)
    r = subprocess.run([sys.executable, __file__, "--hijo", str(carpeta)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, \
        "el proceso ha muerto (código %d):\n%s" % (r.returncode, r.stderr[-2000:])
    print("ok: %d hilos con pdfium a la vez y el proceso sigue vivo" % (HILOS + 1))


if __name__ == "__main__":
    main()
