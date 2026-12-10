"""
La fila de números va en la primera franja libre bajo su pentagrama.

Antes iba a una fracción fija del hueco hasta el sistema siguiente (0,48,
después de subir y bajar seis veces). En una partitura apretada, o con
notas agudas, casillas de 1ª y 2ª o letra encima del sistema de abajo, esa
línea caía justo sobre ellos. Ningún número fijo vale para todos los
diseños: hay que mirar dónde hay tinta.

Ejecutar: python pruebas/test_fila_libre.py
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import superponer as S

ESP, CUERPO = 5.0, 7.0
ALTO_CIFRA = 0.72 * CUERPO


def blanca():
    a = np.full((800, 600), 255, dtype=np.uint8)
    a[300, :] = 0     # algo de tinta para que el umbral tenga dos grupos
    return a


def test_hueco_libre_pega_la_fila_al_pentagrama():
    y = S._fila_libre(blanca(), 1.0, [100, 200], inf=100, limite=200,
                      espacio=ESP, cuerpo=CUERPO)
    primera = 100 + 1.2 * ESP + ALTO_CIFRA
    assert primera <= y <= primera + 1.25, y


def test_esquiva_texto_bajo_el_pentagrama():
    a = blanca()
    a[108:118, 80:220] = 0        # una "p", una casilla... justo debajo
    y = S._fila_libre(a, 1.0, [100, 200], inf=100, limite=200,
                      espacio=ESP, cuerpo=CUERPO)
    assert y - ALTO_CIFRA >= 118, y


def test_solo_mira_las_columnas_de_sus_numeros():
    a = blanca()
    a[108:118, 300:400] = 0       # tinta, pero lejos de cualquier número
    y = S._fila_libre(a, 1.0, [100, 200], inf=100, limite=200,
                      espacio=ESP, cuerpo=CUERPO)
    assert y <= 100 + 1.2 * ESP + ALTO_CIFRA + 1.25, y


def test_una_cabeza_bajo_un_solo_numero_tambien_cuenta():
    # Cuarenta números y el trazo fino de una nota aguda del sistema de
    # abajo bajo uno de ellos: en promedio es nada, pero ese número la
    # pisaría.
    a = blanca()
    a[110:114, 200] = 0
    xs = [12.0 * k + 8 for k in range(40)]    # uno cae en x=200
    y = S._fila_libre(a, 1.0, xs, inf=100, limite=200,
                      espacio=ESP, cuerpo=CUERPO)
    assert y - ALTO_CIFRA >= 116, y


def test_solo_se_mueve_el_numero_que_choca():
    # Partitura apretada: una nota aguda del sistema de abajo sube hasta
    # justo debajo del pentagrama en x=200. Los demás números se quedan en
    # la fila; ese baja hasta pasar la nota.
    a = blanca()
    a[106:122, 196:205] = 0
    xs = [100.0, 150.0, 200.0, 250.0]
    fila = S._fila_libre(a, 1.0, xs, inf=100, limite=160,
                         espacio=ESP, cuerpo=CUERPO)
    ys = S._alturas_numeros(a, 1.0, xs, fila, inf=100, limite=160,
                            espacio=ESP, cuerpo=CUERPO)
    assert ys[0] == ys[1] == ys[3] == fila, (fila, ys)
    assert ys[2] - ALTO_CIFRA >= 122 and ys[2] <= 160 - 0.3 * ESP, ys


def test_con_adicionales_en_todo_el_hueco_huye_de_la_cabeza():
    # Una nota aguda del sistema de abajo lleva líneas adicionales hasta su
    # pentagrama: ninguna base queda limpia en esa columna, pero pisar una
    # línea fina es mucho mejor que tapar la cabeza.
    a = blanca()
    for y in range(110, 160, 5):
        a[y, 190:211] = 0         # adicionales
    a[108:114, 195:206] = 0       # la cabeza, arriba del todo
    xs = [100.0, 150.0, 200.0]
    fila = 113.0
    ys = S._alturas_numeros(a, 1.0, xs, fila, inf=100, limite=160,
                            espacio=ESP, cuerpo=CUERPO)
    assert ys[0] == ys[1] == fila, ys
    assert ys[2] - ALTO_CIFRA - 0.3 * ESP >= 114, ys


def test_sin_choques_todos_van_en_la_fila():
    xs = [100.0, 150.0]
    ys = S._alturas_numeros(blanca(), 1.0, xs, 111.04, inf=100, limite=160,
                            espacio=ESP, cuerpo=CUERPO)
    assert ys == [111.04, 111.04], ys


def test_nunca_pasa_del_pentagrama_siguiente():
    a = blanca()
    a[100:140, :] = 0             # todo con tinta
    y = S._fila_libre(a, 1.0, [100], inf=100, limite=140,
                      espacio=ESP, cuerpo=CUERPO)
    assert y <= 140 - 0.3 * ESP, y


def test_ultimo_sistema_respeta_el_borde():
    y = S._fila_libre(blanca(), 1.0, [100], inf=780, limite=800 - 2.5,
                      espacio=ESP, cuerpo=CUERPO)
    assert y <= 800 - 2.5, y


def test_hueco_minimo_va_al_medio():
    y = S._fila_libre(blanca(), 1.0, [100], inf=100, limite=106,
                      espacio=ESP, cuerpo=CUERPO)
    assert y == 103.0, y


def test_tope_en_la_mitad_del_hueco():
    # Con matices, reguladores y casillas bajo el pentagrama, la fila bajaba
    # hasta rozar el sistema siguiente y parecía suya (Mediterrània, real).
    assert S._tope_fila(inf=100, siguiente=180, huecos=[80], borde=800,
                        espacio=ESP) == 140


def test_tope_del_ultimo_sistema_con_el_hueco_de_la_pagina():
    # Sin pentagrama debajo, el tope no es el borde de la hoja: los números
    # acababan bajo el pie de página.
    assert S._tope_fila(inf=500, siguiente=None, huecos=[80, 90, 80],
                        borde=800, espacio=ESP) == 540


def test_tope_del_ultimo_sistema_respeta_el_borde():
    assert S._tope_fila(inf=780, siguiente=None, huecos=[80], borde=800,
                        espacio=ESP) == 800 - 0.5 * ESP


def test_tope_de_un_sistema_solo_en_la_pagina():
    assert S._tope_fila(inf=100, siguiente=None, huecos=[], borde=800,
                        espacio=ESP) == 100 + 8 * ESP


def test_con_el_tope_la_fila_no_baja_a_la_mitad_de_abajo():
    a = blanca()
    a[106:140, 95:105] = 0        # un matiz largo bajo el primer número
    tope = S._tope_fila(inf=100, siguiente=180, huecos=[80], borde=800,
                        espacio=ESP)
    xs = [100.0, 150.0, 200.0]
    fila = S._fila_libre(a, 1.0, xs, 100, tope, ESP, CUERPO)
    ys = S._alturas_numeros(a, 1.0, xs, fila, 100, tope, ESP, CUERPO)
    assert max(ys) <= 140, ys
    assert ys[1] == ys[2] == fila < 120, ys


def test_un_numero_tapado_puede_pasar_del_tope_si_no_cabe():
    # Una nota aguda del sistema de abajo ocupa toda la mitad de arriba en
    # su columna: mejor bajar ese número suelto que taparle la cabeza.
    a = blanca()
    a[104:142, 196:205] = 0
    xs = [100.0, 150.0, 200.0]
    fila = S._fila_libre(a, 1.0, xs, 100, 140, ESP, CUERPO)
    ys = S._alturas_numeros(a, 1.0, xs, fila, 100, 140, ESP, CUERPO,
                            limite_duro=180, cabezas=[(200.0, 120.0)])
    assert ys[0] == ys[1] == fila <= 140, ys
    assert ys[2] - ALTO_CIFRA - 0.3 * ESP >= 142 and ys[2] <= 180, ys


def test_sin_sitio_libre_busca_la_menor_tinta_tambien_pasado_el_tope():
    # Nota aguda con adicionales hasta su pentagrama y la cabeza justo en
    # la zona del tope: en ninguna base queda limpio, pero bajo la cabeza
    # solo hay líneas finas.
    a = blanca()
    for y in range(110, 160, 5):
        a[y, 190:211] = 0
    a[108:126, 195:206] = 0       # la cabeza (y su plica) ocupa el tope
    xs = [100.0, 150.0, 200.0]
    fila = S._fila_libre(a, 1.0, xs, 100, 125, ESP, CUERPO)
    ys = S._alturas_numeros(a, 1.0, xs, fila, 100, 125, ESP, CUERPO,
                            limite_duro=160, cabezas=[(200.0, 111.0)])
    assert ys[0] == ys[1] == fila, ys
    assert ys[2] - ALTO_CIFRA >= 126, ys     # no toca la cabeza


def test_un_matiz_o_una_casilla_no_hacen_bajar_el_numero_del_tope():
    # Mediterrània: una "p", un "mf" o la casilla "C" del sistema de abajo
    # tapaban un número, y ese número se iba junto al pentagrama siguiente,
    # donde parecía de otro sistema. Solo una cabeza de nota lo justifica.
    a = blanca()
    a[104:142, 194:207] = 0       # la casilla, en toda la mitad de arriba
    xs = [100.0, 150.0, 200.0]
    fila = S._fila_libre(a, 1.0, xs, 100, 140, ESP, CUERPO)
    ys = S._alturas_numeros(a, 1.0, xs, fila, 100, 140, ESP, CUERPO,
                            limite_duro=180, cabezas=[(150.0, 300.0)])
    assert ys[2] <= 140, ys


def test_sin_lineas_finas_borra_reguladores_y_deja_letras():
    a = blanca()
    a[200, 50:150] = 0                    # regulador: línea de 1 px
    for k in range(100):                  # regulador inclinado
        a[240 + k // 10, 50 + k] = 0
    a[400:410, 50:56] = 0                 # trazo grueso de una "f"
    a[450:480, 80] = 0                    # plica
    b = S._sin_lineas_finas(a)
    assert (b[200, 50:150] == 255).all() and (b[240:250, 50:150] == 255).all()
    assert (b[400:410, 50:56] == 0).all() and (b[450:480, 80] == 0).all()
    assert a[200, 60] == 0, "no toca el original (es de la caché)"


def test_numero_tapado_por_un_matiz_sube_entre_pentagrama_y_matiz():
    # Mediterrània: una "p" justo bajo la nota, desde poco debajo del
    # pentagrama hasta el tope. Ese número sube por encima de la "p".
    a = blanca()
    a[110:140, 194:207] = 0
    xs = [100.0, 150.0, 200.0]
    fila = S._fila_libre(a, 1.0, xs, 100, 140, ESP, CUERPO)
    ys = S._alturas_numeros(a, 1.0, xs, fila, 100, 140, ESP, CUERPO)
    assert ys[0] == ys[1] == fila, ys
    assert 100 + 0.5 * ESP <= ys[2] - ALTO_CIFRA and ys[2] < 110, ys


def test_una_linea_fina_se_pisa_antes_que_una_letra():
    # Toda la columna con tinta, salvo una zona cruzada solo por la línea
    # de un regulador: ahí va el número, no encima de la letra.
    a = blanca()
    a[104:140, 194:207] = 0
    a[120:136, 194:207] = 255
    a[127, 150:260] = 0
    xs = [100.0, 150.0, 200.0]
    ys = S._alturas_numeros(a, 1.0, xs, 113.0, 100, 140, ESP, CUERPO,
                            solida=S._sin_lineas_finas(a))
    assert 120 <= ys[2] - ALTO_CIFRA and ys[2] <= 136, ys


def test_un_matiz_alto_aparta_el_numero_de_lado():
    # La "f" cursiva de Mediterrània baja desde el pentagrama hasta el tope
    # justo a la izquierda de la nota: el número se corre un poco a la
    # derecha, como haría un copista.
    a = blanca()
    a[100:140, 192:200] = 0
    xs, ys = [150.0, 200.0, 260.0], [113.0, 113.0, 113.0]
    dx = S._desvios_x(a, 1.0, xs, ys, ESP, CUERPO)
    assert dx[0] == dx[2] == 0.0, dx
    assert 0 < dx[1] <= 0.75 * ESP, dx


def test_al_apartarse_no_se_echa_encima_del_vecino():
    a = blanca()
    a[100:140, 203:215] = 0       # el matiz a la derecha de la nota
    solo = S._desvios_x(a, 1.0, [203.0], [113.0], ESP, CUERPO)
    assert solo[0] < 0, solo      # sin vecino, se corre a la izquierda
    # Con un vecino justo a la izquierda no hay sitio sin pegarse a él.
    dx = S._desvios_x(a, 1.0, [197.0, 203.0], [113.0, 113.0], ESP, CUERPO)
    assert dx == [0.0, 0.0], dx


def test_una_pagina_se_renderiza_una_vez(monkeypatch, tmp_path):
    import pypdfium2 as pdfium

    import partitura
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sintetico import Caso

    rutas = Caso(paginas=1).generar(tmp_path)
    rutas["omr"].unlink()          # sin .omr: la vía que más mira la imagen
    S.limpiar_cache_paginas()
    llamadas = []
    original = pdfium.PdfPage.render

    def contando(self, *a, **k):
        llamadas.append(1)
        return original(self, *a, **k)

    monkeypatch.setattr(pdfium.PdfPage, "render", contando)
    plano = S.preparar(partitura.cargar(rutas["musicxml"]), pdf=rutas["pdf"])
    S.estampar(rutas["pdf"], tmp_path / "s.pdf", plano)
    assert len(llamadas) == 1, len(llamadas)


def test_limpiar_cache_suelta_las_paginas(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sintetico import Caso

    rutas = Caso(paginas=1).generar(tmp_path)
    S._pagina_gris(rutas["pdf"], 0)
    S.detectar_todos_pentagramas(rutas["pdf"], 0, 842.0)
    S.limpiar_cache_paginas()
    assert not S._CACHE_GRIS and not S._CACHE_PENT


def test_limpiar_un_trabajo_no_toca_el_de_al_lado(tmp_path):
    # La API corre dos trabajos a la vez: el que acaba no puede vaciarle la
    # caché al otro a mitad de página.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sintetico import Caso

    S.limpiar_cache_paginas()
    a = Caso(paginas=1).generar(tmp_path / "a")["pdf"]
    b = Caso(paginas=1).generar(tmp_path / "b")["pdf"]
    for pdf in (a, b):
        S.detectar_todos_pentagramas(pdf, 0, 842.0)
    S.limpiar_cache_paginas(tmp_path / "a")
    quedan = {k[0] for k in S._CACHE_GRIS} | {k[1] for k in S._CACHE_PENT}
    assert quedan == {str(b)}, quedan


def test_la_cache_de_pentagramas_no_guarda_imagenes(tmp_path):
    # Las imágenes solo viven en _CACHE_GRIS, que tiene tope; si se colaran
    # en _CACHE_PENT, un libro de 200 páginas se las quedaría todas.
    import numpy as np
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sintetico import Caso

    S.limpiar_cache_paginas()
    pdf = Caso(paginas=1).generar(tmp_path)["pdf"]
    S.detectar_todos_pentagramas(pdf, 0, 842.0)
    S.detectar_pentagramas(pdf, 0, 842.0)
    for v in S._CACHE_PENT.values():
        assert not any(isinstance(e, np.ndarray)
                       for e in (v if isinstance(v, tuple) else ())), type(v)


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            if f.__code__.co_argcount:
                continue      # necesitan pytest (monkeypatch, tmp_path)
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
