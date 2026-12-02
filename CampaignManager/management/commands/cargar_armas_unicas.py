"""Load the master's unique weapons («ARMAS ÚNICAS», the hidden tab of «DnD Mathing Math Ahh v2»), from
CampaignManager/data/armas_unicas.json, into the catalog of a campaign («Infinity Blade» unless --campana says another),
hidden from the players (game rule 28) until a master publishes them from «Catálogo».

Each one is a weapon template of the campaign with its numbers as the sheet gives them (its upgrades of series already
added), its category, its attacks (and the special ones with a cooldown: Unmake, Onda lunar…), its traits, and a text
with its rank, the rules of its base weapon, its unique traits, its lore and its inspiration. Its picture: its own photo
of «Imágenes de armas», or its base weapon's (data/armas_imagenes), uploaded to the image store. The house weapons get
their photos too (fotos_armas).

    python manage.py cargar_armas_unicas [--campana NAME_OR_ID] [--actualizar]

It can run again: a weapon already in the campaign is kept as it is (published or not, with its picture); --actualizar
rewrites its numbers and text from the file (and its copies', game rule 26), never whether it is hidden.
"""
import json
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from CampaignManager import bespoke
from CampaignManager.models import Attack, Campaign, Effect, Item, ItemEffect, Weapon
from CampaignManager.weapon_photos import Uploader, photo_path

DATA = Path(__file__).resolve().parents[2] / "data" / "armas_unicas.json"


def description(spec, arsenal):
    """The weapon's text: its rank and base, its base weapon's rules, its unique traits, its lore and inspiration."""
    upgrades = spec["upgrades"]
    more = 5 - upgrades
    rank = (f"{spec['rank']} · arma base: {spec['base']}. {upgrades} mejoras de serie (+{upgrades} al golpe, "
            f"{spec['upgrade_damage']} al daño), ya sumadas en sus números. "
            + (f"Admite {more} mejora{'s' if more != 1 else ''} más, hasta el tope de 5." if more > 0
               else "Está en el tope: no admite más mejoras."))
    parts = [rank]
    if spec.get("base_notes"):
        parts.append("Del arma base: " + " ".join(spec["base_notes"]))
    parts.append("Rasgos únicos:\n" + "\n".join(f"- {arsenal if line == '@arsenal' else line}" for line in spec["unique"]))
    if spec.get("lore"):
        parts.append(f"Lore: {spec['lore']}")
    if spec.get("inspiration"):
        parts.append(f"Inspiración: {spec['inspiration']}")
    return "\n\n".join(parts)


def step(spec):
    """What each damage upgrade adds: the file's, or its upgrades' damage divided among them («+9» in 3: +3)."""
    if "step" in spec:
        return spec["step"]
    return int(spec["upgrade_damage"].lstrip("+")) // spec["upgrades"]


def attack_data(spec, label, dice, extra, stat=None, **overrides):
    """What bespoke.save_attack() needs for one attack of the weapon: the weapon's range and armor damage unless the
    attack says other."""
    data = {"name": f"{spec['name']} · {label}", "dice": bespoke.parse_dice(dice), "extra": extra, "stat_bonus": stat,
            "range": spec.get("range", 1), "area": 0, "cooldown": 0,
            "pierce": spec.get("pierce", 0), "shred": spec.get("shred", 0)}
    data.update(overrides)
    return data


def attacks_of(spec):
    rows = []
    for row in spec["attacks"]:
        label, dice, extra, stat, overrides = (list(row) + [None, {}])[:5]
        rows.append(attack_data(spec, label, dice, extra, stat, **(overrides or {})))
    for special in spec.get("specials", []):
        special = dict(special)
        label, dice, extra, stat = special.pop("label"), special.pop("dice"), special.pop("extra", 0), special.pop("stat", None)
        rows.append(attack_data(spec, label, dice, extra, stat, **special))
    return rows


class Command(BaseCommand):
    help = "Load the unique weapons into a campaign's catalog, hidden from the players until a master publishes them."

    def add_arguments(self, parser):
        parser.add_argument("--campana", default="Infinity Blade", help="The campaign: its name or its id")
        parser.add_argument("--actualizar", action="store_true",
                            help="Rewrite the numbers and texts of the unique weapons already loaded")

    def handle(self, *args, **options):
        campaign = self.campaign(options["campana"])
        data = json.loads(DATA.read_text(encoding="utf-8"))
        weapons = data["weapons"]
        effects = {e.name: e for e in Effect.objects.filter(name__in={name for w in weapons for name, _ in w["traits"]})}
        missing = sorted({name for w in weapons for name, _ in w["traits"]} - set(effects))
        if missing:
            raise CommandError(f"Faltan rasgos en el catálogo ({', '.join(missing)}): carga antes armas_caseras.")
        for spec in weapons:
            if not photo_path(spec["photo"]).is_file():
                raise CommandError(f"Falta la imagen {spec['photo']}.jpg de «{spec['name']}» en data/armas_imagenes.")
        # The pictures go to the image store before the transaction (an upload is a file, not a row to roll back).
        uploader = Uploader()
        pictures = {spec["name"]: uploader.url(spec["photo"]) for spec in weapons}
        new = updated = kept = 0
        with transaction.atomic():
            for spec in weapons:
                item = Item.objects.filter(template__isnull=True, campaign=campaign, name=spec["name"]) \
                    .select_related("weapon").first()
                if item is None:
                    self.create(spec, campaign, pictures[spec["name"]], data["arsenal_del_vil"], effects)
                    new += 1
                elif options["actualizar"]:
                    self.update(item, spec, pictures[spec["name"]], data["arsenal_del_vil"], effects)
                    updated += 1
                else:
                    kept += 1
        call_command("fotos_armas", verbosity=0)
        self.stdout.write(self.style.SUCCESS(
            f"Armas únicas en «{campaign.name}»: {new} nuevas (ocultas a los jugadores), {updated} reescritas, "
            f"{kept} que ya estaban."))

    def campaign(self, key):
        found = Campaign.objects.filter(pk=int(key)) if str(key).isdigit() else Campaign.objects.filter(name=key)
        campaign = found.first()
        if campaign is None:
            raise CommandError(f"No existe la campaña «{key}»: dila con --campana (su id o su nombre).")
        return campaign

    def set_numbers(self, weapon, spec, effects):
        """Its to hit, category, step, attacks and traits, as the file says. Returns the attack rows it had."""
        weapon.to_hit, weapon.category, weapon.damage_per_upgrade = spec["to_hit"], spec["category"], step(spec)
        weapon.save()
        old = list(weapon.attacks.all())
        weapon.attacks.set([bespoke.save_attack(row) for row in attacks_of(spec)])
        ItemEffect.objects.filter(item=weapon.item).delete()
        ItemEffect.objects.bulk_create(ItemEffect(item=weapon.item, effect=effects[name], value=value)
                                       for name, value in spec["traits"])
        return old

    def create(self, spec, campaign, picture, arsenal, effects):
        item = Item.objects.create(name=spec["name"], description=description(spec, arsenal), image=picture,
                                   campaign=campaign, hidden=True)
        self.set_numbers(Weapon(item=item), spec, effects)

    def update(self, item, spec, picture, arsenal, effects):
        """Its numbers and text from the file, and its copies' (game rule 26); its picture only if it had none, and
        whether it is hidden, as the master left it."""
        before = item.snapshot()
        item.description = description(spec, arsenal)
        item.image = item.image or picture
        item.save(update_fields=["description", "image"])
        weapon = getattr(item, "weapon", None) or Weapon(item=item)
        old = self.set_numbers(weapon, spec, effects)
        Item.objects.select_related("weapon").get(pk=item.pk).sync_copies(before)
        Attack.objects.filter(pk__in=[a.pk for a in old], weapon__isnull=True, spell__isnull=True).delete()
