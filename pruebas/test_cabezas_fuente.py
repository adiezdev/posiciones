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


def test_letra_justo_en_la_rejilla_tampoco_gana():
    # La letra puede caer, por casualidad, a un número entero de medios
    # espacios del pentagrama: todas sus sílabas "cuadran". Pero van en una
    # sola altura; las cabezas, en muchas.
    bandas = [(100, 120), (200, 220)]
    musica = [(10 * i, 120 - 2.5 * (i % 9)) for i in range(20)]
    letra = ([(5 * i, 132.5) for i in range(150)]
             + [(5 * i, 232.5) for i in range(150)])
    assert superponer._fuente_de_cabezas(
        {"Helvetica": musica, "Times": letra}, bandas, 5.0) == "Helvetica"


def test_pocos_glifos_no_deciden():
    assert superponer._fuente_de_cabezas(
        {"Bravura": [(0, 120)] * 11}, [(100, 120)], 5.0) is None


def test_glifos_lejos_de_todo_pentagrama_no_cuentan():
    lejos = [(10 * i, 400 - 2.5 * (i % 9)) for i in range(20)]
    cerca = [(10 * i, 120 - 2.5 * (i % 9)) for i in range(12)]
    assert superponer._fuente_de_cabezas(
        {"A": lejos, "B": cerca}, [(100, 120)], 5.0) == "B"


def test_si_ninguna_cuadra_no_elige_ninguna():
    # Bandas y glifos que no casan (CropBox, giro...): elegir "la primera"
    # sería arbitrario; mejor decir que no se sabe y volver a la mayoría.
    # Siempre a cuarto de espacio de la rejilla de medio espacio.
    fuera = lambda n: [(10 * i, 121.25 + 2.5 * (i % 8)) for i in range(n)]
    assert superponer._fuente_de_cabezas(
        {"Times": fuera(20), "Bravura": fuera(40)}, [(100, 120)], 5.0) is None


def test_empate_gana_la_que_mas_glifos_tiene():
    cuadra = [(10 * i, 120 - 2.5 * (i % 9)) for i in range(12)]
    assert superponer._fuente_de_cabezas(
        {"Times": cuadra, "Bravura": cuadra + [(0, 400)] * 5},
        [(100, 120)], 5.0) == "Bravura"


def test_alfabeto_en_pagina_girada_es_el_de_las_cabezas(tmp_path):
    import json

    import pypdfium2 as pdfium
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sintetico import Caso

    rutas = Caso(paginas=1, rotate=90, letra=True,
                 cabezas_texto=True).generar(tmp_path)
    verdad = json.loads(rutas["verdad"].read_text(encoding="utf-8"))
    bandas = [(p["sup_pt"], p["inf_pt"]) for p in verdad["pentagramas"]]
    doc = pdfium.PdfDocument(str(rutas["pdf"]))
    forma = superponer._alfabeto_de_cabezas(
        doc, 0, verdad["espacio_pt"], bandas=bandas)
    # El sintético dibuja las cabezas con una "o" de Helvetica y la letra
    # en Times: la fuente de las cabezas solo aporta "o".
    assert forma == {"o"}, forma


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            if f.__code__.co_argcount:
                import tempfile
                f(Path(tempfile.mkdtemp(prefix="fuente-")))
            else:
                f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
