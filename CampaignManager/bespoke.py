"""Pieces a master makes by hand for one character: a race, a class, a unique weapon
or an armor of their own. Used by the NPC creator and by the master's sheet editor.

They are catalog entries marked `bespoke`, so players never see them in their lists;
weapons and armor are templates the character carries a copy of, as the rules ask.
"""
import re

from django.db import transaction

from . import rules
from .equipment import guess_category
from .models import Armor, ArmorDamage, ArmorType, Attack, CharacterClass, DiceRoll, Inventory, Item, Race, Weapon

ARMOR_TYPE_NAMES = ["Ligera", "Media", "Pesada"]
DICE = re.compile(r"^\s*(\d+)\s*d\s*(\d+)\s*$", re.IGNORECASE)


def armor_type_names():
    """The usual three plus any other type the catalog has."""
    names = list(ARMOR_TYPE_NAMES)
    for name in ArmorType.objects.order_by("type").values_list("type", flat=True):
        if name not in names:
            names.append(name)
    return names


def parse_dice(text):
    """«2d6 + 1d4» -> [(2, 6), (1, 4)]. Empty text: no dice. ValueError if it is not dice."""
    dice = []
    for part in (text or "").split("+"):
        if not part.strip():
            continue
        match = DICE.match(part)
        if match is None:
            raise ValueError(part.strip())
        amount, sides = int(match.group(1)), int(match.group(2))
        if not (1 <= amount <= 50 and 2 <= sides <= 100):
            raise ValueError(part.strip())
        dice.append((amount, sides))
    return dice


def race(name, speed):
    """A race of the master's own, reused if one with that name was already made."""
    existing = Race.objects.filter(bespoke=True, name__iexact=name.strip()).first()
    return existing or Race.objects.create(name=name.strip(), speed=speed or 9, bespoke=True,
                                           description="Raza creada por el máster.")


def char_class(name, magic):
    existing = CharacterClass.objects.filter(bespoke=True, name__iexact=name.strip()).first()
    if existing:
        return existing
    return CharacterClass.objects.create(name=name.strip(), primary_ability="—", magic=magic or CharacterClass.Magic.NINGUNA,
                                         bespoke=True, description="Clase creada por el máster.")


def dice_rows(dice, per_extra_level=False):
    """DiceRoll rows for [(amount, sides)]: the catalog's own when they exist (attacks share them), else new ones."""
    rows = []
    for amount, sides in dice:
        row = (DiceRoll.objects.filter(amount=amount, sides=sides, per_extra_level=per_extra_level).order_by("pk").first()
               or DiceRoll.objects.create(amount=amount, sides=sides, per_extra_level=per_extra_level))
        rows.append(row)
    return rows


def armor_damage_rows(pierce=0, shred=0):
    """ArmorDamage rows for a penetrante and a triturante amount (0: none), shared like dice."""
    rows = []
    for kind, amount in ((ArmorDamage.Type.PENETRATING, pierce), (ArmorDamage.Type.SHREDDING, shred)):
        if amount:
            rows.append(ArmorDamage.objects.filter(type=kind, amount=amount).order_by("pk").first()
                        or ArmorDamage.objects.create(type=kind, amount=amount))
    return rows


def save_attack(data, attack=None):
    """An attack from the master's form (forms.AttackForm.attack_data): `attack` changed in place, or a new one.
    Its dice, the dice per extra level (spells) and its armor damage are set again. Returns the attack."""
    attack = attack or Attack()
    attack.name, attack.extra, attack.range = data["name"][:100], data.get("extra") or 0, data.get("range")
    attack.area, attack.cooldown = data.get("area") or 0, data.get("cooldown") or 0
    attack.stat_bonus = data.get("stat_bonus") or None
    attack.save()
    attack.dice.set(dice_rows(data.get("dice", [])) + dice_rows(data.get("scaling", []), per_extra_level=True))
    attack.armor_damages.set(armor_damage_rows(data.get("pierce") or 0, data.get("shred") or 0))
    return attack


@transaction.atomic
def weapon(data, campaign=None):
    """A unique weapon from the form data (BespokeWeaponFields.weapon_data). Returns the template, the campaign's
    own (game rule 27)."""
    item = Item.objects.create(name=data["name"], description=data.get("description", ""), bespoke=True,
                               image=data.get("image") or "", campaign=campaign)
    bonus, stat = data.get("hit_bonus") or 0, data.get("hit_stat") or "str"
    to_hit = f"{bonus} + {stat}" if bonus else stat
    new = Weapon.objects.create(item=item, to_hit=to_hit, damage_per_upgrade=rules.damage_step_for(data["name"]))
    attack = save_attack({"name": data["name"], "extra": data.get("extra"), "range": data.get("range"),
                          "stat_bonus": data.get("stat_bonus"), "dice": data.get("dice", []),
                          "pierce": data.get("pierce"), "shred": data.get("shred")})
    new.attacks.add(attack)
    new.category = guess_category(new)  # by its attack and its name (equipment.py)
    new.save(update_fields=["category"])
    return item


@transaction.atomic
def armor(data, campaign=None):
    """An armor of the master's own: its type and its total AP and magic AP. Returns the template, the campaign's
    own (game rule 27)."""
    armor_type, _ = ArmorType.objects.get_or_create(type=data["type"], defaults={"ap": 0, "magic_ap": 0})
    item = Item.objects.create(name=data["name"], description=data.get("description", ""), bespoke=True,
                               image=data.get("image") or "", campaign=campaign)
    # The character's AP is the piece's AP plus its type's: the piece takes the rest.
    Armor.objects.create(item=item, armor_type=armor_type, ap=(data.get("ap") or 0) - armor_type.ap,
                         magic_ap=(data.get("magic_ap") or 0) - armor_type.magic_ap)
    return item


@transaction.atomic
def give(character, template, equip=True):
    """The character carries a copy of a weapon or armor template, equipped if asked.
    An armor equipped this way takes the place of the one worn before (one armor at a time)."""
    copy = template.make_copy()
    Inventory.objects.create(character=character, item=copy, quantity=1)
    if equip:
        if hasattr(copy, "armor"):
            Armor.objects.filter(equipped=True, item__inventory__character=character).update(equipped=False)
            Armor.objects.filter(item=copy).update(equipped=True)
        Weapon.objects.filter(item=copy).update(equipped=True)
    return copy
