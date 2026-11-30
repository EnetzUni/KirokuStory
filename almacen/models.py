import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.urls import reverse


class Objeto(models.Model):
    """Un archivo guardado en el almacén. El archivo en disco es SIEMPRE el original intacto."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ext = models.CharField(max_length=10)               # derivada del formato REAL detectado
    mime = models.CharField(max_length=50)
    tamano = models.BigIntegerField()                    # bytes
    sha256 = models.CharField(max_length=64, db_index=True)
    ancho = models.PositiveIntegerField(null=True)       # dimensiones de visualización (orientación EXIF aplicada)
    alto = models.PositiveIntegerField(null=True)
    nombre_original = models.CharField(max_length=255, blank=True)  # solo informativo, nunca se usa como ruta
    subido_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="objetos_almacen")
    creado = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-creado"]
        verbose_name = "imagen del almacén"
        verbose_name_plural = "imágenes del almacén"

    def __str__(self):
        return self.nombre_original or self.nombre_archivo

    @property
    def nombre_archivo(self) -> str:
        return f"{self.id}.{self.ext}"

    @property
    def ruta_absoluta(self) -> Path:
        h = self.id.hex
        return Path(settings.ALMACEN_OBJETOS_DIR) / h[:2] / h[2:4] / self.nombre_archivo

    @property
    def url(self) -> str:
        """La URL que se guarda en los modelos y va en <img src>. Lleva ALMACEN_URL_PUBLICA delante:
        la dirección con la que los NAVEGADORES llegan a Kiroku (nunca «localhost» en producción)."""
        return settings.ALMACEN_URL_PUBLICA + reverse("almacen:servir", kwargs={"pk": self.id, "ext": self.ext})

    def a_json(self) -> dict:
        return {
            "id": str(self.id),
            "url": self.url,
            "mime": self.mime,
            "ext": self.ext,
            "tamano": self.tamano,
            "sha256": self.sha256,
            "ancho": self.ancho,
            "alto": self.alto,
            "nombre_original": self.nombre_original,
            "creado": self.creado.isoformat(),
        }

    def borrar(self):
        """Borra archivo y registro. Idempotente."""
        ruta = self.ruta_absoluta
        ruta.unlink(missing_ok=True)
        for carpeta in (ruta.parent, ruta.parent.parent):  # limpia carpetas vacías
            try:
                carpeta.rmdir()
            except OSError:
                break
        self.delete()
