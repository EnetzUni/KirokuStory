"""Give the house weapons the photos of «Imágenes de armas» (CampaignManager/data/armas_imagenes), uploaded to the image
store, instead of their icons: the house weapon, its variants of its same category and its other names
(weapon_photos.py). A picture a master chose is never changed; copies that showed the icon get the photo too.

    python manage.py fotos_armas

`cargar_demo`, `cargar_sokoku` and `cargar_armas_unicas` run it after loading. Running it again uploads nothing again.
"""
from django.core.management.base import BaseCommand

from CampaignManager.weapon_photos import give_weapon_photos


class Command(BaseCommand):
    help = "Give the house weapons (and their variants) the photos of data/armas_imagenes instead of their icons."

    def handle(self, *args, **options):
        templates, copies = give_weapon_photos()
        if options["verbosity"] >= 1:
            self.stdout.write(self.style.SUCCESS(f"Fotos nuevas: {templates} armas del catálogo y {copies} copias."))
