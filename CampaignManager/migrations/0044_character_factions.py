"""Factions in «Personajes» (game rule 29).

- `Character.faction`: a page of the world of the category «Facción». A sheet already linked to exactly one faction page
  (Page.sheets: the bestiary's troops of a faction) gets that one; the rest, none, until the master gives it one.
- `Character.friendly`: an NPC friendly to the party. Without a faction, a friendly person goes to «Conocidos».
"""
import django.db.models.deletion
from django.db import migrations, models


def factions_from_pages(apps, schema_editor):
    Page = apps.get_model("CampaignManager", "Page")
    Character = apps.get_model("CampaignManager", "Character")
    linked = {}
    for page in Page.objects.filter(category="faccion").prefetch_related("sheets"):
        for character in page.sheets.all():
            linked.setdefault(character.pk, []).append(page.pk)
    for pk, pages in linked.items():
        if len(pages) == 1:
            Character.objects.filter(pk=pk).update(faction_id=pages[0])


class Migration(migrations.Migration):

    dependencies = [
        ('CampaignManager', '0043_hidden_pieces_and_weapon_categories'),
    ]

    operations = [
        migrations.AddField(
            model_name='character',
            name='faction',
            field=models.ForeignKey(blank=True, help_text='Its faction: a world page of the category «Facción». Empty: none', limit_choices_to={'category': 'faccion'}, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='members', to='CampaignManager.page'),
        ),
        migrations.AddField(
            model_name='character',
            name='friendly',
            field=models.BooleanField(default=False, help_text="Only for NPCs: friendly to the party. Without a faction, a friendly person is one of the party's «Conocidos»"),
        ),
        migrations.RunPython(factions_from_pages, migrations.RunPython.noop),
    ]
