"""Pictures for the rules catalog.

- Spells get a picture too (`Spell.image`), like items, weapons and armor.
- Every item template and spell without a picture gets an icon of game-icons.net, black on white
  (CampaignManager/catalog_images.py): a database that already has the catalog, here; an empty one,
  when `cargar_demo` (or `populate`) loads it after the migrations. Pictures already chosen stay.
"""
import almacen.fields
from django.db import migrations

from CampaignManager.catalog_images import fill_images


def give_pictures(apps, schema_editor):
    fill_images(apps.get_model("CampaignManager", "Item"), apps.get_model("CampaignManager", "Spell"))


class Migration(migrations.Migration):

    dependencies = [
        ('CampaignManager', '0038_combat_by_sides'),
    ]

    operations = [
        migrations.AddField(
            model_name='spell',
            name='image',
            field=almacen.fields.ImagenURLField(blank=True, encuadre='objeto', help_text="URL of a picture of the spell (the image store's or another site's)", max_length=1000),
        ),
        migrations.RunPython(give_pictures, migrations.RunPython.noop),
    ]
