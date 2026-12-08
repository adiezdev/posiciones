# Por qué faltan números o salen mal: hallazgos medidos

Fecha: 2026-12-08. Rama de partida: `claude-posiciones` @ `163b66a` (la que
corre en el NAS; `main` va 21 commits por detrás y no se toca).

## Petición

> A veces no pone el número, otras no pone el número correcto. Quiero que
> funcione con partituras apretadas ("angostas") o con cualquier partitura
> que le pase.

## Cómo se midió

- 62 trabajos distintos descargados del despliegue (`/api/trabajos/{id}/pdf`
  y `/revision`), 105 páginas.
- En los PDF vectoriales, las cabezas se sacan de los glifos de la fuente
  musical (sin la Helvetica de nuestras cifras) y se emparejan una a una con
  los números estampados, sistema a sistema.
- Resultado global (PDF vectoriales): **4,7 %** de cabezas sin número y
  **6,2 %** de números sin cabeza debajo. Hay mucha concentración: 8 de 62
  partituras suman más del 70 % de los fallos.

## Causas raíz encontradas (con evidencia)

### C1. Número de sistemas y de pentagramas distinto: la página cae a la escala declarada

`estampar` solo usa pentagramas medidos si hay **exactamente** tantos como
sistemas tiene la página en el MusicXML (`len(pentagramas) == len(en_pagina)`).
En 9 páginas reales el PDF tiene un pentagrama más que el MusicXML (Audiveris
se salta uno: el de la entrada, uno de solo percusión, uno de compases de
espera...). Entonces el `.omr` se descarta (`_pentagramas_fiables`), la
detección por imagen con `esperados=n` busca un subconjunto de n que no
existe o escoge uno equivocado, y la página cae a la escala vertical
declarada por Audiveris, que se desvía hasta un 10 %. Los números bajan
progresivamente hasta caer encima del pentagrama siguiente.
Ejemplo: *La Fuga* p0 (13 pentagramas, 11 sistemas).

### C2. Geometría del `.omr` mal escalada y aceptada sin mirar la imagen

`omr.escala_a_puntos` deduce píxeles→puntos de la escala global del MusicXML
y la interlínea de la hoja. En *Trombón 2 - El sueño de Parranda* p1 eso da
pentagramas cada 61,2 pt cuando en el PDF están cada 57,5 pt (desvío de hasta
11,5 espacios al final de la página). `_pentagramas_fiables` solo comprueba
cuántos son y que caigan dentro del papel, así que lo acepta, y los números
de toda la página quedan dentro o encima del pentagrama equivocado.

### C3. La altura de la fila de números es "mitad del hueco": choca en partituras apretadas

`alturas[s] = inf + hueco * fraccion_hueco` (0,48). En partituras apretadas o
con notas agudas, casillas de 1ª/2ª, textos o letra encima del sistema
siguiente, esa línea cae sobre ellos. Se ve en *CAMELA* y en *Barrocalles*
(casillas "1." "2." y el texto "Torero"). Es el parámetro que el historial
sube y baja seis veces (0,48 / 0,52 / 0,54 ...): un número fijo no puede
valer para todos los diseños.

### C4. La fuente de las cabezas se elige por mayoría en toda la página

`_cabezas_texto` y `_alfabeto_de_cabezas` se quedan con la fuente que más
glifos "de tamaño de cabeza" tiene en la página. En páginas con letra
cantada, las letras (o, a, e) pueden ganar a la fuente musical, y entonces
los números se reajustan sobre letras o se marcan como "sin cabeza".
Ejemplo: *¡Adios kojones!* p0.

### C5. La batería no mide la altura

`depurar.comparar` mide solo el error en x y empareja por índice de sistema,
así que un número estampado bajo el pentagrama equivocado o encima de otro
sistema cuenta como acierto. Por eso los sintéticos dan 100 % y el
despliegue no. Además, el sintético declara una geometría exacta y nunca
tiene pentagramas de más, notas agudas que invadan el hueco ni letra.

## Optimización

Cada página se renderiza varias veces por trabajo (`detectar_pentagramas`
con varios `esperados`, `_cabezas_imagen`, `_fantasmas`) y el PDF se abre
otras tantas. Un renderizado en caché por (pdf, página, dpi) lo elimina.

## Fuera de alcance

- Notas que Audiveris no lee: el rescate (`rescatar`) sigue apagado por
  defecto, como se decidió en `30167b0`.
- Altura mal leída por el OMR: no se puede corregir desde aquí.
- Vía B (redibujar con MuseScore).
