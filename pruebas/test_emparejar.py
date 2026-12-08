"""
Sistemas del MusicXML contra pentagramas del PDF, por posición.

Antes solo se usaban los pentagramas medidos si había exactamente tantos
como sistemas. En cuanto Audiveris se saltaba uno (el de la entrada, uno de
espera...) la página caía a la escala que declara Audiveris, que se desvía
hasta un 10 %, y los números acababan sobre el sistema de abajo.

Ejecutar: python pruebas/test_emparejar.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import superponer as S


def pent(sups):
    return [(float(s), float(s) + 16.0, 50.0, 550.0) for s in sups]


def test_sobra_un_pentagrama_en_medio():
    hallados = pent([100, 160, 220, 280, 340])
    pred = [v * 1.07 for v in (100, 160, 280, 340)]
    asign, a, b = S._emparejar_sistemas(pred, hallados)
    assert asign == [0, 1, 3, 4], asign


def test_falta_un_pentagrama():
    asign, _, _ = S._emparejar_sistemas([100, 160, 220, 280],
                                        pent([100, 160, 280]))
    assert asign == [0, 1, None, 2], asign


def test_sin_pentagramas_devuelve_none():
    assert S._emparejar_sistemas([100, 160], []) is None


def test_sistema_de_silencios_cuenta():
    asign, _, _ = S._emparejar_sistemas([100, 160, 220], pent([100, 160, 220]))
    assert asign == [0, 1, 2], asign


def test_escala_disparatada_no_empareja():
    # Todos los predichos apretados en 40 pt contra una página entera: no es
    # un error de escala de Audiveris, es que no se parecen en nada.
    assert S._emparejar_sistemas([100, 110, 120, 130],
                                 pent([100, 300, 500, 700])) is None


def test_recta_devuelta_lleva_los_predichos_a_lo_hallado():
    pred = [v * 1.07 + 3 for v in (100, 160, 220, 280)]
    asign, a, b = S._emparejar_sistemas(pred, pent([100, 160, 220, 280]))
    assert abs(a * pred[2] + b - 220) < 0.5, (a, b)


def test_la_recta_se_afina_con_todas_las_parejas():
    # Con ruido, las dos anclas no dan la mejor recta: la de mínimos
    # cuadrados sobre todas las parejas sí.
    pred = [100.0, 160.0, 220.0, 280.0, 340.0]
    hall = pent([101.5, 160.0, 218.5, 280.0, 341.5])
    asign, a, b = S._emparejar_sistemas(pred, hall)
    n = len(pred)
    mx, my = sum(pred) / n, sum(h[0] for h in hall) / n
    pend = (sum((x - mx) * (h[0] - my) for x, h in zip(pred, hall))
            / sum((x - mx) ** 2 for x in pred))
    assert abs(a - pend) < 1e-6 and abs(b - (my - pend * mx)) < 1e-6, (a, b)


def test_las_notas_deciden_cuando_la_posicion_no_basta():
    # Audiveris declara los sistemas seguidos, sin hueco para el que se
    # saltó: por posición, 0-1-2-3 y 0-1-3-4 encajan casi igual de bien.
    hallados = pent([100, 160, 220, 280, 340])
    pred = [100, 160, 220, 280]
    # Las notas del sistema 2 están dibujadas en el pentagrama 3, y las del
    # 3 en el 4: el pentagrama 2 es el que Audiveris no leyó.
    afinidad = [[1, 0, 0, 0, 0],
                [0, 1, 0, 0, 0],
                [0, 0, 0.1, 1, 0],
                [0, 0, 0, 0.1, 1]]
    asign, _, _ = S._emparejar_sistemas(pred, hallados, afinidad)
    assert asign == [0, 1, 3, 4], asign


def test_afinidad_cuenta_notas_con_cabeza_debajo():
    marcas = [[100.0, 150.0, 200.0], []]
    cabezas = [[101.0, 149.0, 260.0], [100.0]]
    af = S._afinidad(marcas, cabezas, espacio=4.0)
    assert abs(af[0][0] - 2 / 3) < 1e-9 and abs(af[0][1] - 1 / 3) < 1e-9, af
    assert af[1] == [0.0, 0.0], "un sistema sin notas no opina"


def test_pagina_sin_pentagramas_no_revienta_y_no_empareja():
    assert S._pentagramas_emparejados([], [0, 1], {0: 100.0, 1: 200.0}, 1.0) == []
    assert S._pentagramas_emparejados(pent([100]), [0, 1],
                                      {0: 100.0, 1: 200.0}, 1.0) == []


def test_omr_mal_escalado_se_rechaza():
    img = pent([74, 132, 189, 247])
    omr = pent([v * 1.064 + 5 for v in [74, 132, 189, 247]])
    assert S._pentagramas_fiables(omr, img, 596, 842, 4.2) is None


def test_omr_bueno_se_acepta():
    img = pent([74, 132, 189, 247])
    assert S._pentagramas_fiables(img, img, 596, 842, 4.2) == img


def test_omr_con_un_pentagrama_de_menos_se_acepta_si_cuadra():
    # Audiveris se saltó el segundo: lo que sí trae está donde debe.
    img = pent([74, 132, 189, 247])
    omr = pent([74, 189, 247])
    assert S._pentagramas_fiables(omr, img, 596, 842, 4.2) == omr


def test_omr_mal_escalado_con_un_solo_pentagrama_se_rechaza():
    # Última página de una particella: un sistema. Con dos no hay recta que
    # ajustar, pero sí se ve que no está donde dice la imagen.
    img = pent([74])
    omr = pent([74 * 1.064 + 5])
    assert S._pentagramas_fiables(omr, img, 596, 842, 4.2) is None


def test_omr_bueno_con_un_solo_pentagrama_se_acepta():
    img = pent([74, 132])
    assert S._pentagramas_fiables(pent([132.5]), img, 596, 842, 4.2) is not None


def test_sin_imagen_se_fia_del_omr():
    omr = pent([74, 132])
    assert S._pentagramas_fiables(omr, [], 596, 842, 4.2) == omr


def test_detectar_todos_encuentra_tambien_el_que_no_esta_en_el_musicxml():
    import json
    import tempfile
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sintetico import Caso
    carpeta = Path(tempfile.mkdtemp(prefix="emparejar-"))
    rutas = Caso(paginas=1, sistemas=6, pentagrama_extra=2,
                 agudas=True).generar(carpeta)
    verdad = json.loads(rutas["verdad"].read_text(encoding="utf-8"))
    esperados = sorted(p["sup_pt"] for p in
                       verdad["pentagramas"] + verdad["pentagramas_ajenos"])
    todos = S.detectar_todos_pentagramas(rutas["pdf"], 0, verdad["alto_pt"])
    assert len(todos) == 7, [round(t[0]) for t in todos]
    esp = verdad["espacio_pt"]
    assert all(abs(t[0] - e) < 0.5 * esp for t, e in zip(todos, esperados))


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
