"""Las URLs de las imágenes se guardan completas (con ALMACEN_URL_PUBLICA delante). Si cambia el nombre
o el puerto con el que se llega al servidor, reescríbelas, y cambia también ALMACEN_URL_PUBLICA:

    python manage.py cambiar_url_almacen --de http://192.168.1.20:8000 --a http://kiroku-server:8000
    python manage.py cambiar_url_almacen --de http://192.168.1.20:8000 --a http://kiroku-server:8000 --aplicar
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from almacen.servicios import campos_de_imagen


class Command(BaseCommand):
    help = "Reescribe el prefijo de las URLs del almacén. Sin --aplicar solo muestra lo que haría."

    def add_arguments(self, parser):
        parser.add_argument("--de", required=True, help="Prefijo actual, ej. http://192.168.1.20:8000")
        parser.add_argument("--a", required=True, help="Prefijo nuevo, ej. http://kiroku-server:8000")
        parser.add_argument("--aplicar", action="store_true")

    def handle(self, *args, **o):
        de, a = o["de"].rstrip("/"), o["a"].rstrip("/")
        prefijo = de + "/almacen/o/"
        total = 0
        with transaction.atomic():
            for modelo, campo in campos_de_imagen():
                filas = modelo._default_manager.filter(**{f"{campo}__startswith": prefijo})
                for pk, url in filas.values_list("pk", campo):
                    total += 1
                    if o["aplicar"]:
                        modelo._default_manager.filter(pk=pk).update(**{campo: a + url[len(de):]})
        self.stdout.write(f"{total} imágenes afectadas")
        if o["aplicar"]:
            self.stdout.write(self.style.SUCCESS("URLs actualizadas. Cambia también ALMACEN_URL_PUBLICA."))
