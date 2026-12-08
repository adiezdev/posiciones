"""
Las notas que Audiveris se salta se rescatan en los compases que se quedan
cortos.

Audiveris a veces no lee una blanca (1578, compases 27 y 36): el MusicXML
llega sin ella, el compás suma menos de lo que dice su compás y la nota
sale sin número. El rescate general va apagado porque se inventa números
encima de tresillos y cifras; pero un compás corto es la prueba de que
falta algo, y ahí sí se busca.

Ejecutar: python pruebas/test_rescate_corto.py
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import partitura
import superponer as S
from sintetico import Caso


def _plano(caso: Caso):
    carpeta = Path(tempfile.mkdtemp(prefix="corto-"))
    rutas = caso.generar(carpeta)
    rutas["omr"].unlink()
    verdad = json.loads(rutas["verdad"].read_text(encoding="utf-8"))
    return S.preparar(partitura.cargar(rutas["musicxml"]), pdf=rutas["pdf"]), verdad


def test_compas_corto_rescata_la_nota_que_falta():
    plano, verdad = _plano(Caso(paginas=1, sistemas=3, sin_notas=0.12,
                                cabezas_texto=True))
    leidas = [m for m in plano.marcas if not m.estimada]
    rescatadas = [m for m in plano.marcas if m.estimada]
    faltan = len(verdad["notas"]) - len(leidas)
    assert faltan > 0, "el caso tiene que perder notas"
    assert len(rescatadas) >= 0.8 * faltan, (len(rescatadas), faltan)


def test_nota_leida_como_silencio_se_rescata():
    # 1578: Audiveris lee la blanca como un silencio de corchea en su mismo
    # sitio. El veto de "ahí hay un silencio" no puede tumbar una cabeza
    # dibujada con el glifo de cabeza.
    plano, verdad = _plano(Caso(paginas=1, sistemas=3, sin_notas=0.12,
                                cabezas_texto=True, como_silencio=True))
    leidas = [m for m in plano.marcas if not m.estimada]
    rescatadas = [m for m in plano.marcas if m.estimada]
    faltan = len(verdad["notas"]) - len(leidas)
    assert faltan > 0, "el caso tiene que perder notas"
    assert len(rescatadas) >= 0.8 * faltan, (len(rescatadas), faltan)


def test_sin_compases_cortos_no_se_inventa_nada():
    plano, _ = _plano(Caso(paginas=1, sistemas=3, cabezas_texto=True))
    assert not [m for m in plano.marcas if m.estimada]


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
