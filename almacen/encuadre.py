"""El encuadre de una imagen: qué parte se ve y con qué zoom, sin tocar el archivo original.

Va al final de su URL: «…/almacen/o/<uuid>.jpg#encuadre=50,30,1.4» (x e y en % del punto que se ve,
y el zoom, de 1 a 4). El fragmento (#…) no llega nunca al servidor: el navegador pide la imagen de
siempre. Al enseñarla, el CSS la recorta a la caja donde va (object-fit: cover) por ese punto:

    object-position: x% y%; scale: zoom; transform-origin: x% y%

El mismo encuadre vale para todas las cajas (la carta de turnos, la tarjeta de «Personajes», el avatar
redondo, la miniatura de un objeto). Se usa `scale` y no `transform`, porque las animaciones de los
estados de las cartas (temblar, flotar) mueven `transform`.
"""
import re

PATRON = re.compile(r"#encuadre=(\d{1,3}(?:\.\d+)?),(\d{1,3}(?:\.\d+)?),(\d(?:\.\d+)?)$")
POR_DEFECTO = (50.0, 20.0, 1.0)  # las caras suelen estar arriba: lo mismo que .retrato y .carta-retrato


def leer(url):
    """(x, y, zoom) del encuadre de una URL, o None si no tiene."""
    m = PATRON.search(url or "")
    if not m:
        return None
    x, y, z = (float(v) for v in m.groups())
    return min(max(x, 0), 100), min(max(y, 0), 100), min(max(z, 1), 4)


def estilo(url):
    """El estilo CSS de una imagen con encuadre ("" si no tiene: se queda el del CSS)."""
    encuadre = leer(url)
    if encuadre is None:
        return ""
    x, y, z = (f"{v:g}" for v in encuadre)
    return f"object-position:{x}% {y}%;scale:{z};transform-origin:{x}% {y}%"
