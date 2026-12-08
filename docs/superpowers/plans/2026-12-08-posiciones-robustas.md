# Números en su sitio en cualquier partitura: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Que cada nota leída lleve su número bajo su propio pentagrama, sin chocar con el sistema siguiente, también en partituras apretadas, con letra o con más pentagramas que sistemas.

**Architecture:** Primero la batería aprende a medir la altura (fila correcta, sin choques) y a fabricar los cuatro defectos vistos en PDFs reales; así cada arreglo se ve pasar de rojo a verde. Después: emparejar sistemas con pentagramas por posición en vez de exigir el mismo número, validar el `.omr` contra la imagen, colocar la fila de números en la primera franja libre de tinta bajo el propio pentagrama, y elegir la fuente de cabezas por cuadrar con las líneas del pentagrama. Por último, un renderizado por página en caché.

**Tech Stack:** Python 3.10 (Docker jammy) / 3.12 (CI), numpy, pypdfium2, pypdf, reportlab. Sin dependencias nuevas.

**Spec:** `docs/superpowers/specs/2026-12-08-posiciones-hallazgos.md` (causas C1–C5)

## Global Constraints

- Rama de trabajo: `claude-mejora-posiciones`, creada desde `origin/claude-posiciones` @ `163b66a`. No se toca `main`.
- Compatible con Python 3.10: nada de `match`, `ExceptionGroup`, `typing.Self` ni `tomllib`.
- No hay dependencias nuevas: `requirements.txt` y `requirements-pruebas.txt` no cambian.
- Nombres, comentarios y mensajes en español, con el estilo del código que ya hay.
- `python pruebas/correr.py` termina en "todo en orden" al final de cada tarea.
- `pruebas/base.json` solo se actualiza con `--actualizar-base` y después de revisar `git diff pruebas/base.json`. El mensaje de commit dice qué columnas suben.
- Un número leído del MusicXML nunca se descarta por un arreglo de este plan: como mucho se marca dudoso, igual que ahora.

## Review Focus

1. Página sin ningún pentagrama detectable (escaneo malo): se usa la geometría declarada como ahora, sin excepción. La prueba va en la Tarea 2.
2. Página con `/Rotate 90` y pentagrama de más: el emparejamiento y la fila libre trabajan en coordenadas de vista. La prueba va en la Tarea 2 (caso `extra-girada-90`).
3. Último sistema de la página, sin pentagrama debajo: la fila libre no pasa del margen inferior (`alto_pt - 0.5 * espacio`). La prueba va en la Tarea 4.
4. Sistema entero de silencios: sigue contando al emparejar y no desplaza a los demás. La prueba va en la Tarea 2.
5. Hueco tan estrecho que no hay franja libre: se usa la franja con menos tinta y nunca se pasa del pentagrama siguiente. La prueba va en la Tarea 4.

---

### Task 1: La batería mide la altura y fabrica los defectos reales

**Files:**
- Modify: `depurar.py` (`comparar`)
- Modify: `metricas.py` (`BATERIA`, `CABECERA`, `_celdas`, `comparar_con_base`)
- Modify: `pruebas/sintetico.py` (`Caso.__init__`, `_componer`, `escribir_pdf`, `escribir_musicxml`, `escribir_omr`, `escribir_verdad`, `main`)
- Test: `pruebas/test_altura.py` (nuevo), y se añade a `pruebas/correr.py`

**Interfaces:**
- Produces: `Caso(..., pentagrama_extra: int = -1, escala_declarada: float = 1.0, omr_escala: float = 1.0, agudas: bool = False, letra: bool = False)`.
  - `pentagrama_extra=k`: en cada página se dibuja un pentagrama más en la posición k, con notas, que no sale en el MusicXML, ni en el `.omr`, ni en la verdad. El resto de sistemas baja para hacerle sitio.
  - `escala_declarada=f`: el MusicXML declara `system-distance` y `top-system-distance` multiplicados por f. El PDF no cambia.
  - `omr_escala=f`: el `.omr` escribe la interlínea multiplicada por f y las coordenadas en píxeles sin tocar.
  - `agudas=True`: uno de cada tres compases sube la melodía de 7 a 11 grados sobre la línea superior, con sus líneas adicionales.
  - `letra=True`: bajo cada pentagrama, a 3 espacios, una línea de texto en Times-Roman del cuerpo de una cabeza (`"o la ca sa"` repetido).
- Produces: `verdad.json` añade por página `"pentagramas": [[sup, inf, izq, der], ...]` en puntos de vista, solo con los pentagramas que están en el MusicXML (el extra va aparte, en `"pentagramas_ajenos"`).
- Produces: `comparar(...)` añade `"fila_ok"` (int), `"tasa_fila"` (float). Un número tiene la fila bien si su línea base `y` cumple `inf_propio + 0.8*espacio < y < sup_siguiente - 0.3*espacio` (con `alto_pt` si no hay pentagrama siguiente, contando también los ajenos), y su caja (`ancho = 0.6*cuerpo`, `alto = 0.72*cuerpo` por encima de la base) no pisa la caja de ninguna cabeza de la verdad.
- Produces: columna `fila%` en la tabla de `metricas.py` y regresión si baja más de 1 punto respecto a la base.

- [ ] **Step 1: Write the failing test** `pruebas/test_altura.py`

```python
def test_comparar_detecta_numero_bajo_otro_pentagrama():
    # verdad de 2 pentagramas; un número del sistema 0 con y dentro del 1
    r = depurar.comparar(analisis_falso(y=pent1_sup + 2.0), verdad)
    assert r["fila_ok"] == 0 and r["tasa_fila"] == 0.0

def test_comparar_acepta_numero_bajo_su_pentagrama():
    r = depurar.comparar(analisis_falso(y=pent0_inf + 2.5 * esp), verdad)
    assert r["fila_ok"] == 1

def test_pentagrama_extra_no_esta_en_el_musicxml(tmp_path):
    rutas = Caso(paginas=1, sistemas=4, pentagrama_extra=1).generar(tmp_path)
    assert sistemas_en_musicxml(rutas["musicxml"]) == 4
    assert len(detectar_pentagramas_todas(rutas["pdf"])) == 5   # en el PDF hay 5
```

`analisis_falso` y `verdad` son ayudas locales del test con una sola nota y un solo número.

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest pruebas/test_altura.py -v`
Expected: FAIL (`KeyError: 'fila_ok'` y `TypeError: unexpected keyword 'pentagrama_extra'`)

- [ ] **Step 3: Implement the five defects in `pruebas/sintetico.py`, the row check in `depurar.comparar`, and the column in `metricas.py`**

La geometría del sintético se sigue derivando aparte de la de `superponer` (DESARROLLO.md). Para comprobar el Step 1 sin llamar todavía a la Tarea 2, `detectar_pentagramas_todas` es, en el test, una unión de `superponer.detectar_pentagramas(..., esperados=None)` sobre las franjas. Si no da 5, el test usa `verdad["pentagramas"] + verdad["pentagramas_ajenos"]`.

Casos nuevos en `BATERIA`:

```python
("pentagrama-extra",      {"paginas": 1, "sistemas": 5, "pentagrama_extra": 2, "cabezas_texto": True}),
("extra-girada-90",       {"paginas": 1, "sistemas": 5, "pentagrama_extra": 2, "rotate": 90}),
("escala-declarada-8",    {"escala_declarada": 1.08, "pentagrama_extra": 0}),
("omr-mal-escalado",      {"omr_escala": 1.06, "_omr": True, "cabezas_texto": True}),
("apretada-agudas",       {"sistemas": 8, "compases": 6, "agudas": True, "cabezas_texto": True}),
("letra-cantada",         {"letra": True, "cabezas_texto": True}),
("silencios-y-extra",     {"paginas": 1, "sistemas": 5, "pentagrama_extra": 3, "sin_notas_sistema": 1}),
```

`sin_notas_sistema=k` (también nuevo en `Caso`) deja el sistema k entero de silencios.

- [ ] **Step 4: Run the tests and the battery**

Run: `python -m pytest pruebas/test_altura.py -v && python metricas.py --sinteticos`
Expected: los tests pasan. En la tabla, la columna `fila%` aparece en rojo (por debajo del 95 %) en `pentagrama-extra`, `escala-declarada-8`, `omr-mal-escalado` y `apretada-agudas`. Eso reproduce C1, C2 y C3. Guardar la tabla en el mensaje de commit.

- [ ] **Step 5: Actualizar la base (solo los casos nuevos y la columna nueva) y commit**

```bash
python pruebas/correr.py --actualizar-base && git diff pruebas/base.json
git add depurar.py metricas.py pruebas/sintetico.py pruebas/test_altura.py pruebas/correr.py pruebas/base.json
git commit -m "Medir la altura de los numeros y fabricar los defectos de los PDF reales"
```

---

### Task 2: Emparejar sistemas con pentagramas por posición (C1)

**Files:**
- Modify: `superponer.py`: añadir `detectar_todos_pentagramas`, `_emparejar_sistemas` y `Plano.y_sistemas`; usarlos en `estampar` (bloque `if len(pentagramas) == len(en_pagina)`) y en `_fantasmas` (línea ~1581)
- Modify: `depurar.py:94` (usa la misma función)
- Test: `pruebas/test_emparejar.py` (nuevo), y se añade a `correr.py`

**Interfaces:**
- Consumes: `detectar_pentagramas(pdf, indice, alto_pt, esperados=None, dpi=150)` (la que ya existe).
- Produces: `detectar_todos_pentagramas(pdf: Path, indice: int, alto_pt: float, dpi: int = 150) -> List[Tuple[float, float, float, float]]`: la unión de los pentagramas que salen con cualquier franja y fracción. Se quitan los repetidos (`|sup_a - sup_b| < 1 espacio`), se ordenan por `sup` y se descartan los que no midan lo mismo que la mediana (`max/min > 1.6`). Usa la misma caché que `detectar_pentagramas`.
- Produces: `Plano.y_sistemas: Optional[Dict[int, float]]`: la línea superior de cada sistema en décimos, desde `sistemas[i]["y"]` en `preparar`.
- Produces: `_emparejar_sistemas(predichos: List[float], hallados: List[Tuple[float, float, float, float]]) -> Optional[Tuple[List[Optional[int]], float, float]]`. Devuelve, para cada sistema predicho (en puntos, `y_sistemas[s] * fy`), el índice del pentagrama hallado o None, junto con la recta `(a, b)` que pasa predichos a hallados. Devuelve None si empareja menos de `max(2, ceil(0.6 * len(predichos)))` o si `a` no está en `[0.85, 1.15]`.

Algoritmo de `_emparejar_sistemas`: el orden y la cantidad no se pueden deducir de la firma, así que se fijan aquí.

```
paso = mediana de las diferencias entre `sup` de hallados consecutivos
tol = 0.45 * paso
para i1 en los 3 primeros predichos, i2 en los 3 últimos (i1 < i2),
    j1 < j2 en hallados:
        a = (h[j2] - h[j1]) / (p[i2] - p[i1]);  b = h[j1] - a * p[i1]
        si a fuera de [0.85, 1.15]: siguiente
        emparejar en orden: para cada p_i, el hallado libre más cercano a
        a*p_i + b, solo si está a menos de tol y su índice es mayor que el
        del último emparejado
        puntuación = (emparejados, -suma de residuos)
quedarse con la mejor y reajustar (a, b) por mínimos cuadrados sobre los emparejados
```

En `estampar`, un sistema emparejado usa su pentagrama hallado, como ahora con el número exacto. Uno sin pareja usa `a * y_pred + b` para `sup` e `inf = sup + 4 * espacio`, y su `izq`/`der` sale de la mediana de los emparejados. Si `_emparejar_sistemas` devuelve None, se mantiene el comportamiento actual. `medido` es True si al menos el 60 % de los sistemas tienen pareja.

- [ ] **Step 1: Write the failing tests** `pruebas/test_emparejar.py`

```python
def test_sobra_un_pentagrama_en_medio():
    hallados = pent([100, 160, 220, 280, 340])          # 5 en el PDF
    pred = [100 * 1.07, 160 * 1.07, 280 * 1.07, 340 * 1.07]  # 4 sistemas, escala 7% mal
    asign, a, b = superponer._emparejar_sistemas(pred, hallados)
    assert asign == [0, 1, 3, 4]

def test_falta_un_pentagrama():
    asign, _, _ = superponer._emparejar_sistemas([100, 160, 220, 280], pent([100, 160, 280]))
    assert asign == [0, 1, None, 2]

def test_sin_pentagramas_devuelve_none():
    assert superponer._emparejar_sistemas([100, 160], []) is None

def test_sistema_de_silencios_cuenta():
    # el sistema 1 no tiene notas pero está en y_sistemas: no desplaza al 2
    asign, _, _ = superponer._emparejar_sistemas([100, 160, 220], pent([100, 160, 220]))
    assert asign == [0, 1, 2]
```

`pent(sups)` construye `(sup, sup + 16, 50, 550)`.

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest pruebas/test_emparejar.py -v`
Expected: FAIL (`AttributeError: module 'superponer' has no attribute '_emparejar_sistemas'`)

- [ ] **Step 3: Implement `detectar_todos_pentagramas`, `_emparejar_sistemas` and `Plano.y_sistemas`, and use them in `estampar`, `_fantasmas` and `depurar.analizar`**

- [ ] **Step 4: Run the tests and the battery**

Run: `python -m pytest pruebas/test_emparejar.py -v && python pruebas/correr.py`
Expected: PASS. `fila%` ≥ 98 en `pentagrama-extra`, `extra-girada-90`, `escala-declarada-8` y `silencios-y-extra`. No baja ninguna fila de la base.

- [ ] **Step 5: Commit** (actualizar la base revisando el diff)

```bash
git commit -m "Emparejar sistemas y pentagramas por posicion, no por numero exacto"
```

---

### Task 3: El `.omr` solo se usa si cuadra con la imagen (C2)

**Files:**
- Modify: `superponer.py`, `_pentagramas_fiables(pentagramas, esperados, ancho_pt, alto_pt)`, que pasa a `_pentagramas_fiables(pentagramas, hallados_imagen, ancho_pt, alto_pt, espacio)`, y su llamada en `estampar`
- Test: `pruebas/test_emparejar.py` (añadir)

**Interfaces:**
- Consumes: `_emparejar_sistemas` y `detectar_todos_pentagramas` (Tarea 2).
- Produces: `_pentagramas_fiables(pentagramas_omr, hallados_imagen, ancho_pt, alto_pt, espacio) -> Optional[list]`. Se mantienen las comprobaciones de ahora (dentro del papel, sin solaparse) y se quita la de "tantos como sistemas". Además, si `hallados_imagen` tiene 2 o más pentagramas, se empareja `[p[0] for p in pentagramas_omr]` contra ellos y se rechaza si `|a - 1| > 0.02` o si algún emparejado se desvía más de `0.5 * espacio`. Si se rechaza el `.omr` de una página, también se ignoran sus cabezas (`plano.cabezas_omr[indice]`) en esa página.

- [ ] **Step 1: Write the failing tests**

```python
def test_omr_mal_escalado_se_rechaza():
    img = pent([74, 132, 189, 247])
    omr = pent([v * 1.064 + 5 for v in [74, 132, 189, 247]])
    assert superponer._pentagramas_fiables(omr, img, 596, 842, 4.2) is None

def test_omr_bueno_se_acepta():
    img = pent([74, 132, 189, 247])
    assert superponer._pentagramas_fiables(img, img, 596, 842, 4.2) == img

def test_sin_imagen_se_fia_del_omr():
    omr = pent([74, 132])
    assert superponer._pentagramas_fiables(omr, [], 596, 842, 4.2) == omr
```

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest pruebas/test_emparejar.py -k omr -v`
Expected: FAIL (`TypeError` por la firma nueva)

- [ ] **Step 3: Implement the new `_pentagramas_fiables` and the rejection of the page's heads in `estampar`**

- [ ] **Step 4: Run the tests and the battery**

Run: `python pruebas/correr.py`
Expected: "todo en orden". `fila%` y `ok%` ≥ 98 en `omr-mal-escalado`. `base-con-omr` y `anchos-rotos-con-omr` siguen igual.

- [ ] **Step 5: Commit**

```bash
git commit -m "No fiarse del .omr cuando sus pentagramas no estan donde dice la imagen"
```

---

### Task 4: La fila de números va en la primera franja libre bajo su pentagrama (C3)

**Files:**
- Modify: `superponer.py`: añadir `_pagina_gris` (aquí solo la firma; la caché va en la Tarea 6) y `_fila_libre`. En `estampar`, la línea `alturas[s] = inf + hueco * fraccion_hueco` pasa a llamar a `_fila_libre`. El parámetro `fraccion_hueco` se mantiene como respaldo cuando no hay imagen.
- Test: `pruebas/test_fila_libre.py` (nuevo), y se añade a `correr.py`

**Interfaces:**
- Produces: `_pagina_gris(pdf: Path, indice: int, dpi: int = 150) -> Optional["np.ndarray"]`: la página tal como se ve, en gris, `uint8`. None si no se puede renderizar.
- Produces: `_fila_libre(a: "np.ndarray", px_por_pt: float, xs: List[float], inf: float, limite: float, espacio: float, cuerpo: float) -> float`: devuelve la línea base, en puntos, de la fila de números de un sistema.
  - `xs`: las x (en puntos) de los números del sistema.
  - `limite`: el `sup` del pentagrama siguiente (o `alto_pt - 0.5 * espacio` si no hay).
  - Se mira solo la tinta de las columnas `[x - 0.35*cuerpo, x + 0.35*cuerpo]` de cada número.
  - Ventana: alto `0.72 * cuerpo` por encima de la base, con un margen de `0.3 * espacio` por arriba y por abajo.
  - Se recorre la base desde `inf + 1.2*espacio + 0.72*cuerpo` hacia abajo, en pasos de `0.25*espacio`, mientras `base + 0.3*espacio <= limite - 0.3*espacio`.
  - Devuelve la primera base cuya ventana tenga menos del 1 % de píxeles con tinta (`< umbral_tinta(a)`). Si ninguna lo cumple, la de menos tinta. Si el hueco no da ni para una ventana, `(inf + limite) / 2`.

- [ ] **Step 1: Write the failing tests** `pruebas/test_fila_libre.py`, sobre matrices numpy fabricadas en el test (página blanca de 800×600 px y `px_por_pt = 1`)

```python
def test_hueco_libre_pega_la_fila_al_pentagrama():
    y = superponer._fila_libre(blanca(), 1.0, [100, 200], inf=100, limite=200, espacio=5, cuerpo=7)
    assert 100 + 1.2*5 + 0.72*7 <= y <= 100 + 1.2*5 + 0.72*7 + 1.25

def test_esquiva_texto_bajo_el_pentagrama():
    a = blanca(); a[108:118, 80:220] = 0        # una "p" / casilla justo debajo
    y = superponer._fila_libre(a, 1.0, [100, 200], inf=100, limite=200, espacio=5, cuerpo=7)
    assert y - 0.72*7 >= 118

def test_nunca_pasa_del_pentagrama_siguiente():
    a = blanca(); a[100:140, :] = 0              # todo con tinta
    y = superponer._fila_libre(a, 1.0, [100], inf=100, limite=140, espacio=5, cuerpo=7)
    assert y <= 140 - 0.3*5

def test_ultimo_sistema_respeta_el_borde():
    y = superponer._fila_libre(blanca(), 1.0, [100], inf=780, limite=800 - 2.5, espacio=5, cuerpo=7)
    assert y <= 800 - 2.5
```

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest pruebas/test_fila_libre.py -v`
Expected: FAIL (`AttributeError: ... '_fila_libre'`)

- [ ] **Step 3: Implement `_pagina_gris` and `_fila_libre`, and call `_fila_libre` from `estampar`**

`estampar` ya tiene `xs` por sistema después de alinear (`colocadas`) y `cuerpos[s]` después de `_cuerpo_por_sistema`. La altura se calcula ahí, tras alinear y antes de dibujar. Las `alturas` que se escriben en la ficha de diagnóstico son las nuevas. La imagen va en coordenadas de vista, así que con `/Rotate` no hay que hacer nada aparte. Se comprueba con `girada-90` y `extra-girada-90`.

- [ ] **Step 4: Run the tests and the battery**

Run: `python pruebas/correr.py`
Expected: "todo en orden". `fila%` ≥ 99 en `apretada-agudas` y `letra-cantada`, y ≥ 99 en todos los casos que ya existían.

- [ ] **Step 5: Commit**

```bash
git commit -m "La fila de numeros busca la primera franja libre bajo su pentagrama"
```

---

### Task 5: La fuente de las cabezas es la que cuadra con el pentagrama (C4)

**Files:**
- Modify: `superponer.py`: añadir `_fuente_de_cabezas`. `_cabezas_texto` y `_alfabeto_de_cabezas` la usan en lugar de `max(grupos, key=len)`.
- Test: `pruebas/test_fila_libre.py`, o un `pruebas/test_cabezas_fuente.py` nuevo

**Interfaces:**
- Produces: `_fuente_de_cabezas(por_fuente: Dict[str, List[Tuple[float, float]]], bandas: List[Tuple[float, float]], espacio: float) -> Optional[str]`. Puntúa cada fuente con al menos 12 glifos por cuántos de ellos están en alguna banda (`sup - 4*espacio <= y <= inf + 4*espacio`) y cuadrados con el pentagrama: `abs(r - round(r)) <= 0.2`, con `r = (inf - y) / (espacio / 2)`. Gana la que más acumule. Devuelve None si ninguna llega a 12.
- `_cabezas_texto` y `_alfabeto_de_cabezas` reciben un parámetro nuevo, `bandas`: los pentagramas de la página en coordenadas de vista, `(sup, inf)`. Sin bandas, se elige como ahora.

- [ ] **Step 1: Write the failing test**

```python
def test_letra_cantada_no_gana_a_la_fuente_de_musica():
    bandas = [(100, 120)]
    musica = [(10*i, 120 - 2.5*(i % 9)) for i in range(15)]     # en pasos de medio espacio
    letra = [(7*i, 135.7 + 0.13*i) for i in range(40)]          # más glifos, desalineados
    assert superponer._fuente_de_cabezas({"Bravura": musica, "Times": letra}, bandas, 5.0) == "Bravura"
```

- [ ] **Step 2: Run to verify it fails.** Expected: `AttributeError`.
- [ ] **Step 3: Implement and wire it into both functions.** Los pentagramas ya medidos de la página se pasan como `bandas` desde `estampar` y `_fantasmas`.
- [ ] **Step 4: Run the battery.** Run: `python pruebas/correr.py`. Expected: `ok%` ≥ 99 y `fila%` ≥ 99 en `letra-cantada`, y nada baja.
- [ ] **Step 5: Commit** `"Elegir la fuente de las cabezas por cuadrar con el pentagrama, no por mayoria"`

---

### Task 6: Un solo renderizado por página

**Files:**
- Modify: `superponer.py`: `_pagina_gris` pasa a guardar en caché (la clave es `(str(pdf), mtime, indice, dpi)`, con un máximo de 8 entradas). La usan `detectar_pentagramas`, `_cabezas_imagen`, `_fantasmas` y `_fila_libre`, en lugar de abrir y renderizar cada una por su cuenta.
- Test: `pruebas/test_fila_libre.py` (añadir)

**Interfaces:**
- Consumes: `_pagina_gris` (Tarea 4).
- Produces: `limpiar_cache_paginas() -> None`. La llama `api._trabajar` al terminar cada trabajo, para no retener memoria entre trabajos.

- [ ] **Step 1: Write the failing test**

```python
def test_una_pagina_se_renderiza_una_vez(monkeypatch, tmp_path):
    rutas = Caso(paginas=1).generar(tmp_path)
    cuenta = contar_renders(monkeypatch)      # envuelve pdfium.PdfPage.render
    plano = superponer.preparar(cargar(rutas["musicxml"]), pdf=rutas["pdf"])
    superponer.estampar(rutas["pdf"], tmp_path / "s.pdf", plano)
    assert cuenta() == 1
```

- [ ] **Step 2: Run to verify it fails.** Expected: la cuenta da más de 1. Apuntar el número real y el tiempo de `python metricas.py --sinteticos` antes del cambio.
- [ ] **Step 3: Implement the cache and route the four callers through it.**
- [ ] **Step 4: Run the battery.** Run: `python pruebas/correr.py`. Expected: "todo en orden" y un tiempo total menor que el apuntado. Poner las dos cifras en el commit.
- [ ] **Step 5: Commit** `"Renderizar cada pagina una sola vez por trabajo"`

---

### Task 7: Validar con las partituras reales y documentar

Esta tarea necesita acceso de lectura a `/datos` del NAS (`usuario@host:puerto`, a través de `t3-vault`).

**Files:**
- Modify: `DESARROLLO.md` (sección "Estado medido" y "Lo que queda")
- Local, fuera de git: `corpus/<nombre>/partitura.pdf`, `export.mxl` y `libro.omr`, copiados de `/datos/<id>/`

- [ ] **Step 1:** Copiar al `corpus/` los 62 trabajos `listo` (el PDF original, el `.mxl` de `export/` y el `.omr`).
- [ ] **Step 2:** Medir el estado de partida con `163b66a`: `git stash; git checkout 163b66a -- superponer.py; python metricas.py corpus --json /tmp/antes.json; git checkout HEAD -- superponer.py`.
- [ ] **Step 3:** Medir con la rama: `python metricas.py corpus --base /tmp/antes.json --debug`. Expected: ninguna partitura baja de cobertura. Además, contando cabezas de glifo sin número y números sin cabeza (el script de evaluación de la sesión, sobre los `diagnostico.pdf`), el 4,7 % / 6,2 % de partida baja. Si alguna partitura empeora, se abre su `diagnostico.pdf` y se vuelve a la tarea que la afecta antes de seguir.
- [ ] **Step 4:** Escribir en `DESARROLLO.md` las cifras de antes y después y las causas C1–C5, con un enlace al spec.
- [ ] **Step 5: Commit** `"Medido sobre 62 partituras reales"`, push de `claude-mejora-posiciones` (la CI publica la imagen con la etiqueta de la rama) y PR contra `claude-posiciones`.
