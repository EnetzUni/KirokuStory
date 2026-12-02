"""Load the whole demo, in order, on a freshly migrated database:

1. datos_iniciales_srd: the SRD 5.2.1 rules catalog (no weapons).
2. armas_caseras: our homemade weapons.
3. clases_aegis: our own classes (the Arcane Warrior), made from SRD classes.
   A database that had the SRD catalog before gets them from migration 0032.
4. demo_campana: the prototype's campaigns, users and everything in them.

Then it uploads the demo images (maps, in fixtures/demo_media) to the image store (app
«almacen»), as they are, and saves their URLs, and gives the catalog's items and spells their
pictures (catalog_images.py: icons of game-icons.net, by URL), and the house weapons their photos (fotos_armas,
uploaded to the store). The fixtures have fixed
primary keys, so load them only once, into empty tables:

    python manage.py migrate
    python manage.py cargar_demo
"""
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from almacen.servicios import subir_rutas
from CampaignManager.equipment import normalize_weapons
from CampaignManager.models import Campaign, Race

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
FIXTURE_ORDER = ["datos_iniciales_srd", "armas_caseras", "clases_aegis", "demo_campana"]


class Command(BaseCommand):
    help = "Load the rules fixtures and the demo campaigns, in order."

    def handle(self, *args, **options):
        if Race.objects.exists() or Campaign.objects.exists():
            raise CommandError(
                "The database already has data. The fixtures have fixed ids and would overwrite rows: "
                "start from an empty database (delete db.sqlite3 and run migrate)."
            )
        for name in FIXTURE_ORDER:
            call_command("loaddata", name, verbosity=options["verbosity"])
        # Fixtures skip the code: the damage per upgrade and the weapon variants as migration 0042 leaves them.
        normalize_weapons()
        # The fixtures name each image by its file in demo_media («demo/valcendra.png»): upload them.
        _, failed = subir_rutas(FIXTURES / "demo_media")
        for model, field, pk, value, reason in failed:
            self.stdout.write(self.style.WARNING(f"{model._meta.label}.{field} #{pk}: {value}: {reason}"))
        call_command("imagenes_catalogo", verbosity=options["verbosity"])
        # The house weapons: the photos of «Imágenes de armas» (data/armas_imagenes) instead of their icons.
        call_command("fotos_armas", verbosity=options["verbosity"])
        self.stdout.write(self.style.SUCCESS(
            "Demo loaded. Users carlos (master), lucia, iker, ane and unai; admin roles: nerea (rules) and mikel (campaigns); password: mesa-demo-2026."
        ))
