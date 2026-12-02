"""Game rules 26 and 27 on the data already there.

- Every weapon template gets its damage per upgrade from the table (rules.DAMAGE_STEP_BY_WEAPON); copies take their
  template's.
- A weapon copy whose numbers differ from its template's (the bestiary's «Katana de general», 8 + dex, from the house
  Katana, 1 + dex) becomes a copy of a template of its own with exactly those numbers, so that a template's numbers are
  every copy's from now on and changing the Katana does not change the General's (equipment.split_weapon_variants).
- A master's own piece made before pieces had a campaign belongs to the campaign of those who carry it, if all are
  in one.
"""
from django.db import migrations

from CampaignManager.equipment import give_bespoke_pieces_their_campaign, set_damage_steps, split_weapon_variants


def forwards(apps, schema_editor):
    # What normalize_weapons() did then; the weapons' categories came later, with their field (migration 0043).
    set_damage_steps(apps)
    split_weapon_variants(apps)
    give_bespoke_pieces_their_campaign(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("CampaignManager", "0041_master_catalog_upgrades_and_fight_instances"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
