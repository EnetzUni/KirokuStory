"""Combat by sides (Aegis, game rule 22).

- A fight goes by sides (`Encounter.by_sides`): each round one side plays its whole phase and then the other,
  the side of the highest initiative first unless the master chooses (`Encounter.first_side`). Each fighter
  remembers whether it has acted this round and the free actions it has spent (`Combatant.acted`,
  `Combatant.free_actions_used`).
- The fights already there take their campaign's ruleset: by sides in Aegis, one by one in the SRD.
"""
from django.db import migrations, models


def one_by_one_in_srd(apps, schema_editor):
    Encounter = apps.get_model("CampaignManager", "Encounter")
    Encounter.objects.exclude(campaign__ruleset="aegis").update(by_sides=False)


class Migration(migrations.Migration):

    dependencies = [
        ('CampaignManager', '0037_image_framing'),
    ]

    operations = [
        migrations.AddField(
            model_name='combatant',
            name='acted',
            field=models.BooleanField(default=False, help_text='By sides: it has acted this round'),
        ),
        migrations.AddField(
            model_name='combatant',
            name='free_actions_used',
            field=models.PositiveSmallIntegerField(default=0, help_text='By sides: free actions spent this round'),
        ),
        migrations.AddField(
            model_name='encounter',
            name='by_sides',
            field=models.BooleanField(default=True, help_text='Turns by sides (Aegis): each side plays its whole phase, the side of the highest initiative first. Off: one by one'),
        ),
        migrations.AddField(
            model_name='encounter',
            name='first_side',
            field=models.CharField(blank=True, choices=[('grupo', 'Con el grupo'), ('enemigos', 'Contra el grupo')], help_text='By sides: the side that attacks first. Empty: the side of the highest initiative', max_length=10),
        ),
        migrations.RunPython(one_by_one_in_srd, migrations.RunPython.noop),
    ]
