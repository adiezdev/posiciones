"""
El criterio por defecto no saca la vara a 5ª, 6ª o 7ª si la nota tiene una
posición corta.

1578: en semicorcheas entre el Lab (3ª) y el Sol (4ª), el criterio
equilibrado ponía el Sib en 5ª para mover menos la vara. Quien toca lee
ese Sib en 1ª, y un 5 ahí se lee como un error.

Ejecutar: python pruebas/test_criterio.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from posiciones import CRITERIO_POR_DEFECTO, CRITERIOS, Nota, elegir_posiciones

LAB3, SIB3, SOL3, SOLB3 = 56, 58, 55, 54


def _elegir(midis, criterio=CRITERIO_POR_DEFECTO):
    reglas = CRITERIOS[criterio]
    notas = [Nota(midi=m, offset=0.25 * i, duracion=0.25)
             for i, m in enumerate(midis)]
    return [p.numero for p in elegir_posiciones(
        notas, False, reglas["preferir_cercanas"], reglas["peso"])]


def test_sib_rapido_entre_lab_y_sol_va_en_primera():
    pos = _elegir([LAB3, SIB3, SOL3, SIB3, LAB3, SIB3, SOL3])
    assert pos[1] == pos[3] == pos[5] == 1, pos


def test_nota_que_solo_tiene_quinta_sigue_en_quinta():
    assert _elegir([SOLB3]) == [5]


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
