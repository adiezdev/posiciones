"""
El PDF subido no choca con los archivos de trabajo, se llame como se llame.

Se guardaba con el nombre del usuario. Una partitura llamada
"resultado.pdf" se pisaba con su propio resultado y cada revisión estampaba
los números encima de los anteriores; una llamada "normalizado.pdf" fallaba
con SameFileError. Ahora el original va con un nombre interno fijo y el del
usuario solo se guarda para nombrar las descargas.

Necesita FastAPI y music21, que la CI no instala a propósito: sin ellos se
salta y lo dice.

Ejecutar: python pruebas/test_subida.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PDF = b"%PDF-1.4 lo que ha subido el usuario"
ARCHIVOS_DE_TRABAJO = ("resultado.pdf", "normalizado.pdf", "estado.json",
                       "marcas.json", "resultado.musicxml")


def main() -> None:
    os.environ["DATOS_DIR"] = tempfile.mkdtemp(prefix="subida-")
    try:
        import api
        from fastapi.testclient import TestClient
    except ImportError as e:
        print("saltada: falta %s" % e.name)
        return

    # Solo se mira cómo se guarda la subida: el trabajo no llega a correr.
    api._pool.submit = lambda *a, **k: None
    cliente = TestClient(api.app)

    for nombre in ARCHIVOS_DE_TRABAJO[:2]:
        r = cliente.post("/api/trabajos",
                         files={"archivo": (nombre, PDF, "application/pdf")})
        assert r.status_code == 202, r.text
        d = api.DATOS / r.json()["id"]
        datos = json.loads((d / "estado.json").read_text(encoding="utf-8"))

        assert datos["archivo"] not in ARCHIVOS_DE_TRABAJO, \
            "el original de %r se guarda como %r" % (nombre, datos["archivo"])
        assert (d / datos["archivo"]).read_bytes() == PDF
        assert datos["nombre"] == nombre, \
            "el nombre del usuario se necesita para las descargas"
        assert not (d / nombre).exists(), \
            "%r no debería existir antes de que el trabajo lo genere" % nombre

    print("OK: el original no se llama como ningún archivo de trabajo.")


if __name__ == "__main__":
    main()
