"""
Estampa los números de posición sobre el PDF original, sin redibujar la música.

Es la alternativa a re-grabar la partitura. Ventaja grande: tu PDF sigue
siendo tu PDF, con su maquetación, su tipografía y sus saltos de línea, y es
imposible que se altere una nota porque nunca se vuelve a dibujar nada.

Para saber dónde va cada número hacen falta las coordenadas de cada cabeza de
nota. Audiveris las exporta en el MusicXML como atributos `default-x` de las
notas, junto con los anchos de compás y la disposición de páginas y sistemas.
Reconstruimos la posición absoluta a partir de todo eso.

Si el MusicXML no trae esas coordenadas, `preparar` devuelve None y quien
llama debe recurrir al método de siempre.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

import bisect
import threading
from collections import Counter, OrderedDict

import pdfium_seguro
from posiciones import Nota, elegir_posiciones

# Un pentagrama de cinco líneas mide cuatro espacios, y un espacio son diez
# décimos. Esta es la unidad en la que MusicXML mide todo.
ALTO_PENTAGRAMA = 40.0

# Dónde caen los números dentro del hueco que queda entre un pentagrama y el
# siguiente. No puede ser una distancia fija: en una partitura apretada los
# sistemas van a 60 décimos y en una espaciada a 200. Los ponemos en la parte
# baja del hueco, lejos de los matices y los reguladores, que viven pegados al
# pentagrama, pero sin llegar a tocar el sistema de abajo.
FRACCION_HUECO = 0.50
SEPARACION_MIN = 18.0
SEPARACION_MAX = 90.0
HUECO_POR_DEFECTO = 60.0

# Una cabeza de nota mide algo más de un espacio de ancho. `default-x` apunta
# a su borde izquierdo, así que desplazamos para centrar el número debajo.
MEDIA_CABEZA = 6.5

PASOS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
LETRAS = "CDEFGAB"

# Cómo se reconoce una cabeza de nota entre los glifos de texto del PDF:
# por su tamaño, sin mirar el nombre de la fuente.
#
# El techo de alto estaba en 1,35 espacios y dejaba fuera las redondas. En
# una partitura de Capella (fuente Anastasia) la cabeza negra y la blanca
# miden 1,18 espacios de alto, pero la redonda mide 1,62: se quedaba sin
# reconocer, y su número no se podía comprobar ni reajustar contra la
# cabeza. En "¡A la Gloria!" eran exactamente las seis redondas de la
# partitura las seis cifras que salían sin confirmar.
#
# El suelo de proporción baja de 0,60 a 0,50 por lo mismo: la redonda de
# Anastasia tiene una caja de 0,61 y pasaba por los pelos.
CABEZA_ALTO_MIN = 0.72      # en espacios de pentagrama
CABEZA_ALTO_MAX = 1.75
CABEZA_RAZON_MIN = 0.50     # ancho / alto de la caja del glifo
CABEZA_RAZON_MAX = 1.90

# Nota de referencia de cada clave y en qué línea se apoya, contando la de
# abajo como la 1. El índice es diatónico: octava * 7 + grado, con Do = 0.
#   sol en 2ª -> Sol4 ; fa en 4ª -> Fa3 ; do en 4ª (tenor) -> Do4
REFERENCIA_CLAVE = {"G": (4 * 7 + 4, 2), "F": (3 * 7 + 3, 4), "C": (4 * 7 + 0, 3)}
CLAVE_POR_DEFECTO = ("F", 4, 0)     # signo, línea, cambio de octava

# Cómo se lee la particella. Audiveris no puede saberlo: lee la altura
# escrita y punto. Pero una parte de "Trombón 1º en Sib" en clave de sol
# suena una novena mayor más grave de lo que se ve, y sin esto TODOS los
# números salen mal sin que nada avise, porque las alturas escritas caen
# dentro del registro y el validador no protesta.
LECTURAS = {
    "auto": None,          # deducir de la clave
    "do-fa": 0,            # lo normal: clave de fa, suena lo escrito
    "do-sol": 0,           # clave de sol, en Do
    "sib-sol": -14,        # clave de sol, en Sib: novena mayor abajo
    "octava-baja": -12,    # escrita una octava por encima de lo que suena
}


# Hasta qué punto nos fiamos de un número. No se descarta nada por tener
# poca confianza: se estampa más claro, para que al leer la partitura se vea
# de un vistazo qué conviene repasar. Un número que falta no se nota; uno
# gris sí.
CONFIANZA_X_ESTIMADA = 0.75    # la coordenada la hemos deducido nosotros
CONFIANZA_FANTASMA = 0.50      # la nota no está en el MusicXML
FACTOR_SIN_MEDIR = 0.80        # la página no tiene pentagramas fiables
FACTOR_SIN_CABEZA = 0.85       # no hay cabeza dibujada que lo confirme
CONFIANZA_DUDOSA = 0.70        # por debajo de esto se cuenta como "a repasar"


@dataclass
class Marca:
    """Un número listo para estampar, en décimos desde la esquina superior."""
    pagina: int
    x: float
    y: float
    texto: str
    sistema: int = 0
    estimada: bool = False   # la nota la hemos leído del PDF, no del OMR
    confianza: float = 1.0


@dataclass
class Plano:
    marcas: List[Marca]
    ancho_pagina: float          # en décimos
    alto_pagina: float           # en décimos
    mm_por_decimo: float
    espacio_decimos: float = 10.0
    sin_coordenada: int = 0
    total: int = 0
    modo_x: str = "medida"       # respecto a qué mide Audiveris el default-x
    acierto: float = 0.0         # fracción de números que caen dentro de la caja
    tramos: Optional[Dict[int, Tuple[float, float]]] = None  # x inicio/fin por sistema
    # Qué sistemas hay en cada página, en orden, INCLUIDOS los que no llevan
    # ninguna nota. Sin esto, un sistema de silencios desplaza todo lo demás
    # un pentagrama al emparejar.
    sistemas_pagina: Optional[Dict[int, List[int]]] = None
    rellenadas: int = 0          # notas que solo existen en el PDF, no en el OMR
    sin_x: int = 0               # notas descartadas por no tener x reconstruible
    # Pentagramas que Audiveris ya había medido, en puntos y por página.
    # Cuando están, evitan el peor acantilado que tiene esto: que la
    # detección por imagen no acierte el número de sistemas de una página.
    pentagramas_omr: Optional[Dict[int, List[Tuple[float, float, float, float]]]] = None
    # Centros de las cabezas que vio Audiveris, en puntos y por página.
    cabezas_omr: Optional[Dict[int, List[Tuple[float, float]]]] = None
    # Línea de arriba de cada sistema según Audiveris, en décimos. Con esto
    # se empareja cada sistema con su pentagrama del PDF por posición.
    y_sistemas: Optional[Dict[int, float]] = None


# --- lectura del MusicXML ---------------------------------------------------

def _f(texto: Optional[str], defecto: float = 0.0) -> float:
    try:
        return float(texto)
    except (TypeError, ValueError):
        return defecto


def _clave(elemento: Optional[ET.Element]) -> Optional[Tuple[str, int, int]]:
    """(signo, línea, cambio de octava) de un <clef>."""
    if elemento is None:
        return None
    signo = (elemento.findtext("sign") or "").strip().upper()
    if signo not in REFERENCIA_CLAVE:
        return None
    _, linea_defecto = REFERENCIA_CLAVE[signo]
    linea = int(_f(elemento.findtext("line"), linea_defecto))
    octava = int(_f(elemento.findtext("clef-octave-change"), 0))
    return signo, linea, octava


def _transposicion_declarada(elemento: Optional[ET.Element]) -> Optional[int]:
    """Semitonos del <transpose> de un <attributes>, si lo trae."""
    if elemento is None:
        return None
    t = elemento.find("transpose")
    if t is None:
        return None
    return int(_f(t.findtext("chromatic"), 0)
               + 12 * _f(t.findtext("octave-change"), 0))


def _lectura_automatica(raiz: ET.Element) -> int:
    """
    Cuántos semitonos hay que bajar lo escrito para saber lo que suena.

    Sin `<transpose>` en el archivo —y Audiveris nunca lo pone, porque no
    tiene forma de saberlo— lo único que queda es la clave. Una particella
    de trombón en clave de sol es, en la práctica, una parte en Sib: así se
    escriben las de banda. En clave de fa o de do se lee lo que suena.
    """
    for clef in raiz.iter("clef"):
        c = _clave(clef)
        if c and c[0] == "G":
            return LECTURAS["sib-sol"]
    return 0


def _midi_de_grado(idx: int, fifths: int = 0) -> Optional[int]:
    """MIDI de un grado diatónico absoluto, aplicándole la armadura."""
    octava, paso = divmod(idx, 7)
    letra = LETRAS[paso]
    midi = ((octava + 1) * 12 + PASOS[letra]
            + _alteracion_armadura(letra, fifths))
    return midi if 0 <= midi <= 127 else None


def _grado_linea_inferior(clave: Tuple[str, int, int]) -> int:
    """Grado diatónico que cae sobre la línea de abajo del pentagrama."""
    signo, linea, octava = clave
    referencia, _ = REFERENCIA_CLAVE.get(signo, REFERENCIA_CLAVE["F"])
    return referencia - 2 * (linea - 1) + 7 * octava


def _midi(nota: ET.Element) -> Optional[int]:
    p = nota.find("pitch")
    if p is None:
        return None
    paso = PASOS.get((p.findtext("step") or "").strip().upper())
    if paso is None:
        return None
    octava = _f(p.findtext("octave"), -99)
    if octava < -50:
        return None
    return int((octava + 1) * 12 + paso + _f(p.findtext("alter")))


def _margenes(page_layout: Optional[ET.Element]) -> Optional[Tuple[float, float]]:
    """Margen izquierdo y superior en décimos."""
    if page_layout is None:
        return None
    for m in page_layout.findall("page-margins"):
        if m.get("type") in (None, "both", "odd"):
            return _f(m.findtext("left-margin")), _f(m.findtext("top-margin"))
    return None


def _referencias(registros: List[dict], margen_izq: float,
                 ancho_pagina: float) -> Tuple[str, float]:
    """
    Averigua respecto a qué mide el exportador la coordenada `default-x`.

    La norma dice que es relativa al inicio del compás, pero no todos los
    programas la escriben así, y si nos equivocamos los números salen
    corridos a la derecha.

    El indicio está en la primera nota de cada compás: siempre cae a la misma
    distancia de su barra de compás, un poco después. Así que para cada
    interpretación calculamos dónde quedaría esa primera nota respecto a su
    compás; la buena es la que da una distancia pequeña y constante, y las
    malas dan valores que crecen sistema a sistema.
    """
    primeras: Dict[Tuple[float, float], dict] = {}
    for r in registros:
        if r["dx"] is None:
            continue
        clave = (r["x_medida"], r["x_sistema"])
        if clave not in primeras or r["dx"] < primeras[clave]["dx"]:
            primeras[clave] = r

    muestras = list(primeras.values())

    def prediccion(modo: str, r: dict) -> float:
        if modo == "medida":
            return r["x_medida"] + r["dx"]
        if modo == "sistema":
            return r["x_sistema"] + r["dx"]
        return r["dx"]

    def evaluar(modo: str) -> Tuple[float, float]:
        """Devuelve (dispersión, media) de la distancia a la barra."""
        if not muestras:
            return float("inf"), 0.0
        huecos = [prediccion(modo, r) - r["x_medida"] for r in muestras]
        media = sum(huecos) / len(huecos)
        var = sum((h - media) ** 2 for h in huecos) / len(huecos)
        return var ** 0.5, media

    # Desempates: primero la interpretación más constante, luego la que deja
    # la primera nota a una distancia realista de la barra, y por último la
    # de la norma.
    HUECO_TIPICO = 45.0
    PRIORIDAD = {"medida": 0, "sistema": 1, "pagina": 2}

    candidatos = []
    for modo in ("medida", "sistema", "pagina"):
        disp, media = evaluar(modo)
        # La primera nota nunca se pega a la barra ni se va medio compás.
        plausible = -20.0 <= media <= 250.0
        candidatos.append((0 if plausible else 1, round(disp, 1),
                           round(abs(media - HUECO_TIPICO)),
                           PRIORIDAD[modo], modo))

    candidatos.sort()
    mejor = candidatos[0][4]

    # Comprobación final: con esa interpretación, cuántos números caen dentro
    # de la caja de la página.
    izq, der = margen_izq - 30.0, ancho_pagina - margen_izq + 30.0
    dentro = contados = 0
    for r in registros:
        if r["dx"] is None:
            continue
        contados += 1
        if izq <= prediccion(mejor, r) <= der:
            dentro += 1

    return mejor, (dentro / contados if contados else 0.0)



def _recta(muestras: List[Tuple[float, float]]) -> Optional[Tuple[float, float]]:
    """Ajusta y = a + b·x por mínimos cuadrados. None si no da."""
    n = len(muestras)
    if n < 2:
        return None
    sx = sy = sxx = sxy = 0.0
    for x, y in muestras:
        sx += x
        sy += y
        sxx += x * x
        sxy += x * y
    den = n * sxx - sx * sx
    if abs(den) < 1e-9:
        return None
    b = (n * sxy - sx * sy) / den
    return (sy - b * sx) / n, b


# Cómo reparte el grabador el ancho de un compás entre sus notas. No es
# proporcional a la duración: una blanca no ocupa cuatro veces lo que una
# corchea, ni de lejos. Cada programa usa su ley, así que probamos varias y
# nos quedamos con la que mejor explica las notas que SÍ traen coordenada en
# esta partitura concreta. Es la diferencia entre acertar de casualidad en
# las partituras de negras y acertar siempre.
import math as _math

LEYES = (
    ("potencia-0.0", lambda d: 1.0),                       # todas igual
    ("potencia-0.3", lambda d: max(d, 1e-6) ** 0.30),
    ("potencia-0.45", lambda d: max(d, 1e-6) ** 0.45),
    ("potencia-0.6", lambda d: max(d, 1e-6) ** 0.60),
    ("potencia-0.8", lambda d: max(d, 1e-6) ** 0.80),
    ("proporcional", lambda d: max(d, 1e-6)),
    ("logaritmica", lambda d: 1.0 + _math.log2(max(d, 1e-6) / 0.125)),
)


def _avance(rs: List[dict], ley) -> List[float]:
    """
    Qué fracción del compás lleva recorrida cada nota, según una ley de
    espaciado. `rs` tiene que venir ordenado por tiempo.
    """
    anchos = [max(ley(r["duracion"]), 0.0) for r in rs]
    total = sum(anchos)
    if total <= 0:
        n = max(len(rs) - 1, 1)
        return [i / n for i in range(len(rs))]
    salida, acumulado = [], 0.0
    for a in anchos:
        salida.append(acumulado / total)
        acumulado += a
    return salida


def _estimar_dx(registros: List[dict]) -> int:
    """
    Rellena las coordenadas que Audiveris no ha dado, compás a compás.

    Antes se interpolaba linealmente por tiempo entre la primera y la última
    nota del SISTEMA con coordenada. Un sistema son cuatro o cinco compases,
    y dentro de ellos la música no se reparte de forma uniforme: un compás de
    corcheas ocupa lo mismo que uno de redondas. El resultado era que una
    nota sin coordenada acababa a decenas de puntos de su cabeza, el número
    caía encima de otra nota y el filtro de duplicados lo tiraba. Ahí es
    donde se comían las notas.

    De un compás sí sabemos dos cosas exactas: dónde empieza y cuánto mide,
    porque el MusicXML las trae. Así que el error se acota a un compás en
    lugar de a un sistema. Dentro del compás la relación entre tiempo y
    distancia es casi una recta, y además se ajusta con las notas del propio
    compás que sí traen coordenada.

    Devuelve cuántas ha tenido que estimar.
    """
    por_medida: Dict[int, List[dict]] = {}
    for r in registros:
        por_medida.setdefault(r["medida"], []).append(r)

    for rs in por_medida.values():
        rs.sort(key=lambda r: r["offset"])

    # Qué ley de espaciado usa esta partitura. Se elige por la que menos se
    # equivoca al predecir las notas que sí traen coordenada: un ajuste a los
    # datos reales, no una constante elegida a ojo en un despacho.
    mejor_ley, mejor_modelo, mejor_error = None, None, None
    for nombre, ley in LEYES:
        muestras: List[Tuple[float, float]] = []
        for rs in por_medida.values():
            ancho = rs[0].get("ancho_medida") or 0.0
            if ancho <= 0:
                continue
            avances = _avance(rs, ley)
            for r, u in zip(rs, avances):
                if r["dx"] is not None:
                    muestras.append((u, r["dx"] / ancho))
        modelo = _recta(muestras)
        if modelo is None:
            continue
        a, b = modelo
        error = sum((y - (a + b * u)) ** 2 for u, y in muestras) / len(muestras)
        if mejor_error is None or error < mejor_error:
            mejor_ley, mejor_modelo, mejor_error = ley, modelo, error

    if mejor_ley is None:
        mejor_ley = LEYES[3][1]
        mejor_modelo = (0.10, 0.78)
    general = mejor_modelo

    estimadas = 0
    for rs in por_medida.values():
        faltan = [r for r in rs if r["dx"] is None]
        if not faltan:
            continue
        ancho = rs[0].get("ancho_medida") or 0.0
        if ancho <= 0:
            continue    # sin ancho de compás no hay nada que escalar
        avances = dict(zip((id(r) for r in rs), _avance(rs, mejor_ley)))
        conocidas = [(avances[id(r)], r["dx"])
                     for r in rs if r["dx"] is not None]

        propia = _recta(conocidas) if len(conocidas) >= 2 else None
        if propia is not None:
            a, b = propia
        elif conocidas:
            # Una sola referencia: se usa la pendiente general y se desplaza
            # la recta para que pase por ella.
            b = general[1] * ancho
            t1, dx1 = conocidas[0]
            a = dx1 - b * t1
        else:
            a, b = general[0] * ancho, general[1] * ancho

        for r in faltan:
            dx = a + b * avances[id(r)]
            r["dx"] = min(max(dx, -0.05 * ancho), 1.05 * ancho)
            r["dx_estimada"] = True
            estimadas += 1

        # Dentro de un compás las notas van de izquierda a derecha. Si el
        # ajuste sale torcido (pocas muestras, un compás raro), al menos que
        # no se crucen entre sí.
        for i in range(1, len(rs)):
            if rs[i]["dx"] < rs[i - 1]["dx"]:
                rs[i]["dx"] = rs[i - 1]["dx"]

    return estimadas


def _rellenar_dx(registros: List[dict]) -> None:
    i = 0
    n = len(registros)
    while i < n:
        if registros[i].get("dx") is not None:
            i += 1
            continue
        j = i - 1
        while j >= 0 and registros[j].get("dx") is None:
            j -= 1
        k = i + 1
        while k < n and registros[k].get("dx") is None:
            k += 1
        if j >= 0 and k < n:
            if (registros[j]["sistema"] == registros[k]["sistema"]
                    and registros[j]["pagina"] == registros[k]["pagina"]):
                dx1 = registros[j]["dx"]
                dx2 = registros[k]["dx"]
                total = k - j
                paso = (dx2 - dx1) / total if total > 0 else 0
                for t in range(1, total):
                    if registros[j + t].get("dx") is None:
                        registros[j + t]["dx"] = dx1 + paso * t
                i = k
                continue
        if j >= 0:
            # copiar hacia delante hasta encontrar válido o fin sistema
            dx1 = registros[j]["dx"]
            t = 1
            while j + t < n and registros[j + t].get("dx") is None and t <= 20:
                registros[j + t]["dx"] = dx1
                t += 1
            i = j + t
            continue
        if k < n:
            dxk = registros[k]["dx"]
            t = 0
            while i + t < k and t <= 20:
                if registros[i + t].get("dx") is None:
                    registros[i + t]["dx"] = dxk
                t += 1
            i = k
            continue
        i += 1


def preparar(ruta_musicxml, transpositor: bool = False,
             preferir_cercanas: bool = False,
             peso_movimiento=None,
             pdf: Optional[Path] = None,
             diag: Optional[dict] = None,
             libro_omr=None,
             lectura: str = "auto",
             rescatar: bool = False) -> Optional[Plano]:
    """
    Recorre el MusicXML reconstruyendo la posición de cada nota en la página.
    Devuelve None si no hay coordenadas utilizables.

    Si se pasa `diag`, se rellena con el motivo exacto de la renuncia. Sin
    eso, un None es indistinguible de otro y no hay forma de saber qué PDF
    falla por qué.
    """
    def rendirse(motivo: str):
        if diag is not None:
            diag["motivo"] = motivo
        return None

    arbol = ET.parse(ruta_musicxml) if isinstance(ruta_musicxml, Path) else ruta_musicxml
    raiz = arbol.getroot()

    partes = raiz.findall("part")
    if not partes:
        return rendirse("sin_partes")
    if len(partes) > 1:
        # Con varias partes habría que seguir también la separación entre
        # pentagramas. Pero lo normal cuando Audiveris saca varias de una
        # particella es que sobren: una con la música y el resto vacías de
        # un pentagrama mal segmentado. Antes se renunciaba y la partitura
        # se redibujaba entera; ahora nos quedamos con la que tiene notas,
        # y solo si hay más de una con música se deja estar.
        con_notas = [p for p in partes if p.find(".//note/pitch") is not None]
        if len(con_notas) != 1:
            return rendirse("varias_partes_con_musica:%d" % len(con_notas))
        partes = con_notas

    defaults = raiz.find("defaults")
    if defaults is None:
        return rendirse("sin_defaults")

    esc = defaults.find("scaling")
    pl_global = defaults.find("page-layout")
    if esc is None or pl_global is None:
        return rendirse("sin_escala_o_disposicion")

    mm = _f(esc.findtext("millimeters"))
    tenths = _f(esc.findtext("tenths"))
    if mm <= 0 or tenths <= 0:
        return rendirse("escala_invalida")
    mm_por_decimo = mm / tenths

    ancho_pagina = _f(pl_global.findtext("page-width"))
    alto_pagina = _f(pl_global.findtext("page-height"))
    if ancho_pagina <= 0 or alto_pagina <= 0:
        return rendirse("pagina_sin_medidas")

    margen_izq, margen_sup = _margenes(pl_global) or (0.0, 0.0)

    # Valores por defecto de la disposición de sistemas. Se conservan de un
    # compás al siguiente mientras nadie los cambie; antes los reiniciaba a
    # cero en cada compás y por eso se descolocaban los sistemas.
    sys_izq = 0.0
    dist_primer_sistema = 0.0
    dist_sistema = 0.0
    sl_global = defaults.find("system-layout")
    if sl_global is not None:
        sm = sl_global.find("system-margins")
        if sm is not None:
            sys_izq = _f(sm.findtext("left-margin"))
        dist_primer_sistema = _f(sl_global.findtext("top-system-distance"))
        dist_sistema = _f(sl_global.findtext("system-distance"))

    pagina = -1
    sistema = -1
    sistemas: List[dict] = []        # (pagina, y superior) de cada sistema
    x_sistema = margen_izq
    y_sistema = margen_sup
    x_medida = margen_izq
    ancho_anterior = 0.0
    divisiones = 1.0
    offset = 0.0
    fifths = 0                # armadura vigente; cambia si el compás lo pide
    clave = CLAVE_POR_DEFECTO
    primera = True

    # Lo que suena = lo escrito + esto. El <transpose> del archivo manda si
    # está; si no, lo elige quien llama, y "auto" lo deduce de la clave.
    semitonos = LECTURAS.get(lectura)
    if semitonos is None:
        semitonos = _lectura_automatica(raiz)
    declarada = _transposicion_declarada(raiz.find(".//attributes"))
    if declarada:
        semitonos = declarada
    if diag is not None:
        diag["lectura"] = lectura
        diag["semitonos"] = semitonos

    registros: List[dict] = []
    descansos: List[dict] = []
    sin_coordenada = 0
    indice_medida = -1
    # Compases que suman menos de lo que dice su compás: Audiveris se dejó
    # una nota (o un silencio). Ahí, y solo ahí, se busca la que falta.
    cortos: List[dict] = []
    negras_compas = 0.0

    for medida in partes[0].findall("measure"):
        indice_medida += 1
        offset_medida = offset
        imp = medida.find("print")
        nueva_pagina = primera
        nuevo_sistema = primera

        if imp is not None:
            if imp.get("new-page") == "yes":
                nueva_pagina = True
            if imp.get("new-system") == "yes":
                nuevo_sistema = True

            nuevos = _margenes(imp.find("page-layout"))
            if nuevos:
                margen_izq, margen_sup = nuevos

            sl = imp.find("system-layout")
            if sl is not None:
                sm = sl.find("system-margins")
                if sm is not None and sm.find("left-margin") is not None:
                    sys_izq = _f(sm.findtext("left-margin"))
                if sl.find("top-system-distance") is not None:
                    dist_primer_sistema = _f(sl.findtext("top-system-distance"))
                if sl.find("system-distance") is not None:
                    dist_sistema = _f(sl.findtext("system-distance"))

        if nueva_pagina:
            pagina += 1
            sistema += 1
            y_sistema = margen_sup + dist_primer_sistema
            x_sistema = margen_izq + sys_izq
            x_medida = x_sistema
            sistemas.append({"pagina": pagina, "y": y_sistema,
                             "x_ini": x_sistema, "x_fin": x_sistema})
        elif nuevo_sistema:
            sistema += 1
            y_sistema = y_sistema + ALTO_PENTAGRAMA + dist_sistema
            x_sistema = margen_izq + sys_izq
            x_medida = x_sistema
            sistemas.append({"pagina": pagina, "y": y_sistema,
                             "x_ini": x_sistema, "x_fin": x_sistema})
        else:
            x_medida = x_medida + ancho_anterior

        ancho_anterior = _f(medida.get("width"))
        if sistemas:
            sistemas[-1]["x_fin"] = x_medida + ancho_anterior
        primera = False
        # `ancho_anterior` ya es el ancho de ESTE compás: las notas de abajo
        # lo necesitan para situarse dentro de él.

        grupo: List[dict] = []

        def cerrar_grupo() -> None:
            if not grupo:
                return
            mejor = max(grupo, key=lambda r: r["midi"])
            # La x del acorde es la de su cabeza principal; si esa no traía
            # coordenada nos quedamos con la de la nota elegida en vez de
            # perderla y tener que interpolarla después.
            if grupo[0]["dx"] is not None:
                mejor["dx"] = grupo[0]["dx"]
            registros.append(mejor)
            grupo.clear()

        for hijo in medida:
            if hijo.tag == "attributes":
                div = hijo.findtext("divisions")
                if div:
                    divisiones = _f(div, divisiones) or 1.0
                kk = hijo.find("key/fifths")
                if kk is not None and (kk.text or "").strip():
                    fifths = int(_f(kk.text, fifths))
                nueva_clave = _clave(hijo.find("clef"))
                if nueva_clave is not None:
                    clave = nueva_clave
                tiempos, figura = (hijo.findtext("time/beats"),
                                   hijo.findtext("time/beat-type"))
                if tiempos and figura and tiempos.strip().isdigit():
                    negras_compas = (_f(tiempos) * 4.0
                                     / (_f(figura, 4.0) or 4.0))

            elif hijo.tag == "backup":
                cerrar_grupo()
                offset -= _f(hijo.findtext("duration")) / divisiones

            elif hijo.tag == "forward":
                cerrar_grupo()
                offset += _f(hijo.findtext("duration")) / divisiones

            elif hijo.tag == "note":
                en_acorde = hijo.find("chord") is not None
                if not en_acorde:
                    cerrar_grupo()

                # Las notas de adorno se tocan y necesitan su posición, pero
                # no ocupan tiempo: no llevan <duration> y no mueven el reloj.
                adorno = hijo.find("grace") is not None
                duracion = 0.0 if adorno else _f(hijo.findtext("duration")) / divisiones

                if hijo.find("rest") is not None:
                    rdx = hijo.get("default-x")
                    if rdx is not None:
                        # Los silencios no llevan número, pero su posición
                        # sirve para no confundirlos con una nota olvidada.
                        descansos.append({
                            "dx": _f(rdx), "x_medida": x_medida,
                            "x_sistema": x_sistema, "pagina": pagina,
                            "sistema": max(sistema, 0)})
                    offset += duracion
                    continue

                midi = _midi(hijo)
                if midi is None:
                    offset += 0 if en_acorde else duracion
                    continue

                dx = hijo.get("default-x")
                if dx is None:
                    sin_coordenada += 1

                # Ligaduras: mover la vara dentro del mismo armónico ligando
                # suena a glissando. La vía "redibujar" ya lo evitaba; esta
                # no se enteraba.
                nots = hijo.find("notations")
                ligada = False
                if nots is not None:
                    ligada = any(
                        e.get("type") in ("stop", "continue")
                        for e in list(nots.findall("slur"))
                        + list(nots.findall("tied")))

                grupo.append({
                    # Lo que suena, que es lo que determina la vara. Lo
                    # escrito solo sirve para dibujar.
                    "midi": midi + semitonos,
                    "midi_escrito": midi,
                    "ligada": ligada,
                    "medida": indice_medida,
                    "offset_medida": offset_medida,
                    "ancho_medida": ancho_anterior,
                    "offset": offset,
                    "duracion": duracion,
                    "pagina": pagina,
                    "dx": None if dx is None else _f(dx),
                    "x_medida": x_medida,
                    "x_sistema": x_sistema,
                    "sistema": max(sistema, 0),
                    "fifths": fifths,
                    "clave": clave,
                })

                if not en_acorde and not adorno:
                    offset += duracion

        cerrar_grupo()
        # La anacrusa (primer compás o implicit="yes") es corta a propósito.
        if (negras_compas and indice_medida > 0
                and medida.get("implicit") != "yes"
                and offset - offset_medida < negras_compas - 1e-6):
            cortos.append({"pagina": pagina, "sistema": max(sistema, 0),
                           "x0": x_medida, "x1": x_medida + ancho_anterior})

    if not registros:
        return rendirse("sin_notas_en_el_musicxml")

    # Con varias voces, <backup> hace retroceder el reloj y los registros
    # quedan en orden de documento, no de lectura. Reordenamos antes de
    # interpolar coordenadas y antes de resolver la secuencia de posiciones:
    # si no, el Viterbi encadena notas que no van seguidas y la interpolación
    # de dx cruza de una voz a otra.
    registros.sort(key=lambda r: (r["pagina"], r["sistema"], r["offset"]))

    sin_coordenada = sum(1 for r in registros if r["dx"] is None)
    if sin_coordenada == len(registros):
        return rendirse("ninguna_nota_trae_default_x")
    estimadas_dx = _estimar_dx(registros)
    # Red de seguridad para los compases sin ancho declarado, que el
    # estimador no puede escalar: ahí seguimos tirando de los vecinos.
    _rellenar_dx(registros)
    registros.sort(key=lambda r: (r["pagina"], r["sistema"], r["offset"]))
    if diag is not None:
        diag["dx_estimadas"] = estimadas_dx

    # Altura de los números: en la parte baja del hueco hasta el sistema
    # siguiente, medido de verdad en lugar de a ojo.
    huecos = []
    for i, s_i in enumerate(sistemas):
        siguiente = sistemas[i + 1] if i + 1 < len(sistemas) else None
        if siguiente and siguiente["pagina"] == s_i["pagina"]:
            huecos.append(siguiente["y"] - (s_i["y"] + ALTO_PENTAGRAMA))
        else:
            huecos.append(None)

    medidos = [h for h in huecos if h and h > 0]
    tipico = sorted(medidos)[len(medidos) // 2] if medidos else HUECO_POR_DEFECTO

    for i, s_i in enumerate(sistemas):
        hueco = huecos[i] if (huecos[i] and huecos[i] > 0) else tipico
        sep = min(max(hueco * FRACCION_HUECO, SEPARACION_MIN), SEPARACION_MAX)
        s_i["y_numeros"] = s_i["y"] + ALTO_PENTAGRAMA + sep

    for r in registros:
        r["y"] = sistemas[r["sistema"]]["y_numeros"] if sistemas else 0.0

    pent_omr, cab_omr = _geometria_del_omr(libro_omr, mm_por_decimo, diag)

    modo, acierto = _referencias(registros, margen_izq, ancho_pagina)
    if diag is not None:
        diag["modo_x"] = modo
        diag["encaje"] = acierto
    if acierto < 0.8 and not pent_omr:
        # Ninguna interpretación de las coordenadas deja los números dentro
        # de la página. Sin nada más de lo que tirar, mejor no estampar y
        # que quien llame recurra a redibujar.
        #
        # Con el .omr delante la cosa cambia: ahí están los pentagramas
        # medidos por Audiveris, así que los números se pueden recolocar
        # aunque el MusicXML traiga las coordenadas raras.
        return rendirse("encaje_bajo:%.2f(%s)" % (acierto, modo))

    # Fallback dx: para cada sistema, interpolación lineal por offset entre
    # el primer y el último registro con dx válido. Rellena huecos grandes
    # aunque entre medias no haya ninguna coordenada.
    nreg = len(registros)
    por_sis = {}
    for k, r in enumerate(registros):
        por_sis.setdefault((r["pagina"], r["sistema"]), []).append(k)
    for keys, idxs in por_sis.items():
        validos = [(registros[k]["offset"], registros[k]["dx"])
                   for k in idxs if registros[k]["dx"] is not None]
        if not validos:
            # Sin ninguna coordenada fiable en el sistema: mejor no estampar
            # que poner los números en x=0.
            continue
        validos.sort()
        o1, dx1 = validos[0]
        o2, dx2 = validos[-1]
        rango = o2 - o1
        if rango <= 0:
            for k in idxs:
                if registros[k]["dx"] is None:
                    registros[k]["dx"] = dx1
            continue
        for k in idxs:
            if registros[k]["dx"] is not None:
                continue
            t = (registros[k]["offset"] - o1) / rango
            t = min(max(t, 0.0), 1.0)   # ponytail: clamp, extrapolación si hiciera falta
            registros[k]["dx"] = dx1 + (dx2 - dx1) * t

    for r in registros:
        if r["dx"] is None:
            r["x"] = None
            continue
        if modo == "medida":
            r["x"] = r["x_medida"] + r["dx"] + MEDIA_CABEZA
        elif modo == "sistema":
            r["x"] = r["x_sistema"] + r["dx"] + MEDIA_CABEZA
        else:
            r["x"] = r["dx"] + MEDIA_CABEZA

    # Notas que el OMR no llegó a reconocer: en el PDF sí están, así que
    # miramos la imagen, leemos la altura de cada cabeza sin número y la
    # metemos en la secuencia para que el solver decida su posición como a
    # cualquier otra. Se estampan en gris, para distinguir lo leído de lo
    # estimado.
    por_pag = _por_pagina(sistemas)
    if pdf is not None and (rescatar or cortos):
        for ancla, g in _fantasmas(pdf, registros, descansos, sistemas,
                                   por_pag, ancho_pagina, modo, semitonos,
                                   solo_en=None if rescatar else cortos):
            registros.insert(ancla, g)

    elegidas = elegir_posiciones(
        [Nota(midi=r["midi"], offset=r["offset"], duracion=r["duracion"],
              ligada=bool(r.get("ligada")))
         for r in registros],
        transpositor, preferir_cercanas, peso_movimiento)

    # Las notas fuera del alcance del instrumento llevan un "?" en lugar de
    # quedarse sin nada: así se ve que la herramienta las ha leído y que el
    # hueco es intencionado.
    def confianza(r: dict) -> float:
        if r.get("estimada"):
            return CONFIANZA_FANTASMA
        if r.get("dx_estimada"):
            return CONFIANZA_X_ESTIMADA
        return 1.0

    marcas = [
        Marca(pagina=r["pagina"], x=r["x"], y=r["y"],
              texto=(p.etiqueta if p is not None else "?"),
              sistema=r["sistema"], estimada=bool(r.get("estimada")),
              confianza=confianza(r))
        for r, p in zip(registros, elegidas)
        if r["x"] is not None
    ]

    if diag is not None:
        diag["motivo"] = None
        diag["notas"] = [
            {"midi": r["midi"], "offset": r["offset"], "pagina": r["pagina"],
             "sistema": r["sistema"], "dx": r["dx"], "x": r["x"],
             "estimada": bool(r.get("estimada")),
             "pos": (p.etiqueta if p is not None else None)}
            for r, p in zip(registros, elegidas)]
        diag["sistemas"] = [dict(s_i) for s_i in sistemas]

    return Plano(
        marcas=marcas,
        ancho_pagina=ancho_pagina,
        alto_pagina=alto_pagina,
        mm_por_decimo=mm_por_decimo,
        espacio_decimos=10.0,
        sin_coordenada=sin_coordenada,
        total=len(registros),
        modo_x=modo,
        acierto=acierto,
        tramos={i: (s_i["x_ini"], s_i["x_fin"]) for i, s_i in enumerate(sistemas)},
        sistemas_pagina=por_pag,
        y_sistemas={i: s_i["y"] for i, s_i in enumerate(sistemas)},
        rellenadas=sum(1 for r in registros if r.get("estimada")),
        sin_x=sum(1 for r in registros if r["x"] is None),
        pentagramas_omr=pent_omr,
        cabezas_omr=cab_omr,
    )


def _geometria_del_omr(libro, mm_por_decimo: float, diag: Optional[dict]):
    """Pentagramas y cabezas del .omr, en puntos y por página."""
    if libro is None:
        return None, None
    try:
        import omr
    except ImportError:
        return None, None
    pentagramas: Dict[int, List[Tuple[float, float, float, float]]] = {}
    cabezas: Dict[int, List[Tuple[float, float]]] = {}
    for indice, hoja in enumerate(libro.hojas):
        factor = omr.escala_a_puntos(hoja, mm_por_decimo)
        if factor is None:
            continue
        pentagramas[indice] = omr.pentagramas_en_puntos(hoja, factor)
        cabezas[indice] = [(c.x * factor, c.y * factor) for c in hoja.cabezas]
    if diag is not None:
        diag["pentagramas_omr"] = {k: len(v) for k, v in pentagramas.items()}
        diag["cabezas_omr"] = {k: len(v) for k, v in cabezas.items()}
    return (pentagramas or None), (cabezas or None)


def _por_pagina(sistemas: List[dict]) -> Dict[int, List[int]]:
    salida: Dict[int, List[int]] = {}
    for i, s_i in enumerate(sistemas):
        salida.setdefault(s_i["pagina"], []).append(i)
    return salida


# --- dónde están de verdad los pentagramas -----------------------------------

# Audiveris declara un tamaño de página y unas distancias entre sistemas que no
# siempre son coherentes entre sí: en pruebas reales la escala vertical salía
# desviada un 10%. En vez de fiarnos, miramos el PDF y localizamos las líneas.

FRANJAS = ((0.30, 0.70), (0.20, 0.80), (0.40, 0.60))
UMBRAL_TINTA = 200          # solo como red: lo normal es calcularlo


def umbral_tinta(a) -> int:
    """
    A partir de qué gris consideramos que hay tinta, según la página.

    Con un umbral fijo se pierden las líneas de pentagrama de cualquier
    partitura que haya pasado por un escáner: una línea de medio punto
    rasterizada y suavizada sale en gris claro, por encima del corte, y
    entonces la página no tiene pentagramas que detectar y todo se va al
    traste. Lo mismo pasa con una fotocopia floja.

    Se calcula por Otsu, que parte el histograma en dos grupos buscando la
    separación que mejor los distingue. En un PDF de tinta negra da casi lo
    mismo que antes; en un escaneo desvaído, sube el corte y las líneas
    vuelven a aparecer.
    """
    import numpy as np

    hist = np.bincount(np.asarray(a).ravel(), minlength=256).astype(np.float64)
    total = hist.sum()
    if total <= 0:
        return UMBRAL_TINTA
    niveles = np.arange(256, dtype=np.float64)
    peso = np.cumsum(hist)
    media = np.cumsum(hist * niveles)
    media_total = media[-1]
    resto = total - peso
    with np.errstate(divide="ignore", invalid="ignore"):
        entre = (media_total * peso - total * media) ** 2 / (peso * resto)
    entre[~np.isfinite(entre)] = -1.0
    corte = int(np.argmax(entre))
    # Ni tan bajo que solo vea el negro puro ni tan alto que el papel
    # cuente como tinta.
    return min(max(corte, 90), 245)
FRACCIONES = (0.70, 0.60, 0.50, 0.40, 0.30, 0.22)
REGULARIDAD = 2.2          # cuánto pueden diferir los espacios de un pentagrama


def _agrupar_lineas(tinta, alto_px: float, px_por_pt: float,
                    fraccion: float) -> List[float]:
    umbral = tinta.max() * fraccion
    filas = [y for y in range(int(alto_px)) if tinta[y] > umbral]
    if not filas:
        return []
    grupos, actual = [], [filas[0]]
    for y in filas[1:]:
        if y - actual[-1] <= 3:
            actual.append(y)
        else:
            grupos.append(actual)
            actual = [y]
    grupos.append(actual)
    return [(g[0] + g[-1]) / 2 / px_por_pt for g in grupos]


def _extremos(a, sup_px: int, inf_px: int, px_por_pt: float,
              umbral: int = UMBRAL_TINTA) -> Tuple[float, float]:
    """
    Dónde empieza y acaba la línea del pentagrama, en puntos.

    Buscamos el tramo continuo de tinta más largo en lugar del primer y el
    último píxel oscuro: así una mancha suelta o un borde de página no nos
    estiran la medida, y a la vez respetamos las partituras impresas sin
    márgenes, donde el pentagrama sí llega al filo del papel.
    """
    import numpy as np

    def tramo(fila) -> Tuple[int, int, int]:
        cols = np.flatnonzero(fila)
        if cols.size < 10:
            return 0, 0, 0
        # Toleramos huecos pequeños (barras de compás, claves, tinta fina).
        cortes = np.flatnonzero(np.diff(cols) > 8)
        inicio = 0
        mejor = (0, 0, 0)
        for fin in list(cortes) + [cols.size - 1]:
            largo = cols[fin] - cols[inicio]
            if largo > mejor[2]:
                mejor = (cols[inicio], cols[fin], largo)
            inicio = fin + 1
        return mejor

    candidatos = []
    for y in (sup_px, inf_px):
        banda = a[max(y - 1, 0):y + 2, :] < umbral
        if banda.size:
            candidatos.append(tramo(banda.any(axis=0)))

    candidatos = [c for c in candidatos if c[2] > 0]
    if not candidatos:
        return 0.0, 0.0

    izq, der, _ = max(candidatos, key=lambda c: c[2])
    return izq / px_por_pt, der / px_por_pt


def _mejores_cinco(grupo: List[float]) -> Optional[List[float]]:
    """
    Saca las cinco líneas de un pentagrama de un grupo que puede traer alguna
    de más.

    Un ligado largo, una barra de corchea gruesa o una línea adicional se
    pegan al pentagrama y el grupo acaba con seis o siete líneas. Antes
    descartábamos el grupo entero y perdíamos ese sistema. Ahora buscamos
    dentro las cinco consecutivas mejor repartidas, que son las de verdad.
    """
    if len(grupo) < 5:
        return None

    mejor, mejor_var = None, None
    for i in range(len(grupo) - 4):
        cinco = grupo[i:i + 5]
        pasos = [cinco[m + 1] - cinco[m] for m in range(4)]
        if min(pasos) <= 0:
            continue
        media = sum(pasos) / 4
        var = sum((p - media) ** 2 for p in pasos) / 4
        # Normalizamos para no premiar simplemente a los más juntos.
        relativa = var / (media ** 2)
        if mejor_var is None or relativa < mejor_var:
            mejor, mejor_var = cinco, relativa

    if mejor is None:
        return None
    pasos = [mejor[m + 1] - mejor[m] for m in range(4)]
    if max(pasos) > min(pasos) * REGULARIDAD:
        return None
    return mejor


def _a_pentagramas(lineas: List[float]) -> List[Tuple[float, float]]:
    """
    Agrupa las líneas sueltas en pentagramas.

    No vale partir la lista de cinco en cinco: basta que se cuele una línea de
    más, o que falte una, para que todo lo demás quede descolocado. Lo que sí
    es constante es la geometría: las cinco líneas de un pentagrama están
    equiespaciadas, y del último al primero del siguiente hay un salto mucho
    mayor. Agrupamos por eso y nos quedamos solo con los grupos de cinco.
    """
    if len(lineas) < 5:
        return []

    huecos = [lineas[i + 1] - lineas[i] for i in range(len(lineas) - 1)]
    if not huecos:
        return []

    # La separación entre líneas de un mismo pentagrama es la dominante: hay
    # cuatro por sistema frente a un solo salto entre sistemas.
    pequenos = sorted(huecos)[:max(int(len(huecos) * 0.8), 1)]
    espaciado = pequenos[len(pequenos) // 2]
    if espaciado <= 0:
        return []
    corte = espaciado * 1.9

    grupos, actual = [], [lineas[0]]
    for i in range(1, len(lineas)):
        if lineas[i] - lineas[i - 1] <= corte:
            actual.append(lineas[i])
        else:
            grupos.append(actual)
            actual = [lineas[i]]
    grupos.append(actual)

    salida = []
    for g in grupos:
        cinco = _mejores_cinco(g)
        if cinco is None:
            continue
        salida.append((cinco[0], cinco[4]))

    if not salida:
        return []

    # Todos los pentagramas de una página miden lo mismo.
    altos = [b - a for a, b in salida]
    if max(altos) > min(altos) * 1.6:
        return []
    return salida


_CACHE_PENT: Dict[tuple, List[Tuple[float, float, float, float]]] = {}

# Cuánto puede equivocarse la escala vertical que declara Audiveris. Medido
# en PDFs reales llega al 10 %; más allá no es un error de escala, es que
# estamos emparejando cosas que no se corresponden.
ESCALA_EMPAREJAR = (0.85, 1.15)


def _afinidad(marcas: List[List[float]], cabezas: List[List[float]],
              espacio: float) -> List[List[float]]:
    """
    Cuánto se parece cada sistema del MusicXML a cada pentagrama del PDF.

    `marcas[i]` son las x de las notas del sistema i según Audiveris y
    `cabezas[j]` las x de las cabezas dibujadas en el pentagrama j. La
    afinidad es la fracción de notas del sistema que tienen una cabeza
    debajo. Un sistema sin notas no opina (todo ceros).
    """
    tol = 1.2 * espacio
    salida = []
    for xs in marcas:
        fila = []
        for hs in cabezas:
            if not xs:
                fila.append(0.0)
                continue
            hs_ord = sorted(hs)
            con = 0
            for x in xs:
                k = bisect.bisect_left(hs_ord, x - tol)
                if k < len(hs_ord) and hs_ord[k] <= x + tol:
                    con += 1
            fila.append(con / len(xs))
        salida.append(fila)
    return salida


PESO_POSICION = 0.3   # frente a la afinidad, que va de 0 a 1


def _emparejar_por_contenido(predichos, sups, afinidad, a, b, paso):
    """
    Alineamiento en orden (como el de dos secuencias) que premia que las
    notas caigan sobre cabezas dibujadas y, en segundo lugar, la cercanía a
    donde dice Audiveris. Permite saltarse pentagramas y sistemas.
    """
    n, m = len(predichos), len(sups)

    def puntos(i, j):
        cerca = max(0.0, 1.0 - abs(a * predichos[i] + b - sups[j]) / (2.0 * paso))
        return afinidad[i][j] + PESO_POSICION * cerca

    f = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            mejor = max(f[i - 1][j], f[i][j - 1])
            p = puntos(i - 1, j - 1)
            if p > 0:
                mejor = max(mejor, f[i - 1][j - 1] + p)
            f[i][j] = mejor
    asign: List[Optional[int]] = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        p = puntos(i - 1, j - 1)
        if p > 0 and abs(f[i][j] - (f[i - 1][j - 1] + p)) < 1e-12:
            asign[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif f[i][j] == f[i - 1][j]:
            i -= 1
        else:
            j -= 1
    return asign


def _emparejar_sistemas(predichos: List[float],
                        hallados: List[Tuple[float, float, float, float]],
                        afinidad: Optional[List[List[float]]] = None
                        ) -> Optional[Tuple[List[Optional[int]], float, float]]:
    """
    Qué pentagrama del PDF es cada sistema del MusicXML.

    `predichos` es la línea de arriba de cada sistema de la página según
    Audiveris, en puntos; `hallados`, los pentagramas medidos en la imagen.
    No tienen por qué ser los mismos: Audiveris se salta a veces un
    pentagrama dibujado, o la detección pierde uno. Exigir el mismo número
    era lo que mandaba la página entera a la escala declarada.

    Se busca la recta y = a·x + b que lleva lo predicho a lo hallado con más
    parejas: se prueba con dos anclas (una de las tres primeras y una de las
    tres últimas), se empareja en orden y gana la que más empareja y menos
    se desvía. Devuelve, por sistema, el índice del pentagrama hallado o
    None, y la recta para colocar los que no tienen pareja. None si no se
    puede emparejar de forma creíble.

    La posición sola no siempre decide: si Audiveris se salta un pentagrama
    y declara los sistemas seguidos, dos asignaciones encajan igual de bien.
    Con `afinidad` (ver `_afinidad`) manda el contenido: cada sistema va al
    pentagrama donde están dibujadas sus notas.
    """
    n, m = len(predichos), len(hallados)
    if n < 2 or m < 2:
        return None
    sups = [h[0] for h in hallados]
    pasos = sorted(sups[i + 1] - sups[i] for i in range(m - 1))
    paso = pasos[len(pasos) // 2]
    tol = 0.45 * paso
    if tol <= 0:
        return None
    minimo = max(2, -(-6 * n // 10))     # ceil(0.6 n)

    def emparejar(a: float, b: float):
        asign: List[Optional[int]] = []
        ultimo, residuo = -1, 0.0
        for p in predichos:
            y = a * p + b
            mejor = None
            for j in range(ultimo + 1, m):
                d = abs(sups[j] - y)
                if d <= tol and (mejor is None or d < mejor[1]):
                    mejor = (j, d)
                if sups[j] > y + tol:
                    break
            if mejor is None:
                asign.append(None)
            else:
                asign.append(mejor[0])
                ultimo = mejor[0]
                residuo += mejor[1]
        return asign, residuo

    mejor = None
    primeros = range(min(3, n))
    ultimos = range(max(n - 3, 0), n)
    for i1 in primeros:
        for i2 in ultimos:
            if i2 <= i1 or predichos[i2] <= predichos[i1]:
                continue
            for j1 in range(m):
                for j2 in range(j1 + 1, m):
                    a = (sups[j2] - sups[j1]) / (predichos[i2] - predichos[i1])
                    if not ESCALA_EMPAREJAR[0] <= a <= ESCALA_EMPAREJAR[1]:
                        continue
                    b = sups[j1] - a * predichos[i1]
                    asign, residuo = emparejar(a, b)
                    cuenta = sum(1 for x in asign if x is not None)
                    clave = (cuenta, -residuo)
                    if mejor is None or clave > mejor[0]:
                        mejor = (clave, asign, a, b)

    hay_contenido = afinidad is not None and any(any(f) for f in afinidad)
    if mejor is None and not hay_contenido:
        return None
    if hay_contenido:
        a, b = (mejor[2], mejor[3]) if mejor else (1.0, sups[0] - predichos[0])
        asign = _emparejar_por_contenido(predichos, sups, afinidad, a, b,
                                         paso)
        if sum(1 for x in asign if x is not None) < minimo:
            return None
    else:
        if mejor[0][0] < minimo:
            return None
        _, asign, a, b = mejor

    # Afinar la recta con todas las parejas, no solo con las dos anclas.
    pares = [(predichos[i], sups[j]) for i, j in enumerate(asign)
             if j is not None]
    recta = _recta(pares)     # (ordenada, pendiente)
    if recta is not None and ESCALA_EMPAREJAR[0] <= recta[1] <= ESCALA_EMPAREJAR[1]:
        b, a = recta
    return asign, a, b


def _candidatos_pentagramas(pdf: Path, indice: int, alto_pt: float,
                            dpi: int = 150):
    """
    Todas las lecturas de pentagramas de la página: una por cada franja
    horizontal y cada umbral de tinta probados, en ese orden.

    Devuelve (imagen, px_por_pt, umbral, [[(sup, inf), ...], ...]) o None.
    Se guarda en caché porque lo piden varias funciones por página.
    """
    clave = ("candidatos", str(pdf), indice, round(alto_pt, 2), dpi)
    ligero = _CACHE_PENT.get(clave)
    if ligero is not None:
        # La imagen no se guarda aquí (esta caché no tiene tope): se pide a
        # _pagina_gris, que sí lo tiene y casi siempre la tiene a mano.
        a = _pagina_gris(pdf, indice, dpi)
        return None if a is None else (a,) + ligero

    try:
        import numpy as np
    except ImportError:
        return None

    a = _pagina_gris(pdf, indice, dpi)
    if a is None:
        return None
    alto_px, ancho_px = a.shape
    px_por_pt = alto_px / alto_pt
    umbral = umbral_tinta(a)

    lecturas: List[List[Tuple[float, float]]] = []
    for franja in FRANJAS:
        i, j = int(ancho_px * franja[0]), int(ancho_px * franja[1])
        # Oscuridad acumulada por fila, SIN binarizar. Binarizar aquí era
        # el problema: una línea de pentagrama de medio punto que ha pasado
        # por un escáner sale en gris claro, se queda por encima de
        # cualquier corte razonable y la página se queda sin pentagramas.
        # Como después se busca el máximo relativo, da igual lo pálida que
        # sea la línea mientras sea más oscura que el papel de al lado.
        tinta = (255 - a[:, i:j].astype(np.int32)).sum(axis=1)
        if tinta.max() <= 0:
            continue
        for fraccion in FRACCIONES:
            p = _a_pentagramas(_agrupar_lineas(tinta, alto_px, px_por_pt, fraccion))
            if p:
                lecturas.append(p)

    salida = (a, px_por_pt, umbral, lecturas)
    _CACHE_PENT[clave] = salida[1:]
    return salida


def _con_extremos(cand, banda: List[Tuple[float, float]]):
    a, px_por_pt, umbral, _ = cand
    return [(sup, inf) + _extremos(a, int(sup * px_por_pt),
                                   int(inf * px_por_pt), px_por_pt, umbral)
            for sup, inf in banda]


def detectar_pentagramas(pdf: Path, indice: int, alto_pt: float,
                         esperados: Optional[int] = None,
                         dpi: int = 150) -> List[Tuple[float, float, float, float]]:
    """
    Devuelve [(superior, inferior, izquierda, derecha)] de cada pentagrama de
    la página, en puntos. Lista vacía si no se reconoce una estructura clara.

    Probamos varios umbrales de tinta y varias franjas horizontales, porque el
    grosor de las líneas y lo cargada que esté la página cambian mucho de una
    partitura a otra. Si sabemos cuántos sistemas esperamos, nos quedamos con
    la combinación que dé ese número exacto.
    """
    # Esto se llamaba dos veces por página (una desde _fantasmas y otra
    # desde estampar), renderizando y probando 18 combinaciones cada vez.
    clave = ("detectar", str(pdf), indice, round(alto_pt, 2), esperados, dpi)
    guardado = _CACHE_PENT.get(clave)
    if guardado is not None:
        return guardado

    cand = _candidatos_pentagramas(pdf, indice, alto_pt, dpi)
    hallado: List[Tuple[float, float, float, float]] = []
    if cand is not None and cand[3]:
        lecturas = cand[3]
        if esperados is None:
            hallado = _con_extremos(cand, lecturas[0])
        else:
            exacta = next((p for p in lecturas if len(p) == esperados), None)
            if exacta is not None:
                hallado = _con_extremos(cand, exacta)
    _CACHE_PENT[clave] = hallado
    return hallado


# Páginas ya renderizadas. Pentagramas, cabezas, fantasmas y fila de
# números miran la misma imagen: renderizarla cada uno por su cuenta era el
# grueso del tiempo. Pocas entradas, porque cada una son megas.
_CACHE_GRIS: "OrderedDict[tuple, object]" = OrderedDict()
_CACHE_GRIS_MAX = 8
# La API corre varios trabajos a la vez en hilos: quien acaba limpia lo
# suyo mientras otro sigue leyendo y metiendo páginas.
_CANDADO_CACHE = threading.Lock()


def _pagina_gris(pdf: Path, indice: int, dpi: int = 150):
    """
    La página tal como se ve, en gris (uint8, solo lectura). None si no se
    renderiza. Se guarda en caché: no modificar el array devuelto.
    """
    try:
        import numpy as np
    except ImportError:
        return None
    try:
        mtime = Path(pdf).stat().st_mtime_ns
    except OSError:
        mtime = None
    clave = (str(pdf), mtime, indice, dpi)
    with _CANDADO_CACHE:
        a = _CACHE_GRIS.get(clave)
        if a is not None:
            _CACHE_GRIS.move_to_end(clave)
            return a
    try:
        imagen = pdfium_seguro.renderizar(pdf, indice, dpi / 72.0)
    except Exception:  # noqa: BLE001
        return None
    a = np.asarray(imagen)
    a.flags.writeable = False
    with _CANDADO_CACHE:
        _CACHE_GRIS[clave] = a
        while len(_CACHE_GRIS) > _CACHE_GRIS_MAX:
            _CACHE_GRIS.popitem(last=False)
    return a


def _bajo(ruta: str, carpeta: Optional[Path]) -> bool:
    if carpeta is None:
        return True
    try:
        Path(ruta).resolve().relative_to(Path(carpeta).resolve())
        return True
    except (ValueError, OSError):
        return False


def limpiar_cache_paginas(carpeta: Optional[Path] = None) -> None:
    """
    Suelta las páginas renderizadas y lo medido en ellas al acabar un
    trabajo. Con `carpeta`, solo lo de los PDF que cuelgan de ella: el
    trabajo de al lado sigue con lo suyo.
    """
    with _CANDADO_CACHE:
        for k in [k for k in _CACHE_GRIS if _bajo(k[0], carpeta)]:
            del _CACHE_GRIS[k]
        for k in [k for k in list(_CACHE_PENT) if _bajo(k[1], carpeta)]:
            _CACHE_PENT.pop(k, None)


# La fila de números: cuánto se separa del pentagrama como mínimo, cuánto
# blanco pide alrededor y cuánta tinta tolera.
FILA_DESPEGUE = 1.2       # espacios entre la última línea y lo alto de la cifra
FILA_MARGEN = 0.3         # espacios de blanco por encima y por debajo
FILA_PASO = 0.25          # espacios entre una prueba y la siguiente
FILA_TINTA_MAX = 0.01     # fracción de píxeles con tinta que se tolera
# Un número suelto que esquiva un matiz puede pegarse más al pentagrama que
# la fila entera: entre la última línea y la "p" suele quedar sitio.
FILA_DESPEGUE_SUELTO = 0.5


def _sin_lineas_finas(a):
    """
    Copia de la página sin las líneas finas: reguladores, adicionales, la
    línea de un 8va... Pisar una de esas con un número apenas molesta; pisar
    una letra de un matiz o una cabeza, sí. Se queda la tinta que tiene al
    menos 4 píxeles de alto en una ventana de 5 (a 150 ppp, unos 2 pt):
    plicas, cabezas, letras y casillas.
    """
    import numpy as np

    t = (a < umbral_tinta(a)).astype(np.int8)
    alto = t.shape[0]
    rel = np.pad(t, ((2, 2), (0, 0)))
    gruesa = (sum(rel[2 + d: 2 + d + alto] for d in range(-2, 3)) >= 4)
    # El borde de arriba y de abajo de una mancha gruesa también es suyo.
    rel = np.pad(gruesa, ((2, 2), (0, 0)))
    cerca = np.zeros_like(gruesa)
    for d in range(-2, 3):
        cerca |= rel[2 + d: 2 + d + alto]
    b = np.array(a, copy=True)
    b[(t == 1) & ~cerca] = 255
    return b
ALTO_CIFRA = 0.72         # alto de una cifra de Helvetica sobre su base
ANCHO_CIFRA = 0.7         # columnas que se miran por número, en cuerpos


def _ventanas(a, px_por_pt: float, xs: List[float], cuerpo: float):
    """Columnas [c0, c1) que ocupa cada número, y el umbral de tinta."""
    import numpy as np

    medio = ANCHO_CIFRA * cuerpo / 2.0
    c0s = np.array([min(max(int((x - medio) * px_por_pt), 0), a.shape[1] - 1)
                    for x in xs], dtype=int)
    c1s = np.array([min(max(int((x + medio) * px_por_pt) + 1, 1), a.shape[1])
                    for x in xs], dtype=int)
    c1s = np.maximum(c1s, c0s + 1)
    return c0s, c1s, umbral_tinta(a)


def _tinta_en(a, px_por_pt: float, ventanas, base: float, alto: float,
              margen: float):
    """Fracción de tinta en la ventana de cada número con esa línea base."""
    import numpy as np

    c0s, c1s, umbral = ventanas
    f0 = max(int((base - alto - margen) * px_por_pt), 0)
    f1 = min(int((base + margen) * px_por_pt) + 1, a.shape[0])
    if f1 <= f0:
        return np.zeros(len(c0s))
    por_col = (a[f0:f1] < umbral).sum(axis=0)
    acum = np.concatenate(([0], np.cumsum(por_col)))
    return (acum[c1s] - acum[c0s]) / ((c1s - c0s) * (f1 - f0))


def _bases_posibles(inf: float, limite: float, espacio: float,
                    cuerpo: float, despegue: float = FILA_DESPEGUE
                    ) -> List[float]:
    """Líneas base candidatas, de la más pegada al pentagrama hacia abajo."""
    base = inf + despegue * espacio + ALTO_CIFRA * cuerpo
    ultima = limite - 2.0 * FILA_MARGEN * espacio
    salida = []
    while base <= ultima + 1e-9:
        salida.append(base)
        base += FILA_PASO * espacio
    return salida


# Hasta dónde del hueco hacia el pentagrama siguiente puede bajar la fila.
# Más allá, quien lee atribuye los números al sistema de abajo.
FILA_HUECO_MAX = 0.5


def _tope_fila(inf: float, siguiente: Optional[float], huecos: List[float],
               borde: float, espacio: float) -> float:
    """
    El límite inferior de la fila de números de un sistema, en puntos.

    La mitad del hueco hasta el pentagrama siguiente. Antes era el
    pentagrama siguiente entero, y con matices, reguladores y casillas bajo
    el pentagrama la fila bajaba hasta rozar el sistema de abajo. El último
    de la página no tiene pentagrama debajo: se usa el hueco típico de la
    página (no el borde de la hoja, que dejaba los números bajo el pie).
    """
    if siguiente is not None:
        return inf + FILA_HUECO_MAX * (siguiente - inf)
    margen = borde - 0.5 * espacio
    if huecos:
        tipico = sorted(huecos)[len(huecos) // 2]
        return min(inf + FILA_HUECO_MAX * tipico, margen)
    return min(inf + 8.0 * espacio, margen)


def _fila_libre(a, px_por_pt: float, xs: List[float], inf: float,
                limite: float, espacio: float, cuerpo: float) -> float:
    """
    Línea base de la fila de números de un sistema, en puntos.

    Se baja desde justo debajo del pentagrama hasta encontrar una franja
    sin tinta en las columnas donde van los números: así esquiva las
    plicas, los matices, las casillas y la letra que haya debajo, y en
    cuanto hay sitio se queda pegada a su pentagrama, que es donde se lee
    mejor a qué sistema pertenece. Nunca pasa de `limite` (el pentagrama
    siguiente o el borde de la página). Si ninguna franja está limpia para
    todos, se queda con la que deja menos números tapados; esos los
    recoloca `_alturas_numeros` uno a uno.
    """
    bases = _bases_posibles(inf, limite, espacio, cuerpo)
    if not bases or not xs:
        return (inf + limite) / 2.0
    ventanas = _ventanas(a, px_por_pt, xs, cuerpo)
    alto, margen = ALTO_CIFRA * cuerpo, FILA_MARGEN * espacio

    # Cada número mira su propia ventana: una sola nota aguda bajo uno de
    # cuarenta números se diluye si se promedia la fila entera, y ese
    # número la pisaría igual.
    mejor = None
    for base in bases:
        tinta = _tinta_en(a, px_por_pt, ventanas, base, alto, margen)
        tapados = int((tinta >= FILA_TINTA_MAX).sum())
        if tapados == 0:
            return base
        clave = (tapados, float(tinta.sum()))
        if mejor is None or clave < mejor[0]:
            mejor = (clave, base)
    return mejor[1]


def _alturas_numeros(a, px_por_pt: float, xs: List[float], fila: float,
                     inf: float, limite: float, espacio: float,
                     cuerpo: float,
                     limite_duro: Optional[float] = None,
                     cabezas: Optional[List[Tuple[float, float]]] = None,
                     solida=None) -> List[float]:
    """
    Línea base de cada número del sistema.

    Todos van en `fila` salvo los que ahí pisarían tinta. En una partitura
    apretada las notas agudas del sistema de abajo suben hasta casi tocar
    este, y no hay fila común que las libre todas; esos números, y solo
    esos, bajan o suben a su hueco libre más cercano dentro del hueco
    entre pentagramas, como haría un copista. Si dentro de `limite` (el
    tope de la fila) no hay sitio libre para uno, puede bajar hasta
    `limite_duro` (el pentagrama siguiente), pero solo si lo que le tapa es
    una nota: hay una de `cabezas` (x, y de la página) en su columna dentro
    del tope. Un número suelto más abajo se entiende; uno encima de una
    cabeza, no. Un matiz o una casilla de ensayo no justifican alejarlo.

    Un número tapado prueba, por orden: un sitio sin nada de tinta (puede
    subir hasta medio espacio del pentagrama, por encima de un matiz); uno
    donde solo pise líneas finas (`solida` es la página sin ellas); pasar
    del tope si lo tapa una nota; y, si nada vale, el de menos tinta.
    """
    if not xs:
        return []
    alto, margen = ALTO_CIFRA * cuerpo, FILA_MARGEN * espacio
    ventanas = _ventanas(a, px_por_pt, xs, cuerpo)
    en_fila = _tinta_en(a, px_por_pt, ventanas, fila, alto, margen)
    salida = [fila] * len(xs)
    chocan = [i for i, t in enumerate(en_fila) if t >= FILA_TINTA_MAX]
    if not chocan:
        return salida
    bases = _bases_posibles(inf, limite, espacio, cuerpo,
                            despegue=FILA_DESPEGUE_SUELTO)
    tintas = [_tinta_en(a, px_por_pt, ventanas, b, alto, margen) for b in bases]
    if solida is not None:
        ven_s = _ventanas(solida, px_por_pt, xs, cuerpo)
        tintas_s = [_tinta_en(solida, px_por_pt, ven_s, b, alto, margen)
                    for b in bases]
    extra: List[float] = []
    if limite_duro is not None and limite_duro > limite:
        tope = bases[-1] if bases else limite
        extra = [b for b in _bases_posibles(inf, limite_duro, espacio, cuerpo)
                 if b > tope + 1e-9]
    tintas_extra = [_tinta_en(a, px_por_pt, ventanas, b, alto, margen)
                    for b in extra]
    medio = ANCHO_CIFRA * cuerpo / 2.0 + 0.65 * espacio
    desde = inf + FILA_DESPEGUE * espacio + alto

    def nota_debajo(i: int) -> bool:
        return any(abs(hx - xs[i]) <= medio and inf < hy <= limite
                   for hx, hy in (cabezas or []))

    for i in chocan:
        libres = [(abs(b - fila), b) for b, t in zip(bases, tintas)
                  if t[i] < FILA_TINTA_MAX]
        if not libres and solida is not None:
            libres = [(abs(b - fila), b) for b, t in zip(bases, tintas_s)
                      if t[i] < FILA_TINTA_MAX]
        escapa = nota_debajo(i)
        if not libres and escapa:
            libres = [(abs(b - fila), b) for b, t in zip(extra, tintas_extra)
                      if t[i] < FILA_TINTA_MAX]
        if libres:
            salida[i] = min(libres)[1]
            continue
        # Sin hueco limpio (las adicionales de una nota aguda cruzan todo el
        # hueco): mejor pisar una línea fina que tapar la cabeza.
        # Las bases pegadas al pentagrama solo valen si están limpias: a
        # ciegas, por menos tinta, podrían pisar el borde de una cabeza.
        todas = (list(zip(bases + extra, tintas + tintas_extra)) if escapa
                 else list(zip(bases, tintas)))
        todas = [(b, t) for b, t in todas if b >= desde - 1e-9]
        opciones = [(round(t[i], 3), abs(b - fila), b) for b, t in todas]
        if opciones and min(opciones)[0] < en_fila[i]:
            salida[i] = min(opciones)[2]
    return salida


# Cuánto puede correrse un número de lado para no pisar un matiz, y cuánto
# blanco deja con el número vecino.
DESVIO_MAX = 0.75         # espacios
DESVIO_PASO = 0.25        # espacios
DESVIO_SEPARACION = 0.2   # espacios entre cifras vecinas, además de su ancho


def _desvios_x(solida, px_por_pt: float, xs: List[float], ys: List[float],
               espacio: float, cuerpo: float) -> List[float]:
    """
    Cuánto correr de lado cada número que, a su altura, sigue pisando una
    letra, una casilla o una cabeza (tinta de `solida`). Es el último
    recurso: un matiz alto pegado a la nota (la "f" cursiva) no deja sitio
    ni arriba ni abajo, pero sí al lado. Nunca más de `DESVIO_MAX` espacios
    ni tanto que se pegue al número vecino; si no hay hueco, 0.
    """
    if not xs:
        return []
    alto = ALTO_CIFRA * cuerpo
    sep = ANCHO_CIFRA * cuerpo + DESVIO_SEPARACION * espacio
    dx = [0.0] * len(xs)
    orden = sorted(range(len(xs)), key=lambda i: xs[i])
    pasos = int(round(DESVIO_MAX / DESVIO_PASO))
    candidatos = sorted((k * DESVIO_PASO * espacio * signo
                         for k in range(1, pasos + 1) for signo in (1, -1)),
                        key=lambda d: (abs(d), d < 0))

    def tinta(x: float, y: float) -> float:
        ven = _ventanas(solida, px_por_pt, [x], cuerpo)
        return float(_tinta_en(solida, px_por_pt, ven, y, alto, 0.0)[0])

    for pos, i in enumerate(orden):
        if tinta(xs[i], ys[i]) < FILA_TINTA_MAX:
            continue
        vecinos = [xs[j] + dx[j] for j in
                   (orden[pos - 1] if pos else None,
                    orden[pos + 1] if pos + 1 < len(orden) else None)
                   if j is not None and abs(ys[j] - ys[i]) < alto]
        for d in candidatos:
            x = xs[i] + d
            if any(abs(x - v) < sep for v in vecinos):
                continue
            if tinta(x, ys[i]) < FILA_TINTA_MAX:
                dx[i] = d
                break
    return dx


def _pentagramas_emparejados(todos, en_pagina: List[int],
                             y_sistemas: Optional[Dict[int, float]],
                             fy: float,
                             afinidad: Optional[List[List[float]]] = None
                             ) -> List[Tuple[float, float, float, float]]:
    """
    Un pentagrama por sistema de la página, en el orden de `en_pagina`.

    Los que tienen pareja en el PDF usan la suya; los que no, la posición
    que les da la recta del emparejamiento, que corrige la escala declarada
    por Audiveris con las parejas que sí hay. Lista vacía si no se puede.
    """
    if not y_sistemas or any(s not in y_sistemas for s in en_pagina):
        return []
    predichos = [y_sistemas[s] * fy for s in en_pagina]
    r = _emparejar_sistemas(predichos, todos, afinidad)
    if r is None:
        return []
    asign, a, b = r
    suyos = [todos[j] for j in asign if j is not None]
    mediana = lambda v: sorted(v)[len(v) // 2]
    alto = mediana([t[1] - t[0] for t in suyos])
    izq = mediana([t[2] for t in suyos])
    der = mediana([t[3] for t in suyos])
    salida = []
    for p, j in zip(predichos, asign):
        if j is not None:
            salida.append(tuple(todos[j]))
        else:
            sup = a * p + b
            salida.append((sup, sup + alto, izq, der))
    return salida


def _afinidad_pagina(pdf: Path, indice: int, giro: int, ancho_pt: float,
                     alto_pt: float, todos, en_pagina: List[int],
                     marcas: List[Marca], fx: float
                     ) -> Optional[List[List[float]]]:
    """
    La afinidad de `_afinidad` para una página: las x de las notas de cada
    sistema (escala de Audiveris, sin afinar) contra las cabezas dibujadas
    en cada pentagrama. Las cabezas salen de los glifos de texto si la
    partitura los tiene y, si no, de la imagen. None si no hay cabezas.
    """
    if not todos:
        return None
    altos = sorted(t[1] - t[0] for t in todos)
    espacio = altos[len(altos) // 2] / 4.0
    por_pent: List[List[float]] = [[] for _ in todos]
    glifos = _cabezas_texto(pdf, indice, giro, ancho_pt, alto_pt, espacio,
                            bandas=[(t[0], t[1]) for t in todos])
    if glifos:
        for hx, hy in glifos:
            # Al pentagrama más cercano en vertical, si no está lejísimos.
            k = min(range(len(todos)),
                    key=lambda k: abs(hy - (todos[k][0] + todos[k][1]) / 2))
            if abs(hy - (todos[k][0] + todos[k][1]) / 2) <= 6.0 * espacio:
                por_pent[k].append(hx)
    else:
        imagen = _cabezas_imagen(pdf, indice, todos, ancho_pt, alto_pt)
        for k, cabezas in imagen.items():
            por_pent[k] = [hx for hx, _hy in cabezas]
    if not any(por_pent):
        return None
    xs = [[m.x * fx for m in marcas if m.sistema == s] for s in en_pagina]
    return _afinidad(xs, por_pent, espacio)


def detectar_todos_pentagramas(pdf: Path, indice: int, alto_pt: float,
                               dpi: int = 150
                               ) -> List[Tuple[float, float, float, float]]:
    """
    Todos los pentagramas de la página, juntando lo que ve cada lectura.

    Una sola franja o un solo umbral se dejan pentagramas: el que tiene
    notas agudas que tapan la franja central, el que un texto oscurece...
    Y Audiveris no siempre los lee todos, así que tampoco sirve pedir un
    número exacto. Aquí se une lo de todas las lecturas: un pentagrama es
    de verdad si alguna lo ve con sus cinco líneas regulares. Cuando varias
    lo ven algo corrido (una línea adicional pegada), gana la posición que
    más lecturas repiten.
    """
    clave = ("todos", str(pdf), indice, round(alto_pt, 2), dpi)
    guardado = _CACHE_PENT.get(clave)
    if guardado is not None:
        return guardado

    cand = _candidatos_pentagramas(pdf, indice, alto_pt, dpi)
    if cand is None or not cand[3]:
        _CACHE_PENT[clave] = []
        return []

    todos = sorted(b for p in cand[3] for b in p)
    altos = sorted(inf - sup for sup, inf in todos)
    alto = altos[len(altos) // 2]
    grupos: List[List[Tuple[float, float]]] = []
    for b in todos:
        if not 0.77 * alto <= b[1] - b[0] <= 1.3 * alto:
            continue
        if grupos and b[0] - grupos[-1][0][0] < 0.6 * alto:
            grupos[-1].append(b)
        else:
            grupos.append([b])

    elegidos = []
    for g in grupos:
        votos = Counter((round(sup * 2) / 2, round(inf * 2) / 2) for sup, inf in g)
        sup, inf = max(votos.items(), key=lambda kv: (kv[1], -kv[0][0]))[0]
        elegidos.append((sup, inf))

    hallado = _con_extremos(cand, elegidos)
    _CACHE_PENT[clave] = hallado
    return hallado


# --- notas que el OMR se comió ----------------------------------------------

# Audiveris no siempre reconoce todas las notas de una pasaje rápida: si se
# salta una, esa nota no existe en el MusicXML y su número no aparece. Aquí
# la buscamos en la imagen —una cabeza sin número, dentro de un pentagrama
# medido, entre dos notas que sí existen— y leemos su altura de la posición
# vertical sobre el pentagrama (en clave de fa la línea inferior es Sol2).
# La x es la medida en el PDF. El número lo decide el solver con el resto de
# la secuencia y sale estampado en gris.


def _alteracion_armadura(letra: str, fifths: int) -> int:
    """Semitono que la armadura aplica a una letra (0, +1 o -1)."""
    if fifths < 0 and letra in "BEADGCF"[:min(-fifths, 7)]:
        return -1
    if fifths > 0 and letra in "FCGDAEB"[:min(fifths, 7)]:
        return 1
    return 0


def _midi_en_clave(y_pt: float, sup: float, inf: float,
                   clave: Tuple[str, int, int] = CLAVE_POR_DEFECTO,
                   fifths: int = 0) -> Optional[int]:
    """
    Altura escrita de una cabeza por su posición sobre el pentagrama.

    Antes esto daba por hecho que la clave era de fa. En una partitura con
    cambio a clave de do en 4ª —habitual en trombón— o en una particella en
    clave de sol, cada nota que hubiera que rescatar de la imagen salía
    varios grados equivocada.

    La armadura también cuenta: sin aplicarla, un Si bemol se lee como Si
    natural y la posición sale mal.
    """
    espacio = (inf - sup) / 4.0
    if espacio <= 0:
        return None
    k = round((inf - y_pt) / (espacio / 2.0))   # medio espacio = un grado
    midi = _midi_de_grado(_grado_linea_inferior(clave) + k, fifths)
    return midi if midi is not None and 20 <= midi <= 100 else None


def _midi_fa(y_pt: float, sup: float, inf: float,
             fifths: int = 0) -> Optional[int]:
    """Compatibilidad: clave de fa en 4ª."""
    return _midi_en_clave(y_pt, sup, inf, CLAVE_POR_DEFECTO, fifths)


def _cabezas(a, sup: float, inf: float, izq: float, der: float,
             escala_x: float, escala_y: float) -> List[Tuple[float, float]]:
    """
    [(x, y)] en puntos de las cabezas de la banda de un pentagrama.

    Se quitan primero las cinco líneas (tinta continua de lado a lado) y
    después, dentro de cada tramo de tinta, se separan los bloques verticales:
    una cabeza es un bloque grueso, y las plicas y las banderas quedan en
    bloques aparte porque entre medias hay una columna de dos píxeles. De los
    bloques con forma de cabeza se queda el más cercano al centro del
    pentagrama, que es la nota; los demás son adornos.
    """
    import numpy as np

    espacio_px = ((inf - sup) / 4.0) * escala_y
    if espacio_px <= 0:
        return []
    y0 = max(int(sup * escala_y - 0.75 * espacio_px), 0)
    y1 = min(int(inf * escala_y + 0.75 * espacio_px) + 1, a.shape[0])
    x0 = max(int(izq * escala_x), 0)
    x1 = min(int(der * escala_x) + 1, a.shape[1])
    if y1 <= y0 or x1 <= x0:
        return []

    tinta = a[y0:y1, x0:x1] < umbral_tinta(a[y0:y1, x0:x1])
    if not tinta.any():
        return []
    cuerpo = tinta & ~(tinta.sum(axis=1) > 0.55 * tinta.shape[1])[:, None]

    cols = np.flatnonzero(cuerpo.any(axis=0))
    if not cols.size:
        return []
    trozos, inicio, prev = [], cols[0], cols[0]
    for c in cols[1:]:
        if c - prev > 5:
            trozos.append([inicio, prev])
            inicio = c
        prev = c
    trozos.append([inicio, prev])

    # Una cabeza con su siniestra o su armónico pegados es un solo trazo.
    unidos = []
    for t in trozos:
        if unidos and t[0] - unidos[-1][1] < 0.5 * espacio_px:
            unidos[-1][1] = t[1]
        else:
            unidos.append(t)

    centro = (sup + inf) / 2.0 * escala_y - y0
    salidas = []
    for ini, fin in unidos:
        ancho = fin - ini + 1
        if not 0.45 * espacio_px <= ancho <= 2.2 * espacio_px:
            continue
        trozo = cuerpo[:, ini:fin + 1]
        pes = trozo.sum(axis=1)
        if not pes.size or pes.max() == 0:
            continue

        # Bloques verticales: la plica (dos píxeles) separa la cabeza de lo
        # que tenga encima (bandera, ligadura, otro bloque).
        corte = max(2.0, 0.3 * pes.max())
        bloques, actual = [], None
        for y in range(len(pes)):
            if pes[y] > corte:
                actual = [y, y] if actual is None else [actual[0], y]
            elif actual is not None:
                bloques.append(actual)
                actual = None
        if actual is not None:
            bloques.append(actual)

        # La línea del pentagrama se come la fila donde se apoya la cabeza:
        # los trozos resultantes son la misma nota. Un acorde ocupa bloques
        # enteros en espacios distintos, así que solo se une si hay un
        # esquirla (la mitad partida por la línea).
        unidas = []
        for b in bloques:
            if (unidas and b[0] - unidas[-1][1] - 1 <= 2
                    and min(unidas[-1][1] - unidas[-1][0] + 1,
                            b[1] - b[0] + 1) < 0.5 * espacio_px):
                unidas[-1][1] = b[1]
            else:
                unidas.append(b)
        bloques = unidas

        buenos = []
        for ya, yb in bloques:
            alto = yb - ya + 1
            if not 0.4 * espacio_px <= alto <= 1.5 * espacio_px:
                continue
            sub = trozo[ya:yb + 1]
            colsn = int(sub.any(axis=0).sum())
            if not 0.45 * espacio_px <= colsn <= 2.2 * espacio_px:
                continue
            filas_sub = sub.sum(axis=1)
            # Silencios de blanco y de negra: rectángulos cuyos renglones
            # miden todos lo mismo. La cabeza es un óvalo y va estrechando.
            if (filas_sub >= 0.85 * filas_sub.max()).mean() >= 0.75:
                continue
            ys, xs = np.nonzero(sub)
            if not xs.size:
                continue
            buenos.append((ya, yb, xs.mean(), ys.mean(), colsn))

        if not buenos:
            continue
        # El bloque con forma de cabeza más cerca del centro del pentagrama
        # es la nota; los otros son banderas o ligas de la misma plica.
        ya, yb, lx, ly, colsn = min(
            buenos, key=lambda b: abs((b[0] + b[1]) / 2 - centro))
        salidas.append(((x0 + ini + lx) / escala_x,
                        (y0 + ya + ly) / escala_y, colsn / escala_x))
    return salidas


def _texto_pagina(lector, pagina: int, alto_pt: float,
                  orig_x: float = 0.0, cima: Optional[float] = None
                  ) -> List[Tuple[float, float, str]]:
    """[(x, y, run)] en puntos (y de arriba abajo) del texto de una página.

    `orig_x` y `cima` son los bordes izquierdo y superior de la caja que se
    recorta al mostrar: las coordenadas salen relativas a ella, que es la que
    se renderiza y sobre la que medimos los pentagramas.
    """
    if cima is None:
        cima = alto_pt
    salida: List[Tuple[float, float, str]] = []
    try:
        def _vis(texto, cm, tm, fd, fs):
            if not texto or not texto.strip():
                return
            x = cm[0] * tm[4] + cm[2] * tm[5] + cm[4]
            y = cm[1] * tm[4] + cm[3] * tm[5] + cm[5]
            salida.append((x - orig_x, cima - y, texto.strip()))

        lector.pages[pagina].extract_text(visitor_text=_vis)
    except Exception:  # noqa: BLE001
        return []
    return salida


def _fuente_de_cabezas(por_fuente: Dict[str, List[Tuple[float, float]]],
                       bandas: List[Tuple[float, float]],
                       espacio: float) -> Optional[str]:
    """
    La fuente cuyos glifos se reparten por la rejilla de medio espacio de
    los pentagramas.

    Elegir por mayoría fallaba con letra cantada: hay más sílabas que
    cabezas. Las cabezas se sientan en líneas o espacios (`(inf - y)` es
    múltiplo de medio espacio) cerca de su pentagrama, y a muchas alturas
    distintas, una por nota. La letra puede caer en la rejilla por
    casualidad, pero toda a la misma altura en cada sistema. Por eso se
    cuentan casillas distintas ocupadas (pentagrama, paso), no glifos.
    Solo opinan las fuentes con al menos 12 glifos; None si ninguna ocupa
    ninguna casilla. Empate: la de más glifos.
    """
    if espacio <= 0:
        return None
    medio = espacio / 2.0
    mejor, puntos_mejor = None, (0, 0)
    for fuente, puntos in por_fuente.items():
        if len(puntos) < 12:
            continue
        casillas = set()
        for _x, y in puntos:
            for k, (sup, inf) in enumerate(bandas):
                if sup - 4 * espacio <= y <= inf + 4 * espacio:
                    r = (inf - y) / medio
                    if abs(r - round(r)) <= 0.2:
                        casillas.add((k, round(r)))
                    break
        nota = (len(casillas), len(puntos))
        if casillas and nota > puntos_mejor:
            mejor, puntos_mejor = fuente, nota
    return mejor


def _a_vista(cxu: float, cyu: float, giro: int, ancho_u: float,
             alto_u: float) -> Tuple[float, float]:
    """Un punto del espacio de usuario de pdfium (y hacia arriba) a la vista."""
    if giro == 90:
        return cyu, cxu
    if giro == 270:
        return ancho_u - cyu, alto_u - cxu
    if giro == 180:
        return ancho_u - cxu, cyu
    return cxu, alto_u - cyu


def _cabezas_texto(pdf: Path, indice: int, giro: int, ancho_pt: float,
                   alto_pt: float, espacio: float,
                   bandas: Optional[List[Tuple[float, float]]] = None
                   ) -> Optional[List[Tuple[float, float]]]:
    """
    Centros de las cabezas de nota de la página, en coordenadas de la vista
    (x a la derecha, y hacia abajo). None si no se reconoce la fuente.

    Una cabeza es un glifo tan alto como un espacio de pentagrama y más o
    menos cuadrado. No miramos el nombre ni el carácter: así vale para
    cualquier fuente (Opus, Anastasia, Sibelius) y cualquier orientación, y no
    se cuelan silencios, claves ni cifras (altos y estrechos todos ellos).
    Con `bandas` (los pentagramas de la página en la vista, `(sup, inf)`)
    gana la fuente cuyos glifos cuadran con ellos; sin ellas, la que más
    glifos así acumula.
    """
    if espacio <= 0:
        return None

    if giro in (90, 270):
        ancho_u, alto_u = alto_pt, ancho_pt
    else:
        ancho_u, alto_u = ancho_pt, alto_pt

    por_fuente: Dict[str, List[Tuple[float, float]]] = {}
    try:
        with pdfium_seguro.abrir(pdf) as doc:
            tp = doc[indice].get_textpage()
            for i in range(tp.count_chars()):
                b = tp.get_charbox(i)
                w, h = b[2] - b[0], b[3] - b[1]
                if h <= 0 or not (CABEZA_ALTO_MIN * espacio <= h
                                  <= CABEZA_ALTO_MAX * espacio):
                    continue
                if not CABEZA_RAZON_MIN <= w / h <= CABEZA_RAZON_MAX:
                    continue
                por_fuente.setdefault(pdfium_seguro.fuente(tp, i), []).append(
                    _a_vista((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0,
                             giro, ancho_u, alto_u))
    except Exception:  # noqa: BLE001
        return None

    grupos = {f: v for f, v in por_fuente.items() if len(v) >= 12}
    if not grupos:
        return None    # no reconocemos la fuente: no filtramos nada
    elegida = _fuente_de_cabezas(grupos, bandas, espacio) if bandas else None
    if elegida is None:
        elegida = max(grupos, key=lambda f: len(grupos[f]))
    return list(grupos[elegida])


def _alfabeto_de_cabezas(doc, pagina: int, espacio: float,
                         bandas: Optional[List[Tuple[float, float]]] = None
                         ) -> set:
    """
    Qué caracteres dibujan las cabezas de nota en esta página.

    Se agrupan los glifos por fuente quedándose con los que tienen pinta de
    cabeza —alto de un espacio de pentagrama, más o menos cuadrados— y gana
    la fuente que más acumule, que es la de música. Los silencios, las
    cifras de compás y las alteraciones son altos y estrechos, y las letras
    del texto no dan esa proporción, así que se caen solas. Con `bandas`
    (pentagramas de la página en la vista, `(sup, inf)`, como los da
    `detectar_pentagramas`) gana la fuente que cuadra con ellos.

    `doc` viene de `pdfium_seguro.abrir` y se usa dentro de ese bloque.
    """
    if espacio <= 0:
        return set()

    try:
        hoja = doc[pagina]
        giro = hoja.get_rotation() % 360
        ancho_v, alto_v = hoja.get_size()
        tp = hoja.get_textpage()
    except Exception:  # noqa: BLE001
        return set()
    ancho_u, alto_u = ((alto_v, ancho_v) if giro in (90, 270)
                       else (ancho_v, alto_v))

    por_fuente: Dict[str, Counter] = {}
    posiciones: Dict[str, List[Tuple[float, float]]] = {}
    try:
        for i in range(tp.count_chars()):
            b = tp.get_charbox(i)
            w, h = b[2] - b[0], b[3] - b[1]
            if h <= 0 or not (CABEZA_ALTO_MIN * espacio <= h
                              <= CABEZA_ALTO_MAX * espacio):
                continue
            if not CABEZA_RAZON_MIN <= w / h <= CABEZA_RAZON_MAX:
                continue
            ch = tp.get_text_range(i, 1)
            if not ch or not ch.strip():
                continue
            fuente = pdfium_seguro.fuente(tp, i)
            por_fuente.setdefault(fuente, Counter())[ch] += 1
            posiciones.setdefault(fuente, []).append(_a_vista(
                (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0,
                giro, ancho_u, alto_u))
    except Exception:  # noqa: BLE001
        return set()
    finally:
        try:
            tp.close()
        except Exception:  # noqa: BLE001
            pass

    buenas = {f: c for f, c in por_fuente.items() if sum(c.values()) >= 12}
    if not buenas:
        return set()
    elegida = (_fuente_de_cabezas({f: posiciones[f] for f in buenas},
                                  bandas, espacio)
               if bandas else None)
    if elegida is None:
        elegida = max(buenas, key=lambda f: sum(buenas[f].values()))
    return set(buenas[elegida])


def _fantasmas(pdf: Path, registros: List[dict], descansos: List[dict],
               sistemas: List[dict],
               sistemas_pagina: Dict[int, List[int]],
               ancho_pagina: float, modo: str,
               semitonos: int = 0,
               solo_en: Optional[List[dict]] = None
               ) -> List[Tuple[int, dict]]:
    """
    Notas que están en el PDF pero no en el MusicXML.

    Con `solo_en` (compases cortos: pagina, sistema, x0, x1 en décimas del
    MusicXML) solo se buscan dentro de ellos. Ahí sí falta algo seguro, así
    que basta el glifo de cabeza aunque la imagen no confirme la mancha
    (una blanca es hueca y la detección por imagen no la ve).

    Devuelve [(índice donde insertar, registro)] ya ordenado para que quien
    llame pueda insertarlos con `list.insert` sin renumerar nada.

    VA APAGADO POR DEFECTO, y conviene saber por qué. Medido sobre dos
    partituras reales —una de Capella y otra de otro editor— Audiveris no
    se había dejado ni una nota, así que este rescate no tenía nada que
    rescatar: lo único que aportó fueron de cuatro a diez números
    inventados por partitura, encima de cosas que no son notas.

    El caso típico es el "3" de un tresillo. Es un glifo de la fuente
    musical, mide como una cabeza y hasta cae en la rejilla de medios
    espacios del pentagrama, así que no hay forma barata de distinguirlo
    por su forma. Se le inventaba una nota al lado de otra que ya tenía su
    número, y salían dos cifras pegadas.

    Un número de más es peor que uno de menos: el que falta se ve, y se
    añade en dos segundos en la pantalla de repaso; el que sobra se lee
    como bueno y se toca. Por eso esto solo se enciende a petición.
    """
    try:
        import numpy as np
        from pypdf import PdfReader
    except ImportError:
        return []
    if not registros or not sistemas:
        return []

    lector = PdfReader(str(pdf))
    salida: List[Tuple[int, dict]] = []
    paginas = min(len(lector.pages), pdfium_seguro.contar_paginas(pdf))
    for pagina in range(paginas):
        en_pagina = sistemas_pagina.get(pagina)
        if not en_pagina:
            continue
        pag = lector.pages[pagina]
        caja = pag.cropbox or pag.mediabox
        ancho_pt, alto_pt = float(caja.width), float(caja.height)
        rotado = int(pag.get("/Rotate") or 0) % 180 == 90
        if rotado:
            ancho_pt, alto_pt = alto_pt, ancho_pt

        # Texto visible: sirve para vetar silencios, cifras y demás blobs
        # que se parecen a una cabeza. Con rotación no traducimos bien las
        # coordenadas y dejamos el comportamiento de antes.
        glifos = [] if rotado else _texto_pagina(
            lector, pagina, alto_pt,
            float(caja.left), float(caja.top))

        pent = detectar_pentagramas(pdf, pagina, alto_pt,
                                    esperados=len(en_pagina))
        if len(pent) != len(en_pagina):
            continue    # sin medición fiable no inventamos nada
        a = _pagina_gris(pdf, pagina, 150)
        if a is None:
            continue
        escala_x = a.shape[1] / ancho_pt
        escala_y = a.shape[0] / alto_pt
        fx = ancho_pt / ancho_pagina

        # Alfabeto de cabeza de toda la página: qué caracteres se usan
        # para dibujar las cabezas de nota (œ, ˙, w... según la fuente).
        #
        # Antes esto exigía que la fuente se llamara "Opus" y que el
        # glifo midiera entre 4,3 y 6,3 puntos. Opus es la de Sibelius:
        # con MuseScore, Finale o Dorico la lista salía vacía, y con un
        # pentagrama de otro tamaño también. Sin esa lista no hay forma
        # de saber cuántas notas hay dibujadas, y entonces el rescate se
        # inventa duplicados sobre notas que ya tenían su número.
        #
        # Ahora no se mira el nombre de nada: una cabeza es un glifo tan
        # alto como un espacio de pentagrama y más o menos cuadrado, y
        # la fuente buena es la que más acumula. Vale para cualquier
        # editor y cualquier tamaño de pentagrama.
        espacio_pag = ((pent[0][1] - pent[0][0]) / 4.0) if pent else 0.0
        with pdfium_seguro.abrir(pdf) as doc:
            forma: set = _alfabeto_de_cabezas(
                doc, pagina, espacio_pag,
                bandas=[(t[0], t[1]) for t in pent])

        for k, s in enumerate(en_pagina):
            sup, inf, izq, der = pent[k]
            espacio = (inf - sup) / 4.0
            if espacio <= 0:
                continue
            tramo = (sistemas[s]["x_ini"], sistemas[s]["x_fin"])
            factor = 0.0
            if tramo[1] > tramo[0] and der > izq:
                f = (der - izq) / (tramo[1] - tramo[0])
                if 0.8 <= f / fx <= 1.25:
                    factor = f

            def a_pt(xd: float, tramo=tramo, factor=factor,
                     izq=izq, fx=fx) -> float:
                return izq + (xd - tramo[0]) * factor if factor else xd * fx

            xs = sorted(
                (a_pt(registros[i]["x"]), i)
                for i, r in enumerate(registros)
                if r["pagina"] == pagina and r["sistema"] == s
                and r.get("x") is not None)
            if len(xs) < 2:
                continue

            # Dónde caen los silencios de este sistema, en puntos: un
            # descanso no lleva número y no debe parecer nota olvidada.
            reposo = []
            for d in descansos:
                if d["pagina"] != pagina or d["sistema"] != s:
                    continue
                origen = (d["x_medida"] if modo == "medida"
                          else d["x_sistema"] if modo == "sistema"
                          else 0.0)
                reposo.append(a_pt(origen + d["dx"] + MEDIA_CABEZA))

            cabezas = _cabezas(a, sup, inf, izq, der, escala_x, escala_y)

            # Caracteres que salen en las posiciones de nota del OMR (las
            # de xs): sus cabezas y adornos. Cualquier blob que en el PDF
            # cargue SOLO texto de otro tipo (silencios, cifras,
            # alteraciones) es un falso positivo: una nota de verdad lleva
            # al lado uno de estos signos. Se cuenta por posición de nota,
            # no por detección: _cabezas devuelve pocas y dejaría el
            # alfabeto vacío justo donde más falta hace.
            cefalo = Counter()
            for nx, _ in xs:
                for gx, gy, run in glifos:
                    if abs(gx - nx) <= 4 and sup - espacio <= gy <= inf + espacio:
                        cefalo[run] += 1
            cefalo = {r for r, n in cefalo.items() if n >= 2}
            cefalo |= forma

            # Antes de decidir qué nota falta, hay que poner las que ya
            # tenemos donde de verdad están.
            #
            # Las coordenadas del OMR vienen de sumar anchos de compás y
            # pueden estar corridas varios espacios. Comparar cabezas
            # dibujadas contra coordenadas corridas hace que notas que SÍ
            # tienen número parezcan olvidadas: se les añade otro y salen
            # dos cifras pegadas sobre la misma nota. Y encima esos
            # duplicados descuadran la cuenta que luego necesita el
            # estampado para emparejar números y cabezas uno a uno, así
            # que el desajuste original tampoco se corrige. Un fallo
            # alimentando al otro.
            #
            # El desplazamiento se estima con las cabezas reconocidas por
            # la fuente y el tamaño del glifo, que es lo único que no
            # depende de dónde creamos que están las notas.
            referencia = sorted(
                gx for gx, gy, run in glifos
                if run in forma and sup - 3.5 * espacio <= gy
                <= inf + 3.5 * espacio)
            # Solo la lista por fuente está completa: es todo lo que hay
            # dibujado con el glifo de cabeza. La detección por imagen
            # devuelve candidatos sueltos, así que sirve para estimar el
            # corrimiento pero no para contar.
            completa = bool(referencia)
            if not referencia:
                referencia = sorted(cx for cx, _cy, _a in cabezas)
            corrimiento = _desplazamiento_comun(
                [nx for nx, _ in xs], referencia, espacio)
            if corrimiento:
                xs = [(nx + corrimiento, i) for nx, i in xs]
                # Los silencios salen del mismo MusicXML y arrastran el
                # mismo desvío: sin corregirlos, el veto de "aquí hay un
                # silencio" apunta al sitio equivocado.
                reposo = [rx + corrimiento for rx in reposo]

            # No puede haber más notas olvidadas que la diferencia entre
            # las cabezas dibujadas y las notas leídas. Si hay tantas
            # cabezas como notas, no falta ninguna por definición, y
            # cualquier "hallazgo" es una nota que ya tiene su número
            # con la coordenada corrida. Contar es más de fiar que
            # comparar distancias cuando las distancias son el problema.
            tope = None
            if completa and len(referencia) >= len(xs):
                tope = len(referencia) - len(xs)
                if tope == 0:
                    continue

            # Cabezas que el OMR no leyó pero sí están dibujadas: glifos de
            # cabeza que no caen sobre ninguna nota del MusicXML. En pasajes
            # densos (notas con plica unida) la detección por imagen se
            # pierde, pero el glifo de texto está siempre. Solo se usa si la
            # partitura trae texto (alfabeto no vacío).
            glifos_cab = []
            if glifos and cefalo:
                tol = max(3.5, 1.3 * espacio)
                for gx, gy, run in glifos:
                    if run not in cefalo:
                        continue
                    # Una cabeza reconocida por forma puede ir varias líneas
                    # por encima o debajo del pentagrama (notas con líneas
                    # adicionales); las de alfabeto local van más ajustadas.
                    margen = 3.5 * espacio if run in forma else 1.5 * espacio
                    if not sup - margen <= gy <= inf + margen:
                        continue
                    if any(abs(gx - nx) <= tol for nx, _ in xs):
                        continue    # ya lleva número
                    glifos_cab.append((gx, gy, 1.2 * espacio))
            # Tinta con forma de cabeza, antes de que los glifos se
            # coman los blobs que coinciden con ellos: es la prueba que
            # se le pide a un glifo para poder inventar una nota.
            blobs = [(c[0], c[1]) for c in cabezas]

            # El glifo es prueba directa de una nota: si un blob de imagen
            # cae justo encima, sobra (la plica o la barra lo desplazan y
            # el blob acababa vetado, perdiendo la nota). Manda el glifo.
            cabezas = [
                c for c in cabezas
                if not any(abs(c[0] - gx) <= 0.9 * espacio
                           and abs(c[1] - gy) <= 1.0 * espacio
                           for gx, gy, _ in glifos_cab)]
            n_px = len(cabezas)
            cabezas = cabezas + glifos_cab

            # Los candidatos más lejanos de cualquier nota ya leída son
            # los que más pinta tienen de ser notas olvidadas de verdad,
            # así que si hay tope se gastan en ellos primero.
            if tope is not None and xs:
                orden = sorted(
                    range(len(cabezas)),
                    key=lambda k: -min(abs(cabezas[k][0] - nx)
                                       for nx, _ in xs))
                cabezas = [cabezas[k] for k in orden]
                n_px = sum(1 for k in orden if k < n_px)
            por_sistema: List[float] = []

            tramos = None
            if solo_en is not None:
                # Mismo corrimiento que las notas: los tramos salen del
                # mismo MusicXML.
                corre = corrimiento or 0.0
                tramos = [(a_pt(c["x0"]) + corre - 0.5 * espacio,
                           a_pt(c["x1"]) + corre + 0.5 * espacio)
                          for c in solo_en
                          if c["pagina"] == pagina and c["sistema"] == s]
                if not tramos:
                    continue

            for n, (cx, cy, ancho) in enumerate(cabezas):
                de_glifo = n >= n_px
                if tramos is not None and not any(
                        x0 <= cx <= x1
                        for x0, x1 in tramos):
                    continue
                # En columna (clave, puntos de repetición...) no es nota:
                # dos cabezas de verdad nunca quedan tan pegadas en x.
                if not de_glifo and any(abs(cx - ox) < 0.6 * espacio
                                        and abs(cy - oy) > 0.8 * espacio
                                        for m, (ox, oy, _) in enumerate(cabezas)
                                        if m != n):
                    continue
                if any(abs(cx - nx) < 0.8 * espacio for nx, _ in xs):
                    continue    # ya lleva número
                # Donde el OMR leyó un silencio no hay nota, venga el
                # candidato de un blob de imagen o de un glifo. Antes
                # esto solo se comprobaba para los blobs, y los glifos
                # se colaban enteros.
                # Salvo que ahí esté dibujado el glifo de cabeza: un
                # silencio se dibuja con su propio glifo, así que una
                # cabeza en ese sitio es una nota que el OMR leyó como
                # silencio (1578: blancas leídas como corcheas de
                # silencio). El silencio es el error, no la cabeza.
                if any(abs(cx - rx) < 0.8 * espacio for rx in reposo) \
                        and not any(
                            run in forma
                            and abs(gx - cx) <= 0.5 * espacio
                            and abs(gy - cy) <= 0.5 * espacio
                            for gx, gy, run in glifos):
                    continue    # hay un silencio ahí: no es una nota
                # Para INVENTAR una nota no basta con el glifo: tiene
                # que haber también tinta con forma de cabeza. Un "3"
                # de tresillo es un glifo de la fuente musical del
                # tamaño de una cabeza, pero dibujado es un trazo fino
                # y la detección por imagen no lo confunde.
                if de_glifo and blobs and tramos is None and not any(
                        abs(cx - bx) <= 1.0 * espacio
                        and abs(cy - by) <= 1.2 * espacio
                        for bx, by in blobs):
                    continue
                # Si hay texto en la imagen, el blob tiene que llevar al
                # lado un glifo de cabeza; si solo hay silencio/cifra es
                # tinta de esas y no una nota olvidada.
                if not de_glifo:
                    vecinos = [run for gx, gy, run in glifos
                               if abs(gx - cx) <= 4 and abs(gy - cy) <= 4]
                    if vecinos and cefalo and not (set(vecinos) & cefalo):
                        continue
                b = next((t for t in range(len(xs) - 1)
                          if xs[t][0] < cx < xs[t + 1][0]), None)
                if b is not None:
                    (xa, ia), (xb, ib) = xs[b], xs[b + 1]
                    frac = min(max((cx - xa) / (xb - xa), 0.0), 1.0)
                    ra, rb = registros[ia], registros[ib]
                    offset = (ra["offset"]
                              + (rb["offset"] - ra["offset"]) * frac)
                    dur = ra["duracion"] + (
                        (rb["duracion"] - ra["duracion"]) * frac)
                    ancla = ib
                elif cx > xs[-1][0]:
                    # Tras el último número: nota final del sistema que
                    # el OMR no leyó (zonas sin número en los bordes).
                    if not de_glifo and cx >= der - 0.35 * espacio:
                        continue    # barra final o puntos de repetición
                    ancla = xs[-1][1] + 1
                    ra = rb = registros[xs[-1][1]]
                    offset = ra["offset"] + ra["duracion"]
                    dur = ra["duracion"]
                elif (ancho >= 0.75 * espacio and cx <= xs[0][0]
                      and cx > izq + 1.2 * espacio):
                    # Antes del primer número; ancho de cabeza para no
                    # confundir con la bemol de la armadura (más estrecha).
                    ancla = xs[0][1]
                    ra = rb = registros[ancla]
                    offset = max(ra["offset"] - ra["duracion"], 0.0)
                    dur = ra["duracion"]
                else:
                    continue    # sin vecinos que la enmarquen: mejor no
                midi = _midi_en_clave(cy, sup, inf,
                                      rb.get("clave", CLAVE_POR_DEFECTO),
                                      rb.get("fifths", 0))
                if midi is None:
                    continue
                midi += semitonos
                x = tramo[0] + (cx - izq) / factor if factor else cx / fx
                if tope is not None:
                    if len(por_sistema) >= tope:
                        continue
                    por_sistema.append(cx)
                salida.append((ancla, {
                    "midi": midi,
                    "midi_escrito": midi - semitonos,
                    "clave": rb.get("clave", CLAVE_POR_DEFECTO),
                    "offset": offset,
                    "duracion": dur,
                    "pagina": pagina,
                    "dx": x - rb["x_medida"] - MEDIA_CABEZA,
                    "x_medida": rb["x_medida"],
                    "x_sistema": rb["x_sistema"],
                    "sistema": s,
                    "y": sistemas[s]["y_numeros"],
                    "x": x,
                    "estimada": True,
                }))
        # Fin del bucle de sistemas de esta página.

    # Demasiadas "notas" para ser verdad: no confiamos en la detección y no
    # tocamos nada (las lecturas normales siguen intactas).
    if not salida or len(salida) > max(3, int(0.3 * len(registros))):
        return []
    por_ancla: Dict[int, List[dict]] = {}
    for ancla, g in salida:
        por_ancla.setdefault(ancla, []).append(g)
    return [(ancla, g) for ancla in sorted(por_ancla, reverse=True)
            for g in sorted(por_ancla[ancla], key=lambda g: -g["x"])]


def hoja_de_marcas(diag: List[dict]) -> dict:
    """
    Los números ya colocados, listos para editarlos y volver a estamparlos.

    Es lo que separa el repaso a mano de todo lo anterior. Una vez
    estampada la partitura, lo que queda es una lista de "en esta página,
    en este punto, este número, de este tamaño". Para corregir a mano no
    hace falta volver a reconstruir nada desde el MusicXML: basta con tocar
    esa lista y dibujarla otra vez. Y como las coordenadas ya están en
    puntos de la página tal como se ve, es justo lo que el navegador
    necesita para pintarlas encima de la imagen.

    Se guardan también las bandas de los pentagramas, para que al añadir un
    número a mano se pueda deducir la altura de la nota por dónde se ha
    pinchado y ofrecer solo las posiciones que existen para esa nota.
    """
    paginas = []
    for f in diag:
        if "alto_pt" not in f:
            continue
        numeros = []
        for n in f.get("notas", []):
            if n["estado"].startswith("descartada"):
                continue
            numeros.append({
                "x": round(n["x"], 2),
                "y": round(n["y"], 2),
                "texto": n["texto"],
                "sistema": n["sistema"],
                "confianza": n.get("confianza", 1.0),
                "cuerpo": round(n.get("cuerpo", 0.0), 2),
                "estimada": n.get("estimada", False),
                "a_mano": False,
            })
        numeros.sort(key=lambda n: (n["sistema"], n["x"]))
        paginas.append({
            "pagina": f["pagina"],
            "giro": f["giro"],
            "ancho_pt": f["ancho_pt"],
            "alto_pt": f["alto_pt"],
            "espacio": f.get("espacio", 0.0),
            "pentagramas": f.get("pentagramas", []),
            "sistemas": (plano_sistemas(f)),
            "numeros": numeros,
        })
    return {"version": 1, "paginas": paginas}


def revisar_hoja(hoja: dict, anterior: dict) -> dict:
    """
    La hoja de marcas con las correcciones del repaso a mano.

    Se fía de las correcciones, pero no de la geometría. El navegador puede
    mandar los números que quiera y donde quiera dentro de la página, que es
    justo el sentido de poder corregir a mano. Lo que no puede es cambiar el
    tamaño de la hoja ni inventarse páginas: eso se coge de lo que ya había.

    Una página que no viene se queda como estaba: callarse una página no es
    borrarla. Para vaciarla se manda con `numeros: []`. Si la petición está
    mal formada, ValueError y no se toca nada.
    """
    paginas = hoja.get("paginas") if isinstance(hoja, dict) else None
    if not isinstance(paginas, list):
        raise ValueError("falta la lista de páginas")
    previas = {p["pagina"]: p for p in anterior.get("paginas", [])}
    corregidas: Dict[int, dict] = {}
    for pag in paginas:
        if (not isinstance(pag, dict) or not isinstance(pag.get("pagina"), int)
                or pag["pagina"] not in previas):
            raise ValueError("una de las páginas no existe en este trabajo")
        if not isinstance(pag.get("numeros"), list):
            raise ValueError("la página %s no trae su lista de números"
                             % pag["pagina"])
        previa = previas[pag["pagina"]]
        numeros = []
        for n in pag["numeros"][:4000]:
            texto = str(n.get("texto") or "").strip()[:4]
            if not texto:
                continue    # borrar un número es dejarlo sin texto
            try:
                x, y = float(n["x"]), float(n["y"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (0 <= x <= previa["ancho_pt"] and 0 <= y <= previa["alto_pt"]):
                continue
            numeros.append({
                "x": round(x, 2), "y": round(y, 2), "texto": texto,
                "sistema": int(n.get("sistema", 0)),
                "confianza": min(max(float(n.get("confianza", 1.0)), 0.0), 1.0),
                "cuerpo": round(float(n.get("cuerpo") or 0.0), 2),
                "estimada": bool(n.get("estimada")),
                "a_mano": bool(n.get("a_mano")),
            })
        corregidas[pag["pagina"]] = dict(previa, numeros=numeros)
    return {"version": anterior.get("version", 1),
            "paginas": [corregidas.get(p["pagina"], p)
                        for p in anterior.get("paginas", [])]}


def plano_sistemas(ficha: dict) -> List[int]:
    """Qué sistemas hay en esta página, en el mismo orden que sus bandas."""
    vistos = []
    for n in ficha.get("notas", []):
        if n["sistema"] not in vistos:
            vistos.append(n["sistema"])
    return sorted(vistos)


def estampar_resueltas(pdf_original: Path, pdf_salida: Path,
                       hoja: dict) -> int:
    """
    Dibuja una hoja de marcas tal cual, sin recalcular nada.

    Es el camino de vuelta del repaso a mano: el usuario corrige lo que
    haga falta en el navegador y esto lo vuelve a estampar. Lo que no se
    tocó sale exactamente igual que antes, porque las coordenadas son las
    mismas; no hay forma de que corregir un número mueva otro.
    """
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas

    lector = PdfReader(str(pdf_original))
    escritor = PdfWriter()
    por_pagina = {p["pagina"]: p for p in hoja.get("paginas", [])}

    puestas = 0
    for indice, pagina in enumerate(lector.pages):
        datos = por_pagina.get(indice)
        if datos and datos.get("numeros"):
            caja = pagina.cropbox or pagina.mediabox
            ancho_caja, alto_caja = float(caja.width), float(caja.height)
            orig_x, orig_y = float(caja.left), float(caja.bottom)
            giro = int(pagina.get("/Rotate") or 0) % 360
            alto_pt = datos["alto_pt"]
            por_defecto = max(datos.get("espacio", 5.0) * 2.0, 4.0)

            buffer = BytesIO()
            lienzo = canvas.Canvas(buffer, pagesize=(
                float(pagina.mediabox.width), float(pagina.mediabox.height)))
            for n in datos["numeros"]:
                texto = str(n.get("texto") or "").strip()
                if not texto:
                    continue
                x_hoja, y_hoja = a_hoja(float(n["x"]), float(n["y"]), giro,
                                        ancho_caja, alto_caja, alto_pt,
                                        orig_x, orig_y)
                conf = float(n.get("confianza", 1.0))
                # Lo corregido a mano es lo más fiable que hay aquí: va en
                # negro aunque viniera de un número gris.
                if n.get("a_mano"):
                    conf = 1.0
                lienzo.saveState()
                lienzo.translate(x_hoja, y_hoja)
                if giro:
                    lienzo.rotate(giro)
                lienzo.setFillGray(min(max(1.0 - conf, 0.0), 1.0) * 0.72)
                lienzo.setFont("Helvetica", float(n.get("cuerpo") or 0)
                               or por_defecto)
                lienzo.drawCentredString(0, 0, texto)
                lienzo.restoreState()
                puestas += 1
            lienzo.save()
            buffer.seek(0)
            pagina.merge_page(PdfReader(buffer).pages[0])
        escritor.add_page(pagina)

    with open(pdf_salida, "wb") as f:
        escritor.write(f)
    return puestas


def altura_en_punto(hoja_pagina: dict, x: float, y: float,
                    clave=CLAVE_POR_DEFECTO, fifths: int = 0):
    """
    Qué nota hay donde el usuario ha pinchado, y en qué pentagrama.

    Sirve para que al añadir un número a mano no haya que adivinarlo: se
    mira sobre qué pentagrama cae el clic, se lee la altura por la posición
    vertical y se ofrecen solo las posiciones que existen para esa nota.
    """
    bandas = hoja_pagina.get("pentagramas") or []
    sistemas = hoja_pagina.get("sistemas") or list(range(len(bandas)))
    if not bandas:
        return None

    def distancia(k: int) -> float:
        sup, inf = bandas[k][0], bandas[k][1]
        if sup <= y <= inf:
            return 0.0
        return min(abs(y - sup), abs(y - inf))

    k = min(range(len(bandas)), key=distancia)
    sup, inf, izq, der = bandas[k][:4]
    midi = _midi_en_clave(y, sup, inf, clave, fifths)
    return {
        "sistema": sistemas[k] if k < len(sistemas) else k,
        "midi": midi,
        "banda": [sup, inf, izq, der],
    }


# --- estampado sobre el PDF -------------------------------------------------

# Cuerpo de letra de los números, en espacios de pentagrama. En pasajes
# rápidos las notas van a dos espacios unas de otras, así que la cifra tiene
# que encoger o se solapan entre sí.
# Dos espacios de pentagrama era demasiado. En una partitura apretada —la
# que lo destapó tenía el pentagrama a 3,72 pt— las notas van espaciadas
# pero el pentagrama es pequeño, así que la fórmula de abajo se iba al
# tope y las cifras salían el doble de altas que un espacio: legibles,
# pero gordas y amontonadas al lado de una música menuda. Una digitación
# grabada a mano anda por vez y media el espacio, no por el doble.
CUERPO_MAX = 1.5
CUERPO_MIN = 1.05
OCUPACION = 0.80      # parte del hueco entre notas que puede ocupar la cifra


def _cuerpo_por_sistema(marcas: List[Marca], espacio: float) -> float:
    """Elige el tamaño mayor que no haga que los números se toquen."""
    xs = sorted(m.x for m in marcas)
    huecos = [xs[i + 1] - xs[i] for i in range(len(xs) - 1) if xs[i + 1] - xs[i] > 0.5]
    if not huecos:
        return CUERPO_MAX * espacio
    apretado = sorted(huecos)[max(len(huecos) // 20, 0)]   # el 5% más juntos
    # Una cifra ocupa aproximadamente 0,55 de su cuerpo de ancho.
    cuerpo = apretado * OCUPACION / 0.55
    return min(max(cuerpo, CUERPO_MIN * espacio), CUERPO_MAX * espacio)


def _pentagramas_fiables(pentagramas, hallados_imagen, ancho_pt: float,
                         alto_pt: float, espacio: float):
    """
    Acepta los pentagramas del .omr solo si cuadran con esta página.

    El formato del .omr no está documentado y puede cambiar de versión. Si
    lo leído no encaja —coordenadas fuera del papel, pentagramas que se
    cruzan— se descarta entero y se mide la imagen como siempre.

    Y aunque encaje en el papel, puede venir mal escalado: en una partitura
    real la escala píxel→punto salía un 6 % corta y los pentagramas del .omr
    caían hasta 11 espacios por encima de los de verdad. Por eso, si la
    imagen tiene pentagramas, se emparejan los dos y se rechaza el .omr si
    la escala no es 1 o si alguno se separa más de medio espacio. Que tenga
    menos pentagramas que la imagen está bien: Audiveris se salta alguno.
    """
    if not pentagramas:
        return None
    margen = 0.02 * max(ancho_pt, alto_pt)
    anterior = None
    for sup, inf, izq, der in pentagramas:
        if not (-margen <= sup < inf <= alto_pt + margen):
            return None
        if not (-margen <= izq < der <= ancho_pt + margen):
            return None
        if anterior is not None and sup < anterior:
            return None    # se solapan: no son sistemas consecutivos
        anterior = inf
    if hallados_imagen and len(hallados_imagen) >= 2 and len(pentagramas) >= 2:
        r = _emparejar_sistemas([p[0] for p in pentagramas], hallados_imagen)
        if r is None:
            return None
        asign, a, b = r
        if abs(a - 1.0) > 0.02:
            return None
        if any(j is not None and abs(hallados_imagen[j][0] - p[0]) > 0.5 * espacio
               for p, j in zip(pentagramas, asign)):
            return None
    elif hallados_imagen and len(pentagramas) == 1:
        # Un solo sistema (última página de una particella): sin recta que
        # ajustar, pero sí se ve si está donde dice la imagen.
        if min(abs(h[0] - pentagramas[0][0])
               for h in hallados_imagen) > 0.5 * espacio:
            return None
    return list(pentagramas)


# Hasta dónde puede corregirse la posición de un número. Más allá de esto
# no es un desajuste de coordenadas: es que estamos emparejando mal y es
# preferible dejar las cosas como estaban.
DESPLAZAMIENTO_MAX = 10.0        # en espacios de pentagrama
MIN_PARA_ALINEAR = 3             # números por sistema


def _cabezas_imagen(pdf: Path, indice: int, bandas: List[tuple],
                    ancho_pt: float, alto_pt: float,
                    dpi: int = 150) -> Dict[int, List[Tuple[float, float]]]:
    """
    Cabezas de nota buscadas en la imagen, pentagrama a pentagrama.

    Es el último recurso para alinear: una partitura escaneada no tiene
    glifos de texto que mirar, y si además no hay .omr, esto es lo único
    que dice dónde están las notas de verdad. Detecta peor que las otras
    dos vías, pero el voto del desplazamiento aguanta bastante ruido
    porque las detecciones falsas proponen valores dispersos.
    """
    try:
        import numpy as np
    except ImportError:
        return {}
    a = _pagina_gris(pdf, indice, dpi)
    if a is None:
        return {}
    escala_x = a.shape[1] / ancho_pt
    escala_y = a.shape[0] / alto_pt
    salida: Dict[int, List[Tuple[float, float]]] = {}
    for k, banda in enumerate(bandas):
        sup, inf, izq, der = banda[:4]
        try:
            encontradas = _cabezas(a, sup, inf, izq, der, escala_x, escala_y)
        except Exception:  # noqa: BLE001
            continue
        salida[k] = [(cx, cy) for cx, cy, _ancho in encontradas]
    return salida


def _desplazamiento_comun(marcas: List[float], cabezas: List[float],
                          espacio: float) -> Optional[float]:
    """
    El desplazamiento que mejor explica a la vez a todos los números.

    Se vota: cada pareja (número, cabeza) propone la distancia que las
    separa, y gana la distancia más repetida. Es robusto porque las parejas
    equivocadas proponen valores dispersos y las buenas proponen todas la
    misma, así que no hace falta saber de antemano qué número va con qué
    cabeza.
    """
    if len(marcas) < MIN_PARA_ALINEAR or len(cabezas) < MIN_PARA_ALINEAR:
        return None
    cajon = max(0.4 * espacio, 0.5)
    limite = DESPLAZAMIENTO_MAX * espacio
    votos: Dict[int, List[float]] = {}
    for m in marcas:
        for h in cabezas:
            d = h - m
            if abs(d) <= limite:
                votos.setdefault(int(round(d / cajon)), []).append(d)
    if not votos:
        return None
    mejor = max(votos.values(), key=len)
    if len(mejor) < max(MIN_PARA_ALINEAR, 0.35 * len(marcas)):
        return None    # ningún desplazamiento explica a bastantes
    return sum(mejor) / len(mejor)


def _alinear_con_cabezas(marcas: List[float], cabezas: List[float],
                         espacio: float) -> Optional[List[float]]:
    """
    Recoloca los números de un sistema sobre las cabezas que hay dibujadas.

    Las coordenadas del MusicXML se reconstruyen sumando el ancho de cada
    compás. Si Audiveris se equivoca en uno —y se equivoca— todos los
    compases siguientes del sistema salen corridos la misma distancia, y
    los números se van en bloque a la derecha o a la izquierda. No es un
    error de medio milímetro: son varios espacios, y el número acaba bajo
    otra nota, que es peor que no ponerlo.

    Lo que sí es de fiar es dónde están dibujadas las cabezas. Así que la
    reconstrucción se usa solo para saber el ORDEN de los números, y la
    posición la ponen las cabezas:

      - si hay tantas cabezas como números, van una a una por orden, que es
        exacto y arregla incluso varios bloques desplazados de forma
        distinta dentro del mismo sistema
      - si no cuadran, se vota un desplazamiento común y se aplica entero

    Devuelve None si no se puede afinar o si la corrección sale disparatada.
    """
    if len(marcas) < MIN_PARA_ALINEAR or not cabezas:
        return None
    limite = DESPLAZAMIENTO_MAX * espacio

    if len(cabezas) == len(marcas):
        nuevas = list(cabezas)
    else:
        # Un desplazamiento por compás en vez de uno por sistema parecía lo
        # suyo —el error nace al sumar anchos de compás, así que no es
        # uniforme— pero medido sale peor: con las cabezas mal detectadas
        # que es cuando hace falta, acaba colocando números bajo la nota
        # equivocada, y eso es peor que dejarlos algo corridos.
        d = _desplazamiento_comun(marcas, cabezas, espacio)
        if d is None or abs(d) < 0.15 * espacio:
            return None
        nuevas = [m + d for m in marcas]

    if max(abs(n - m) for n, m in zip(nuevas, marcas)) > limite:
        return None
    # El orden no puede cambiar: si cambia, hemos emparejado mal.
    if any(nuevas[i] >= nuevas[i + 1] for i in range(len(nuevas) - 1)):
        return None
    return nuevas


def a_hoja(x_vista: float, y_arriba: float, giro: int,
           ancho_caja: float, alto_caja: float, alto_pt: float,
           orig_x: float = 0.0, orig_y: float = 0.0) -> Tuple[float, float]:
    """
    Pasa un punto de la página *tal como se ve* al espacio del PDF.

    `x_vista`/`y_arriba` van en puntos desde la esquina superior izquierda de
    lo que muestra el visor. `ancho_caja`/`alto_caja` son los de la caja sin
    girar, y `orig_x`/`orig_y` su esquina inferior izquierda, que no siempre
    es (0,0). `giro` es el /Rotate de la página.

    /Rotate gira la imagen en sentido horario al mostrarla, así que aquí se
    deshace ese giro. Lo usan por igual el estampado y el diagnóstico: si la
    fórmula estuviera mal, los dos se equivocarían igual y las pruebas no lo
    verían, por eso el generador de partituras sintéticas la deriva aparte.
    """
    y_vista = alto_pt - y_arriba
    if giro == 90:
        x, y = ancho_caja - y_vista, x_vista
    elif giro == 180:
        x, y = ancho_caja - x_vista, alto_caja - y_vista
    elif giro == 270:
        x, y = y_vista, alto_caja - x_vista
    else:
        x, y = x_vista, y_vista
    return x + orig_x, y + orig_y


def _ficha_marca(m: Marca, x_bruta: float, x: float,
                 alturas: Dict[int, float], estado: str,
                 confianza: float = 1.0) -> dict:
    """Qué ha pasado con un número, para el PDF de diagnóstico."""
    return {"id": id(m), "texto": m.texto, "sistema": m.sistema,
            "estimada": m.estimada, "x_omr": x_bruta, "x": x,
            "y": alturas.get(m.sistema, 0.0), "estado": estado,
            "confianza": round(confianza, 3)}


def estampar(pdf_original: Path, pdf_salida: Path, plano: Plano,
             tamano_relativo: float = 2.0,
             fraccion_hueco: float = 0.48,
             diag: Optional[list] = None) -> Tuple[int, bool, int]:
    """
    Dibuja los números sobre el PDF original. Devuelve (cuántos, si se han
    usado los pentagramas medidos en el propio PDF, cuántos son dudosos).

    Las X vienen de Audiveris, que en eso acierta. Las Y salen de medir el
    PDF, porque la escala vertical que declara Audiveris no es de fiar.

    Si se pasa `diag` (una lista), se le añade una ficha por página con todo
    lo que se ha medido y qué ha pasado con cada número. Es lo que consume
    `depurar.py` para pintar el PDF de diagnóstico.
    """
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas

    lector = PdfReader(str(pdf_original))
    escritor = PdfWriter()

    por_pagina: Dict[int, List[Marca]] = {}
    for m in plano.marcas:
        por_pagina.setdefault(m.pagina, []).append(m)

    puestas = 0
    dudosas = 0
    medido = False

    for indice, pagina in enumerate(lector.pages):
        marcas = por_pagina.get(indice)
        giro = int(pagina.get("/Rotate") or 0) % 360
        ficha = None
        if diag is not None:
            ficha = {"pagina": indice, "giro": giro,
                     "marcas_entrada": len(marcas or []), "notas": []}
            diag.append(ficha)

        if marcas:
            # pypdfium2 renderiza la CropBox, no la MediaBox. Si el PDF trae
            # las dos distintas (recortes de escaneo, imposición) medíamos
            # sobre una y dibujábamos sobre la otra, y todo salía corrido.
            caja = pagina.cropbox or pagina.mediabox
            ancho_caja = float(caja.width)
            alto_caja = float(caja.height)
            orig_x = float(caja.left)
            orig_y = float(caja.bottom)

            # Muchos PDF guardan la página en vertical y le ponen /Rotate para
            # que el visor la muestre apaisada. Todo el cálculo se hace sobre
            # la página tal como se ve, y al dibujar deshacemos el giro.
            if giro in (90, 270):
                ancho_pt, alto_pt = alto_caja, ancho_caja
            else:
                ancho_pt, alto_pt = ancho_caja, alto_caja

            fx = ancho_pt / plano.ancho_pagina
            fy = alto_pt / plano.alto_pagina

            # Posiciones de respaldo, calculadas con la escala de Audiveris.
            alturas = {m.sistema: m.y * fy for m in marcas}
            escalas = {}

            sistemas = sorted({m.sistema for m in marcas},
                              key=lambda s: min(x.y for x in marcas if x.sistema == s))

            # Emparejamos contra TODOS los sistemas de la página, no solo
            # contra los que llevan notas: si uno va entero de silencios, el
            # pentagrama existe igual y no debe descolocar a los siguientes.
            en_pagina = (plano.sistemas_pagina or {}).get(indice, sistemas)
            # Lo que Audiveris ya midió manda sobre lo que podamos sacar de
            # la imagen: es la misma información sin el riesgo de no acertar
            # el número de sistemas y caer a modo degradado.
            # Todos los pentagramas dibujados, los lea Audiveris o no.
            todos = detectar_todos_pentagramas(pdf_original, indice, alto_pt)
            omr_pag = (plano.pentagramas_omr or {}).get(indice)
            espacio_omr = (sorted(t[1] - t[0] for t in omr_pag)[len(omr_pag) // 2]
                           / 4.0 if omr_pag else 0.0)
            pentagramas = _pentagramas_fiables(omr_pag, todos, ancho_pt,
                                               alto_pt, espacio_omr)
            # Si el .omr no cuadra con la imagen, tampoco sus cabezas: están
            # medidas con la misma escala equivocada.
            omr_rechazado = bool(omr_pag) and not pentagramas
            origen_pent = "omr" if pentagramas else "imagen"
            if not pentagramas:
                pentagramas = detectar_pentagramas(pdf_original, indice,
                                                   alto_pt,
                                                   esperados=len(en_pagina))
            # Si hay más pentagramas que sistemas, un subconjunto del tamaño
            # exacto es pura casualidad; y si no cuadra, antes se caía a la
            # escala declarada. En los dos casos se empareja: con los del
            # .omr si son buenos, con los de la imagen si no.
            base_emparejar = pentagramas if origen_pent == "omr" else todos
            if len(pentagramas) != len(en_pagina) or (
                    origen_pent != "omr" and len(todos) > len(en_pagina)):
                emparejados = _pentagramas_emparejados(
                    base_emparejar, en_pagina, plano.y_sistemas, fy,
                    _afinidad_pagina(pdf_original, indice, giro, ancho_pt,
                                     alto_pt, base_emparejar, en_pagina,
                                     marcas, fx))
                if emparejados:
                    pentagramas = emparejados
                    if origen_pent != "omr":
                        origen_pent = "emparejado"
                elif origen_pent == "omr":
                    pentagramas = detectar_pentagramas(
                        pdf_original, indice, alto_pt,
                        esperados=len(en_pagina))
                    origen_pent = "imagen"

            if ficha is not None:
                ficha.update({
                    "caja": [float(caja.left), float(caja.bottom),
                             ancho_caja, alto_caja],
                    "ancho_pt": ancho_pt, "alto_pt": alto_pt,
                    "fx": fx, "fy": fy,
                    "sistemas_esperados": len(en_pagina),
                    "pentagramas": [list(x) for x in pentagramas],
                    "origen_pentagramas": origen_pent,
                })

            if len(pentagramas) == len(en_pagina):
                medido = True
                for k, s in enumerate(en_pagina):
                    sup, inf, izq, der = pentagramas[k]
                    # El de debajo de verdad, aunque Audiveris no lo leyera.
                    siguiente = min((t[0] for t in list(todos) + list(pentagramas)
                                     if t[0] > inf + 0.5 * (inf - sup)),
                                    default=None)
                    hueco = (siguiente - inf) if siguiente else (inf - sup) * 1.6
                    alturas[s] = inf + hueco * fraccion_hueco

                    # Calibración horizontal: estiramos el tramo que Audiveris
                    # dice que ocupa el sistema hasta los extremos reales de su
                    # pentagrama. Sin esto la escala se desvía varios puntos por
                    # compás y los números se van separando de sus notas.
                    tramo = (plano.tramos or {}).get(s)
                    if tramo and der > izq and tramo[1] > tramo[0]:
                        factor = (der - izq) / (tramo[1] - tramo[0])
                        # Red de seguridad: si la corrección es disparatada es
                        # que hemos medido mal algún extremo, y preferimos la
                        # escala de siempre a estampar los números en cualquier
                        # sitio.
                        if 0.8 <= factor / fx <= 1.25:
                            escalas[s] = (tramo[0], izq, factor)

            if pentagramas:
                espacio = (pentagramas[0][1] - pentagramas[0][0]) / 4.0
            else:
                espacio = plano.espacio_decimos * fy

            # Cabezas de nota dibujadas. Antes de poner un número comprobamos
            # que haya una cabeza en su sitio: así no aparecen cifras sobre
            # silencios, claves ni cifras de compás, pase lo que pase con las
            # coordenadas que traiga el OMR.
            cabeceas = None
            if pentagramas:
                cabeceas = _cabezas_texto(pdf_original, indice, giro,
                                          ancho_pt, alto_pt, espacio,
                                          bandas=[(t[0], t[1])
                                                  for t in pentagramas])
            banda_pent = {s: pentagramas[k]
                          for k, s in enumerate(en_pagina)
                          if k < len(pentagramas)}

            # Cabezas de nota por sistema. Las del .omr son exactas; si no,
            # las que se reconocen por su glifo de texto.
            cabezas_pag = (None if omr_rechazado
                           else (plano.cabezas_omr or {}).get(indice))
            origen_cabezas = "omr"
            if not cabezas_pag and cabeceas:
                cabezas_pag = cabeceas
                origen_cabezas = "glifos"
            por_banda: Dict[int, List[Tuple[float, float]]] = {}
            if not cabezas_pag and pentagramas:
                # Ni .omr ni glifos: un escaneo. Queda mirar la imagen.
                por_banda = _cabezas_imagen(pdf_original, indice, pentagramas,
                                            ancho_pt, alto_pt)
                origen_cabezas = "imagen" if por_banda else "ninguna"

            cabezas_sistema: Dict[int, List[float]] = {}
            for k, s_i in enumerate(en_pagina):
                banda = banda_pent.get(s_i)
                if banda is None:
                    continue
                if por_banda:
                    cabezas_sistema[s_i] = sorted(hx for hx, _hy
                                                  in por_banda.get(k, []))
                    continue
                arriba = banda[0] - 3.0 * espacio
                abajo = banda[1] + 3.0 * espacio
                cabezas_sistema[s_i] = sorted(
                    hx for hx, hy in (cabezas_pag or []) if arriba <= hy <= abajo)
            if ficha is not None:
                ficha["origen_cabezas"] = origen_cabezas
                # Las que se han usado para alinear, no solo las de texto:
                # si vienen del .omr o de la imagen, el diagnóstico tiene
                # que enseñar esas, que son las que han decidido.
                if por_banda:
                    usadas = [list(c) for v in por_banda.values() for c in v]
                else:
                    usadas = [list(c) for c in (cabezas_pag or [])]
                ficha["cabezas_usadas"] = usadas

            if ficha is not None:
                ficha.update({
                    "medido": medido,
                    "espacio": espacio,
                    "cabezas_texto": (None if cabeceas is None
                                      else [list(c) for c in cabeceas]),
                    "escalas": {str(k): list(v) for k, v in escalas.items()},
                    "alturas": {str(k): v for k, v in alturas.items()},
                })

            # Primero, de golpe por sistema: si un compás traía el ancho mal,
            # todos los números que vengan detrás están corridos lo mismo y
            # hay que devolverlos en bloque antes de afinar uno a uno.
            previas: Dict[int, float] = {}
            for m in marcas:
                cal = escalas.get(m.sistema)
                if cal:
                    origen, izq, factor = cal
                    previas[id(m)] = izq + (m.x - origen) * factor
                else:
                    previas[id(m)] = m.x * fx

            alineadas: Dict[int, float] = {}
            realineados = 0
            for s_i, cabezas_s in cabezas_sistema.items():
                suyas = sorted((m for m in marcas if m.sistema == s_i),
                               key=lambda m: previas[id(m)])
                xs_previas = [previas[id(m)] for m in suyas]
                nuevas = _alinear_con_cabezas(xs_previas, cabezas_s, espacio)
                if nuevas is None:
                    continue
                movidas = 0
                for m, nueva in zip(suyas, nuevas):
                    if abs(nueva - previas[id(m)]) > 0.1 * espacio:
                        movidas += 1
                    alineadas[id(m)] = nueva
                if movidas:
                    realineados += 1
            if ficha is not None:
                ficha["sistemas_realineados"] = realineados

            # Ya en puntos de la página vista, para medir lo juntas que van.
            colocadas = []
            for m in marcas:
                x = alineadas.get(id(m), previas[id(m)])
                x_bruta = x
                estado = "puesta"
                conf = m.confianza
                if not medido:
                    conf *= FACTOR_SIN_MEDIR
                banda = banda_pent.get(m.sistema)
                if cabeceas is not None and banda:
                    cerca = [hx for hx, hy in cabeceas
                             if banda[0] - 2.0 * espacio <= hy
                             <= banda[1] + 4.0 * espacio
                             and abs(hx - x) <= max(3.0, 2.5 * espacio)]
                    if cerca:
                        # Reajuste fino: la cabeza dibujada manda sobre la
                        # coordenada reconstruida, que acumula error compás a
                        # compás. Solo si está razonablemente cerca.
                        mejor_hx = min(cerca, key=lambda hx: abs(hx - x))
                        if abs(mejor_hx - x) <= 1.2 * espacio:
                            if abs(mejor_hx - x) > 0.05 * espacio:
                                estado = "ajustada"
                            x = mejor_hx
                        else:
                            estado = "cabeza_lejos"
                    elif m.estimada:
                        # Nota que solo existía en la imagen y que ahora no
                        # aparece: era un falso positivo.
                        if ficha is not None:
                            ficha["notas"].append(
                                _ficha_marca(m, x_bruta, x_bruta, alturas,
                                             "descartada_sin_cabeza"))
                        continue
                    else:
                        estado = "sin_cabeza"
                        conf *= FACTOR_SIN_CABEZA
                    # Una nota leída del MusicXML SIEMPRE se estampa. Que no
                    # encontremos su cabeza es un fallo de nuestra detección
                    # de glifos, no una razón para comerse la nota.
                if ficha is not None:
                    ficha["notas"].append(
                        _ficha_marca(m, x_bruta, x, alturas, estado, conf))
                colocadas.append((m, x, conf))

            # Dos cifras en el mismo punto (una leída y otra estimada) o tres
            # glifos que se creían notas distintas en una cabeza: nos quedamos
            # con una, dando prioridad a la leída del MusicXML.
            colocadas.sort(key=lambda mx: (mx[0].sistema, mx[0].estimada, mx[1]))
            limpias = []
            for m, x, conf in colocadas:
                if (limpias and limpias[-1][0].sistema == m.sistema
                        and abs(limpias[-1][1] - x) < 0.55 * espacio):
                    continue
                limpias.append((m, x, conf))
            colocadas = limpias

            if ficha is not None:
                vivas = {id(m) for m, _, _ in colocadas}
                for f in ficha["notas"]:
                    if (f["estado"] != "descartada_sin_cabeza"
                            and f["id"] not in vivas):
                        f["estado"] = "descartada_duplicada"

            cuerpos = {}
            for s in sistemas:
                suyas = [Marca(m.pagina, x, m.y, m.texto, m.sistema)
                         for m, x, _ in colocadas if m.sistema == s]
                cuerpos[s] = _cuerpo_por_sistema(suyas, espacio)

            # La altura de cada fila, mirando la tinta de verdad: la
            # fracción fija del hueco chocaba en partituras apretadas.
            y_numero: Dict[int, float] = {}
            x_desvio: Dict[int, float] = {}
            if banda_pent:
                gris = _pagina_gris(pdf_original, indice)
                if gris is not None:
                    px_por_pt = gris.shape[0] / alto_pt
                    solida = _sin_lineas_finas(gris)
                    debajo = [t[0] for t in list(todos) + list(banda_pent.values())]
                    siguientes = {
                        s: min((y for y in debajo
                                if y > b[1] + 0.5 * (b[1] - b[0])), default=None)
                        for s, b in banda_pent.items()}
                    huecos = [sig - banda_pent[s][1]
                              for s, sig in siguientes.items() if sig is not None]
                    for s, banda in banda_pent.items():
                        xs = [x for m, x, _ in colocadas if m.sistema == s]
                        if not xs:
                            continue
                        inf = banda[1]
                        limite = _tope_fila(inf, siguientes[s], huecos,
                                            alto_pt, espacio)
                        duro = (siguientes[s] if siguientes[s] is not None
                                else alto_pt - 0.5 * espacio)
                        cuerpo_s = cuerpos.get(s, espacio * tamano_relativo)
                        alturas[s] = _fila_libre(gris, px_por_pt, xs, inf,
                                                 limite, espacio, cuerpo_s)
                        ys = _alturas_numeros(gris, px_por_pt, xs, alturas[s],
                                              inf, limite, espacio, cuerpo_s,
                                              limite_duro=duro,
                                              cabezas=cabezas_pag,
                                              solida=solida)
                        dxs = _desvios_x(solida, px_por_pt, xs, ys, espacio,
                                         cuerpo_s)
                        suyas = [m for m, _x, _c in colocadas if m.sistema == s]
                        for m, y, d in zip(suyas, ys, dxs):
                            y_numero[id(m)] = y
                            if d:
                                x_desvio[id(m)] = d
                    if ficha is not None:
                        ficha["alturas"] = {str(k): v for k, v in alturas.items()}
                        for f in ficha["notas"]:
                            f["y"] = y_numero.get(
                                f["id"], alturas.get(f["sistema"], f["y"]))
                            f["x"] = f["x"] + x_desvio.get(f["id"], 0.0)

            buffer = BytesIO()
            lienzo = canvas.Canvas(buffer, pagesize=(ancho_caja, alto_caja))
            for m, x_vista, conf in colocadas:
                cuerpo = cuerpos.get(m.sistema, espacio * tamano_relativo)
                if ficha is not None:
                    for f in ficha["notas"]:
                        if f["id"] == id(m):
                            f["cuerpo"] = cuerpo
                            break
                x_hoja, y_hoja = a_hoja(x_vista + x_desvio.get(id(m), 0.0),
                                        y_numero.get(id(m), alturas[m.sistema]),
                                        giro,
                                        ancho_caja, alto_caja, alto_pt,
                                        orig_x, orig_y)

                lienzo.saveState()
                lienzo.translate(x_hoja, y_hoja)
                if giro:
                    lienzo.rotate(giro)
                # Cuanta menos confianza, más claro. Un número gris se
                # lee igual de bien y avisa de que conviene mirarlo; uno
                # que falta no avisa de nada.
                lienzo.setFillGray(min(max(1.0 - conf, 0.0), 1.0) * 0.72)
                lienzo.setFont("Helvetica", cuerpo)
                lienzo.drawCentredString(0, 0, m.texto)
                lienzo.restoreState()
                puestas += 1
                if conf < CONFIANZA_DUDOSA:
                    dudosas += 1
            lienzo.save()
            buffer.seek(0)

            pagina.merge_page(PdfReader(buffer).pages[0])

        escritor.add_page(pagina)

    with open(pdf_salida, "wb") as f:
        escritor.write(f)

    return puestas, medido, dudosas
