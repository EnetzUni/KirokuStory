"""Give a picture to every item template and spell of the catalog that has none: an icon of
game-icons.net, black on white (CampaignManager/catalog_images.py), by its name or the words in it.
Pictures already chosen are never changed. Copies show their template's.

    python manage.py imagenes_catalogo

`cargar_demo`, `cargar_sokoku` and `populate` run it after loading, and migration 0039 ran it on the
databases that already had the catalog: use it for items or spells added later without a picture.
"""
from django.core.management.base import BaseCommand

from CampaignManager.catalog_images import fill_images
from CampaignManager.models import Item, Spell


class Command(BaseCommand):
    help = "Give the catalog's items, weapons, armor and spells without a picture an icon of game-icons.net."

    def handle(self, *args, **options):
        items, spells = fill_images(Item, Spell)
        self.stdout.write(self.style.SUCCESS(f"Imágenes nuevas: {items} objetos y {spells} conjuros."))
