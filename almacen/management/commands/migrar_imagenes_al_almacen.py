"""Pasa al almacén las imágenes que se subieron cuando eran ImageField (archivos en MEDIA_ROOT):

    python manage.py migrar_imagenes_al_almacen --simular   # solo dice lo que haría
    python manage.py migrar_imagenes_al_almacen             # sube cada archivo y guarda su URL

Recorre cada ImagenURLField: un valor que no es una URL (http/https) es la ruta de un archivo de
media/ («retratos/aria.png»). Lo sube al almacén tal cual (sin tocar sus bytes) y guarda su URL.
Una misma imagen usada en varios sitios se sube una vez. NO borra nada de media/: hazlo a mano
cuando hayas comprobado que todo se ve bien. Se puede volver a ejecutar sin duplicar nada.
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from almacen.servicios import subir_rutas


class Command(BaseCommand):
    help = "Sube al almacén los archivos de MEDIA_ROOT a los que apuntan los campos de imagen y guarda su URL."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="No sube ni cambia nada: solo lo cuenta")
        parser.add_argument("--vaciar-fallidas", action="store_true",
                            help="Deja vacíos los campos cuyo archivo falta o no se puede subir (p. ej. un SVG)")

    def handle(self, *args, **opts):
        simular = opts["simular"]
        hechas, fallidas = subir_rutas(settings.MEDIA_ROOT, simular=simular)
        for modelo, campo, pk, valor, url in hechas:
            destino = "se subiría" if simular else f"-> {url}"
            self.stdout.write(f"{modelo._meta.label}.{campo} #{pk}: {valor} {destino}")
        for modelo, campo, pk, valor, motivo in fallidas:
            self.stdout.write(self.style.WARNING(f"{modelo._meta.label}.{campo} #{pk}: {valor}: {motivo}"))
            if opts["vaciar_fallidas"] and not simular:
                modelo._default_manager.filter(pk=pk).update(**{campo: ""})
        verbo = "Se subirían" if simular else "Subidas"
        vaciadas = " (vaciadas)" if fallidas and opts["vaciar_fallidas"] and not simular else ""
        self.stdout.write(self.style.SUCCESS(f"{verbo}: {len(hechas)} · con problemas: {len(fallidas)}{vaciadas}"))
