"""
La fuente de las cabezas es la que cuadra con el pentagrama.

Se elegía por mayoría en la página: con letra cantada, las sílabas superan
en número a las cabezas y la "fuente de cabezas" acababa siendo Times. Las
cabezas de verdad caen en pasos de medio espacio sobre las líneas; las
letras, no.

Ejecutar: python pruebas/test_cabezas_fuente.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import superponer


def test_letra_cantada_no_gana_a_la_fuente_de_musica():
    bandas = [(100, 120)]
    musica = [(10 * i, 120 - 2.5 * (i % 9)) for i in range(15)]
    letra = [(7 * i, 135.7 + 0.13 * i) for i in range(40)]
    assert superponer._fuente_de_cabezas(
        {"Bravura": musica, "Times": letra}, bandas, 5.0) == "Bravura"


def test_pocos_glifos_no_deciden():
    assert superponer._fuente_de_cabezas(
        {"Bravura": [(0, 120)] * 11}, [(100, 120)], 5.0) is None


def test_glifos_lejos_de_todo_pentagrama_no_cuentan():
    lejos = [(10 * i, 400 - 2.5 * (i % 9)) for i in range(20)]
    cerca = [(10 * i, 120 - 2.5 * (i % 9)) for i in range(12)]
    assert superponer._fuente_de_cabezas(
        {"A": lejos, "B": cerca}, [(100, 120)], 5.0) == "B"


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
