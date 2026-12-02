"""NPCs in the party, hidden characters and NPCs who are persons (game rules 23 to 25).

- A master can make an NPC part of the party, for a while or for good (`Character.in_party`).
- A character can be hidden from the players: out of every list they see (`Character.hidden`).
- An NPC is a person of its own, with a name (`Character.unique_person`), or a generic one (Bandido): only a person
  dies; a generic one comes into every fight whole. Every NPC already there starts as generic, except the dead ones:
  they died as persons, so they stay dead. The master marks the others (the bestiary's come marked from its data).
"""
from django.db import migrations, models


def the_dead_were_persons(apps, schema_editor):
    Character = apps.get_model("CampaignManager", "Character")
    Character.objects.filter(is_npc=True, dead=True).update(unique_person=True)


class Migration(migrations.Migration):

    dependencies = [
        ('CampaignManager', '0039_catalog_pictures'),
    ]

    operations = [
        migrations.AddField(
            model_name='character',
            name='hidden',
            field=models.BooleanField(default=False, help_text='Hidden from the players: out of the lists they see (a spoiler). Its own player and the masters still see it'),
        ),
        migrations.AddField(
            model_name='character',
            name='in_party',
            field=models.CharField(blank=True, choices=[('', 'No'), ('temporal', 'Temporal'), ('definitivo', 'Definitivo')], default='', help_text='Only for NPCs: part of the party for a while (temporal) or for good (definitivo). Empty: not in it', max_length=10),
        ),
        migrations.AddField(
            model_name='character',
            name='unique_person',
            field=models.BooleanField(default=False, help_text='Only for NPCs: a person of its own (Ausar el Vil), not a generic one (Bandido). Only a person can die'),
        ),
        migrations.RunPython(the_dead_were_persons, migrations.RunPython.noop),
    ]
