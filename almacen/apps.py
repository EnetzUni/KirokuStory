from django.apps import AppConfig
from django.conf import settings


class AlmacenConfig(AppConfig):
    """Kiroku Almacén: un «mini-S3» dentro del proyecto. Guarda cada imagen subida con sus bytes
    ORIGINALES (sin redimensionar, recomprimir ni tocar sus metadatos) y le da una URL pública
    /almacen/o/<uuid>.<ext>. Los modelos de Kiroku solo guardan esa URL (ImagenURLField)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "almacen"
    verbose_name = "Almacén de imágenes"

    def ready(self):
        for carpeta in (settings.ALMACEN_DATA_DIR, settings.ALMACEN_OBJETOS_DIR, settings.ALMACEN_TMP_DIR):
            carpeta.mkdir(parents=True, exist_ok=True)
        from . import signals
        signals.conectar()  # una imagen que deja de usarse se borra del almacén
