from django.db import migrations

# Two more states join the catalog of adverse effects, each with its GIF (fx.py); Cansancio gets its own (a sweat drop
# for each level).
NEW = [
    ("Ralentizado", "Su velocidad se reduce a la mitad, tiene −2 a la CA y a las tiradas de salvación de Destreza y no "
                    "puede usar reacciones. En cada activación solo puede usar 1 acción.", "ralentizado"),
    ("Drenado mágico", "Su magia se escapa: mientras dure, no puede usar magia (ni lanzar conjuros, ni gastar puntos de "
                       "magia, ni usar los añadidos de la magia de combate).", "drenado"),
]


def add_states(apps, schema_editor):
    Effect = apps.get_model("CampaignManager", "Effect")
    for name, text, gif in NEW:
        if not Effect.objects.filter(name=name, campaign__isnull=True).exists():
            Effect.objects.create(name=name, description=text, gif=gif)
    Effect.objects.filter(name="Cansancio", campaign__isnull=True).update(gif="cansancio")


def remove_states(apps, schema_editor):
    Effect = apps.get_model("CampaignManager", "Effect")
    Effect.objects.filter(name__in=[name for name, *_ in NEW], campaign__isnull=True).delete()
    Effect.objects.filter(name="Cansancio", campaign__isnull=True).update(gif="")


class Migration(migrations.Migration):

    dependencies = [
        ('CampaignManager', '0047_character_silhouette'),
    ]

    operations = [
        migrations.RunPython(add_states, remove_states),
    ]
