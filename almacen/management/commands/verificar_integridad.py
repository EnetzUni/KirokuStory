"""Comprueba que la base de datos y el disco coinciden. Úsalo tras restaurar una copia de seguridad:

    python manage.py verificar_integridad --hash
"""
import hashlib

from django.conf import settings
from django.core.management.base import BaseCommand

from almacen.models import Objeto


class Command(BaseCommand):
    help = "Comprueba que BD y disco coinciden. Con --hash recalcula el SHA-256 de cada archivo."

    def add_arguments(self, parser):
        parser.add_argument("--hash", action="store_true", help="Recalcular SHA-256 (lento)")

    def handle(self, *args, **opts):
        problemas = 0
        conocidos = set()
        for obj in Objeto.objects.iterator():
            ruta = obj.ruta_absoluta
            conocidos.add(ruta.resolve())
            if not ruta.exists():
                self.stdout.write(self.style.ERROR(f"FALTA archivo: {obj.id}"))
                problemas += 1
                continue
            if ruta.stat().st_size != obj.tamano:
                self.stdout.write(self.style.ERROR(f"TAMAÑO distinto: {obj.id}"))
                problemas += 1
            if opts["hash"]:
                h = hashlib.sha256()
                with open(ruta, "rb") as f:
                    for bloque in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(bloque)
                if h.hexdigest() != obj.sha256:
                    self.stdout.write(self.style.ERROR(f"HASH distinto (archivo alterado): {obj.id}"))
                    problemas += 1

        for f in settings.ALMACEN_OBJETOS_DIR.rglob("*.*"):
            if f.is_file() and f.resolve() not in conocidos:
                self.stdout.write(self.style.WARNING(f"Archivo huérfano (sin registro): {f}"))
                problemas += 1

        estilo = self.style.SUCCESS if problemas == 0 else self.style.ERROR
        self.stdout.write(estilo(f"Problemas encontrados: {problemas}"))
