"""Identifica una imagen por su CONTENIDO. No modifica nada: Pillow solo se usa para leer el
formato real y las dimensiones, y para comprobar que el archivo no está dañado."""
import warnings

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

# Formato detectado por Pillow → (mime, extensión). Solo formatos que los navegadores muestran.
# SVG no (puede llevar JavaScript); HEIC, TIFF y BMP tampoco (casi ningún navegador los enseña).
FORMATOS_PERMITIDOS = {
    "JPEG": ("image/jpeg", "jpg"),
    "MPO": ("image/jpeg", "jpg"),  # JPEG de móvil o cámara con varias imágenes dentro: el navegador enseña la primera
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
    "GIF": ("image/gif", "gif"),
    "AVIF": ("image/avif", "avif"),  # solo si la versión de Pillow lo soporta
}
TIPOS_ACEPTADOS = sorted({mime for mime, _ in FORMATOS_PERMITIDOS.values()})

ORIENTACION_EXIF = 0x0112  # 274


def identificar(ruta):
    """Devuelve (mime, ext, ancho, alto) leyendo el CONTENIDO del archivo.
    No confía en la extensión ni en el Content-Type del cliente. No modifica el archivo."""
    max_pixeles = settings.ALMACEN_MAX_PIXELES
    Image.MAX_IMAGE_PIXELS = max_pixeles  # protege contra «decompression bombs»
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(ruta) as img:
                formato = img.format
                ancho, alto = img.size
                if formato not in FORMATOS_PERMITIDOS:
                    raise ValidationError(
                        f"Formato {formato or 'desconocido'} no admitido. Usa JPEG, PNG, WebP, GIF o AVIF.")
                if ancho * alto > max_pixeles:
                    raise ValidationError("La imagen tiene demasiados píxeles.")
                try:
                    orientacion = img.getexif().get(ORIENTACION_EXIF, 1)
                except Exception:
                    orientacion = 1
            _comprobar_que_esta_entera(ruta, formato)
    except ValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValidationError("La imagen tiene demasiados píxeles.")
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError):
        raise ValidationError("El archivo no es una imagen válida o está dañado.")

    if orientacion in (5, 6, 7, 8):  # rotada 90/270º: el navegador la mostrará girada
        ancho, alto = alto, ancho
    mime, ext = FORMATOS_PERMITIDOS[formato]
    return mime, ext, ancho, alto


def _comprobar_que_esta_entera(ruta, formato):
    """Lee el archivo entero para detectar uno truncado o corrupto, sin gastar mucha memoria.
    Solo se lee: el archivo del disco no cambia."""
    with Image.open(ruta) as img:
        if formato == "PNG":
            img.verify()  # recorre los bloques y comprueba sus CRC, sin descomprimir la imagen
            return
        if formato in ("JPEG", "MPO"):
            # El decodificador JPEG puede leer a 1/8 de tamaño: pasa por todos los datos con poca memoria.
            img.draft("RGB", (max(1, img.width // 8), max(1, img.height // 8)))
        img.load()
