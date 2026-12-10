"""
Pasa todas las pruebas que no necesitan Audiveris ni PDFs de verdad.

    python pruebas/correr.py                      # contra la base guardada
    python pruebas/correr.py --actualizar-base    # tras una mejora medida

Lo segundo solo se hace a conciencia: la base es el contrato de que el
estampado no ha empeorado. Si la actualizas sin mirar, deja de servir.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
BASE = Path(__file__).resolve().parent / "base.json"


def paso(titulo: str, cmd: list) -> bool:
    print("\n=== %s ===" % titulo)
    r = subprocess.run([sys.executable] + cmd, cwd=str(RAIZ))
    return r.returncode == 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--actualizar-base", action="store_true")
    args = ap.parse_args()

    fallos = []

    if not paso("criterio por defecto: el Sib en 1ª, no en 5ª",
                ["pruebas/test_criterio.py"]):
        fallos.append("test_criterio")

    if not paso("veto de falsos positivos en _fantasmas",
                ["pruebas/test_fantasmas.py"]):
        fallos.append("test_fantasmas")

    if not paso("confianza: nada se descarta, lo dudoso se marca",
                ["pruebas/test_confianza.py"]):
        fallos.append("test_confianza")

    if not paso("la cola sobrevive a un reinicio",
                ["pruebas/test_trabajos.py"]):
        fallos.append("test_trabajos")

    if not paso("el JavaScript de las páginas",
                ["pruebas/test_estaticos.py"]):
        fallos.append("test_estaticos")

    if not paso("cancelar mata lo que esté corriendo",
                ["pruebas/test_cancelar.py"]):
        fallos.append("test_cancelar")

    if not paso("enderezar escaneos torcidos",
                ["pruebas/test_normalizar.py"]):
        fallos.append("test_normalizar")

    if not paso("la altura de los números también se mide",
                ["pruebas/test_altura.py"]):
        fallos.append("test_altura")

    if not paso("sistemas y pentagramas se emparejan por posición",
                ["pruebas/test_emparejar.py"]):
        fallos.append("test_emparejar")

    if not paso("la fila de números busca su franja libre",
                ["pruebas/test_fila_libre.py"]):
        fallos.append("test_fila_libre")

    if not paso("la fuente de las cabezas cuadra con el pentagrama",
                ["pruebas/test_cabezas_fuente.py"]):
        fallos.append("test_cabezas_fuente")

    if not paso("los compases cortos rescatan la nota que falta",
                ["pruebas/test_rescate_corto.py"]):
        fallos.append("test_rescate_corto")

    if not paso("el reconocimiento de un trabajo se puede descargar",
                ["pruebas/test_reconocimiento.py"]):
        fallos.append("test_reconocimiento")

    if not paso("repaso a mano: corregir no mueve lo demás",
                ["pruebas/test_revision.py"]):
        fallos.append("test_revision")

    if not paso("el PDF subido no pisa los archivos de trabajo",
                ["pruebas/test_subida.py"]):
        fallos.append("test_subida")

    if not paso("pdfium desde varios hilos no tumba el proceso",
                ["pruebas/test_pdfium_hilos.py"]):
        fallos.append("test_pdfium_hilos")

    if args.actualizar_base:
        if not paso("midiendo y guardando la nueva base",
                    ["metricas.py", "--sinteticos", "--json", str(BASE)]):
            fallos.append("metricas")
        else:
            print("\nbase actualizada en %s — revísala antes de commitear" % BASE)
    else:
        cmd = ["metricas.py", "--sinteticos"]
        if BASE.exists():
            cmd += ["--base", str(BASE)]
        else:
            print("(no hay %s todavía: solo se mide, no se compara)" % BASE.name)
        if not paso("batería sintética", cmd):
            fallos.append("metricas")

    print()
    if fallos:
        print("FALLAN: %s" % ", ".join(fallos))
        raise SystemExit(1)
    print("todo en orden")


if __name__ == "__main__":
    main()
