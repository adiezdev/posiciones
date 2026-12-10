"""
El reconocimiento de Audiveris de un trabajo se puede descargar.

Para saber por qué una nota sale sin número hace falta lo que leyó
Audiveris (el .mxl y el .omr) junto al PDF original; sin eso solo se puede
adivinar. Antes solo se podía sacar entrando por SSH al servidor.

Ejecutar: python pruebas/test_reconocimiento.py
"""

import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import trabajos as T


def _trabajo(con_export: bool = True) -> Path:
    d = Path(tempfile.mkdtemp(prefix="reco-")) / "abcdef012345"
    (d / "export" / "libro").mkdir(parents=True)
    (d / "estado.json").write_text(json.dumps(
        {"id": "abcdef012345", "archivo": "1578.pdf"}), encoding="utf-8")
    (d / "1578.pdf").write_bytes(b"%PDF-1.4 original")
    (d / "resultado.pdf").write_bytes(b"%PDF-1.4 con numeros")
    if con_export:
        (d / "export" / "libro" / "1578.mxl").write_bytes(b"mxl")
        (d / "export" / "libro.omr").write_bytes(b"omr")
    return d


def test_empaqueta_original_musicxml_y_omr():
    d = _trabajo()
    destino = d.parent / "reco.zip"
    assert T.paquete_reconocimiento(d, destino) is True
    nombres = set(zipfile.ZipFile(destino).namelist())
    assert nombres == {"1578.pdf", "export/libro/1578.mxl",
                       "export/libro.omr"}, nombres


def test_el_original_va_con_el_nombre_del_usuario():
    d = _trabajo()
    (d / "1578.pdf").rename(d / "original.pdf")
    (d / "estado.json").write_text(json.dumps(
        {"id": "abcdef012345", "archivo": "original.pdf",
         "nombre": "1578.pdf"}), encoding="utf-8")
    destino = d.parent / "reco.zip"
    assert T.paquete_reconocimiento(d, destino) is True
    assert "1578.pdf" in zipfile.ZipFile(destino).namelist()


def test_sin_reconocimiento_no_hay_paquete():
    d = _trabajo(con_export=False)
    destino = d.parent / "reco.zip"
    assert T.paquete_reconocimiento(d, destino) is False
    assert not destino.exists()


def main() -> None:
    for nombre, f in list(globals().items()):
        if nombre.startswith("test_") and callable(f):
            f()
            print("ok  ", nombre)


if __name__ == "__main__":
    main()
