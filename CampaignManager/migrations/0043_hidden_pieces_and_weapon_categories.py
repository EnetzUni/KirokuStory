"""Hidden pieces and weapon categories (game rule 28).

- `Item.hidden`: a piece of the catalog the players do not see until a master publishes it (the unique weapons that
  `cargar_armas_unicas` loads start so). Every piece already there stays visible.
- `Weapon.category`: ranged, light, medium or heavy, how «Catálogo» sorts the weapons. Every weapon already there gets
  one by its name, its attacks and its damage step (equipment.set_weapon_categories); copies take their template's.
"""
from django.db import migrations, models

from CampaignManager.equipment import set_weapon_categories


def give_categories(apps, schema_editor):
    set_weapon_categories(apps)


class Migration(migrations.Migration):

    dependencies = [
        ('CampaignManager', '0042_weapon_variants_and_damage_steps'),
    ]

    operations = [
        migrations.AddField(
            model_name='item',
            name='hidden',
            field=models.BooleanField(default=False, help_text='Templates only: hidden from the players until a master publishes it (the unique weapons start hidden)'),
        ),
        migrations.AddField(
            model_name='weapon',
            name='category',
            field=models.CharField(blank=True, choices=[('distancia', 'A distancia'), ('ligera', 'Ligera'), ('media', 'Media'), ('pesada', 'Pesada')], default='', help_text='Ranged, light, medium or heavy: how the catalog sorts it', max_length=10),
        ),
        migrations.RunPython(give_categories, migrations.RunPython.noop),
    ]
