"""Cuántas imágenes hay, cuánto ocupan y cuánto disco queda:

    python manage.py estado_almacen
"""
import shutil

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Sum
from django.template.defaultfilters import filesizeformat

from almacen.models import Objeto
from almacen.servicios import ids_en_uso


class Command(BaseCommand):
    help = "Muestra el número de imágenes del almacén, lo que ocupan y el espacio libre en el disco."

    def handle(self, *args, **opts):
        disco = shutil.disk_usage(settings.ALMACEN_DATA_DIR)
        total = Objeto.objects.count()
        sin_usar = Objeto.objects.exclude(pk__in=ids_en_uso()).count()
        guardado = Objeto.objects.aggregate(t=Sum("tamano"))["t"] or 0
        self.stdout.write(f"Carpeta:        {settings.ALMACEN_DATA_DIR}")
        self.stdout.write(f"URL pública:    {settings.ALMACEN_URL_PUBLICA or '(sin configurar)'}")
        self.stdout.write(f"Imágenes:       {total} ({sin_usar} sin usar)")
        self.stdout.write(f"Ocupan:         {filesizeformat(guardado)}")
        self.stdout.write(f"Disco libre:    {filesizeformat(disco.free)} de {filesizeformat(disco.total)}")
        if disco.free < settings.ALMACEN_MIN_ESPACIO_LIBRE:
            self.stdout.write(self.style.ERROR(
                f"Quedan menos de {filesizeformat(settings.ALMACEN_MIN_ESPACIO_LIBRE)}: las subidas se rechazan (507)."))
