"""El equivalente a una «lifecycle rule» de S3. Ejecútalo una vez al día:

    python manage.py limpiar_almacen             # borra
    python manage.py limpiar_almacen --simular   # solo cuenta lo que borraría

Borra las imágenes que ninguna URL de la base de datos usa (subidas y luego no guardadas,
cambiadas por otra o de algo ya borrado) cuando tienen más de ALMACEN_TTL_SIN_USO_HORAS, y los
archivos temporales de subidas cortadas de hace más de un día.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.template.defaultfilters import filesizeformat
from django.utils import timezone

from almacen.models import Objeto
from almacen.servicios import ids_en_uso


class Command(BaseCommand):
    help = "Borra las imágenes del almacén que no usa nadie desde hace tiempo y los temporales huérfanos."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="No borra nada: solo dice qué borraría")

    def handle(self, *args, **opts):
        ahora = timezone.now()
        limite = ahora - timedelta(hours=settings.ALMACEN_TTL_SIN_USO_HORAS)
        usados = ids_en_uso()

        n = liberado = 0
        for obj in Objeto.objects.filter(creado__lt=limite).exclude(pk__in=usados).iterator():
            n += 1
            liberado += obj.tamano
            if not opts["simular"]:
                obj.borrar()

        tmps = 0
        for f in settings.ALMACEN_TMP_DIR.glob("*"):
            if f.is_file() and f.stat().st_mtime < (ahora - timedelta(days=1)).timestamp():
                tmps += 1
                if not opts["simular"]:
                    f.unlink(missing_ok=True)

        verbo = "Se borrarían" if opts["simular"] else "Borradas"
        self.stdout.write(self.style.SUCCESS(
            f"{verbo}: {n} imágenes sin usar ({filesizeformat(liberado)}) · {tmps} temporales"))
