"""
La altura de los números también se mide.

Hasta ahora la batería solo miraba la x: un número estampado bajo el
pentagrama equivocado, o encima de las notas del sistema de abajo, contaba
como acierto. En los PDF de verdad era justo lo que fallaba.

Ejecutar: python pruebas/test_altura.py
"""

import json
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import depurar
import superponer as S
from sintetico import Caso

ESP = 5.0


def _verdad() -> dict:
    pent = [{"pagina": 0, "sistema": 0, "sup_pt": 100.0, "inf_pt": 120.0,
             "izq_pt": 40.0, "der_pt": 500.0},
            {"pagina": 0, "sistema": 1, "sup_pt": 160.0, "inf_pt": 180.0,
             "izq_pt": 40.0, "der_pt": 500.0}]
    return {"espacio_pt": ESP, "pentagramas": pent, "pentagramas_ajenos": [],
            "alto_pt": 842.0,
            "notas": [{"pagina": 0, "sistema": 0, "x_pt": 100.0,
                       "y_pt": 110.0, "midi_sonante": None}]}


def _analisis(y: float) -> dict:
    return {"paginas": [{"pagina": 0, "notas": [
        {"estado": "puesta", "sistema": 0, "x": 100.0, "y": y,
         "texto": "1", "cuerpo": 7.0}]}]}


def test_comparar_detecta_numero_bajo_otro_pentagrama():
    r = depurar.comparar(_analisis(y=160.0 + 2.0), _verdad())
    assert r["fila_ok"] == 0 and r["tasa_fila"] == 0.0, r


def test_comparar_acepta_numero_bajo_su_pentagrama():
    r = depurar.comparar(_analisis(y=120.0 + 2.5 * ESP), _verdad())
    assert r["fila_ok"] == 1 and r["tasa_fila"] == 1.0, r


def test_comparar_rechaza_numero_en_la_mitad_de_abajo_del_hueco():
    # Debajo de su pentagrama y sin pisar nada, pero más cerca del sistema
    # siguiente que del suyo: quien lee lo atribuye al de abajo.
    r = depurar.comparar(_analisis(y=152.0), _verdad())
    assert r["fila_ok"] == 0, r


def test_comparar_acepta_un_numero_suelto_abajo_si_la_fila_va_arriba():
    v = _verdad()
    an = {"paginas": [{"pagina": 0, "notas": [
        {"estado": "puesta", "sistema": 0, "x": 100.0 + 20 * k, "y": y,
         "texto": "1", "cuerpo": 7.0}
        for k, y in enumerate([132.0, 132.0, 152.0, 132.0])]}]}
    r = depurar.comparar(an, v)
    assert r["fila_ok"] == 4, r


def test_comparar_rechaza_numero_que_pisa_una_cabeza():
    v = _verdad()
    # Una nota aguda del sistema 1 metida en el hueco, justo donde va el número.
    v["notas"].append({"pagina": 0, "sistema": 1, "x_pt": 100.0,
                       "y_pt": 132.0, "midi_sonante": None})
    r = depurar.comparar(_analisis(y=134.0), v)
    assert r["fila_ok"] == 0, r


def test_pentagrama_extra_no_esta_en_el_musicxml():
    carpeta = Path(tempfile.mkdtemp(prefix="altura-"))
    rutas = Caso(paginas=1, sistemas=4, pentagrama_extra=1).generar(carpeta)
    raiz = ET.parse(rutas["musicxml"]).getroot()
    nuevos = sum(1 for p in raiz.iter("print") if p.get("new-system") == "yes")
    assert nuevos + 1 == 4, "el MusicXML debe tener 4 sistemas, tiene %d" % (nuevos + 1)
    verdad = json.loads(rutas["verdad"].read_text(encoding="utf-8"))
    assert len(verdad["pentagramas"]) == 4
    assert len(verdad["pentagramas_ajenos"]) == 1
    alto = verdad["alto_pt"]
    assert len(S.detectar_pentagramas(rutas["pdf"], 0, alto, esperados=5)) == 5


def test_escala_declarada_cambia_solo_el_musicxml():
    carpeta = Path(tempfile.mkdtemp(prefix="altura-"))
    bien = Caso(paginas=1).generar(carpeta / "a")
    mal = Caso(paginas=1, escala_declarada=1.08).generar(carpeta / "b")
    d = lambda r: float(ET.parse(r["musicxml"]).getroot().findtext(
        ".//system-layout/system-distance"))
    assert abs(d(mal) / d(bien) - 1.08) < 1e-3
    from pypdf import PdfReader
    dibujo = lambda r: PdfReader(str(r["pdf"])).pages[0].get_contents().get_data()
    assert dibujo(bien) == dibujo(mal), "el PDF no debe cambiar"


def test_agudas_y_letra_y_silencios_se_fabrican():
    carpeta = Path(tempfile.mkdtemp(prefix="altura-"))
    c = Caso(paginas=1, sistemas=4, agudas=True, letra=True,
             sin_notas_sistema=2)
    c.generar(carpeta)
    pent0 = c.pentagramas[0]
    assert min(n["y_pt"] for n in c.notas) < pent0["sup_pt"] - 3.0 * \
        (pent0["inf_pt"] - pent0["sup_pt"]) / 4.0, "no hay notas agudas"
    assert not [n for n in c.notas if n["sistema"] == 2], "el sistema 2 debe ir de silencios"
    import pypdfium2 as pdfium
    texto = pdfium.PdfDocument(str(carpeta / "partitura.pdf"))[0] \
        .get_textpage().get_text_bounded()
    assert "la ca sa" in texto


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
