"""Weapons: the template's numbers are everyone's (game rule 26).

A weapon template («Katana») holds the global numbers: to hit, attacks and traits. Every copy of it, whoever carries
it, has those numbers (Item.sync_copies() keeps them so when a master changes the template); a named character's copy
adds its own upgrades on top, and only those.

Before this rule, copies could carry numbers of their own: the bestiary of Sokoku gave each NPC its weapon «with its
numbers» (the General's «Katana de general», 8 + dex, from the house Katana, 1 + dex). split_weapon_variants() makes
each of those its own template, a variant with exactly its numbers, so nothing is lost and the rule holds from then on.
It runs in migration 0042 and after the loaders (cargar_demo, cargar_sokoku). It takes the app registry, so the
migration can give it its historical models; nothing here imports the models.
"""
from django.apps import apps as global_apps
from django.db import transaction

APP = "CampaignManager"


def _models(apps):
    get = (apps or global_apps).get_model
    return (get(APP, "Item"), get(APP, "Weapon"), get(APP, "ItemEffect"), get(APP, "Attack"), get(APP, "Character"),
            get(APP, "Campaign"))


def attack_signature(attack):
    """Everything that makes an attack what it is, whatever its row."""
    return (attack.name, attack.extra, attack.range, attack.area, attack.cooldown, attack.stat_bonus or "",
            tuple(sorted((d.amount, d.sides, d.per_extra_level) for d in attack.dice.all())),
            tuple(sorted((d.type, d.amount) for d in attack.armor_damages.all())),
            tuple(sorted(attack.effects.values_list("pk", flat=True))))


def weapon_signature(weapon, ItemEffect):
    """A weapon's global numbers: to hit, attacks and traits (not its name, text, picture or upgrades)."""
    return ((weapon.to_hit or "").replace(" ", ""),
            tuple(sorted(attack_signature(a) for a in weapon.attacks.all())),
            tuple(sorted(ItemEffect.objects.filter(item_id=weapon.item_id).values_list("effect_id", "value"))))


def _clone_attack(attack, Attack):
    """A new row with the same attack: its numbers, dice, armor damage and effects."""
    new = Attack.objects.create(name=attack.name, extra=attack.extra, range=attack.range, area=attack.area,
                                cooldown=attack.cooldown, stat_bonus=attack.stat_bonus)
    new.dice.set(attack.dice.all())
    new.armor_damages.set(attack.armor_damages.all())
    new.effects.set(attack.effects.all())
    return new


def _carrier_campaigns(item, Character):
    return set(Character.objects.filter(inventory__item=item).values_list("campaigns", flat=True)) - {None}


def _carrier_name(item, Character):
    """Whose weapon it is, for a variant's name: the NPC template a copy was made from, or the character."""
    carrier = Character.objects.filter(inventory__item=item).select_related("template").order_by("pk").first()
    if carrier is None:
        return ""
    return carrier.template.name if carrier.template_id else carrier.name


@transaction.atomic
def split_weapon_variants(apps=None):
    """Make every weapon copy whose numbers differ from its template's a copy of a template of its own (a variant,
    `bespoke`, in its carriers' campaign if they are all in one), with exactly its numbers, and its damage per upgrade
    from the template it came from. Copies equal to their template share its attack rows. Variants already made
    (same name, same numbers) are reused, so running it again changes nothing. Returns how many copies changed
    template."""
    Item, Weapon, ItemEffect, Attack, Character, Campaign = _models(apps)
    signatures = {}

    def signature(weapon):
        if weapon.pk not in signatures:
            signatures[weapon.pk] = weapon_signature(weapon, ItemEffect)
        return signatures[weapon.pk]

    moved, freed = 0, set()
    copies = Weapon.objects.filter(item__template__isnull=False).select_related("item__template").order_by("pk")
    for copy in copies:
        base = Weapon.objects.filter(item_id=copy.item.template_id).first()
        if base is None:
            continue
        own = signature(copy)
        if own == signature(base):
            mine, theirs = set(copy.attacks.values_list("pk", flat=True)), list(base.attacks.all())
            if mine != {a.pk for a in theirs}:
                freed |= mine
                copy.attacks.set(theirs)
            if copy.damage_per_upgrade != base.damage_per_upgrade:
                copy.damage_per_upgrade = base.damage_per_upgrade
                copy.save(update_fields=["damage_per_upgrade"])
            continue
        name = copy.item.name
        candidates = (Weapon.objects.filter(item__template__isnull=True).exclude(pk=base.pk)
                      .filter(item__name__startswith=name).select_related("item"))
        variant = next((w for w in candidates if (w.item.name == name or w.item.name.startswith(name + " · "))
                        and signature(w) == own), None)
        if variant is None:
            carrier = _carrier_name(copy.item, Character)
            campaigns = _carrier_campaigns(copy.item, Character)
            item = Item.objects.create(
                name=(f"{name} · {carrier}" if name == base.item.name and carrier else name)[:100],
                description=copy.item.description, price=copy.item.price, consumable=copy.item.consumable,
                image=copy.item.image or copy.item.template.image, bespoke=True,
                campaign_id=next(iter(campaigns)) if len(campaigns) == 1 else None)
            # Its template's category (migration 0042's models have none yet).
            category = {"category": base.category} if hasattr(base, "category") else {}
            variant = Weapon.objects.create(item=item, to_hit=copy.to_hit, **category,
                                            damage_per_upgrade=base.damage_per_upgrade or copy.damage_per_upgrade)
            # Its own attack rows: one it shared with its old template is copied, so that changing one never
            # changes the other.
            theirs = set(base.attacks.values_list("pk", flat=True))
            rows = [_clone_attack(a, Attack) if a.pk in theirs else a for a in copy.attacks.all()]
            variant.attacks.set(rows)
            copy.attacks.set(rows)
            ItemEffect.objects.bulk_create(ItemEffect(item=item, effect_id=effect, value=value)
                                           for effect, value in ItemEffect.objects.filter(item_id=copy.item_id)
                                           .values_list("effect_id", "value"))
            signatures[variant.pk] = own
        else:
            mine = set(copy.attacks.values_list("pk", flat=True))
            if mine != set(variant.attacks.values_list("pk", flat=True)):
                freed |= mine
                copy.attacks.set(variant.attacks.all())
        Item.objects.filter(pk=copy.item_id).update(template=variant.item_id)
        copy.damage_per_upgrade = variant.damage_per_upgrade
        copy.save(update_fields=["damage_per_upgrade"])
        moved += 1
    # Attack rows only those copies had, now the same as their template's, go.
    Attack.objects.filter(pk__in=freed, weapon__isnull=True, spell__isnull=True).delete()
    return moved


@transaction.atomic
def set_damage_steps(apps=None, step_for=None):
    """Every weapon template's damage per upgrade from the table (rules.damage_step_for), where it has none yet; its
    copies take it."""
    from . import rules
    step_for = step_for or rules.damage_step_for
    Item, Weapon, *_ = _models(apps)
    for weapon in Weapon.objects.filter(item__template__isnull=True, damage_per_upgrade=0).select_related("item"):
        step = step_for(weapon.item.name)
        if step:
            weapon.damage_per_upgrade = step
            weapon.save(update_fields=["damage_per_upgrade"])
    for weapon in Weapon.objects.filter(item__template__isnull=False).select_related("item"):
        step = Weapon.objects.filter(item_id=weapon.item.template_id).values_list("damage_per_upgrade", flat=True).first()
        if step is not None and step != weapon.damage_per_upgrade:
            weapon.damage_per_upgrade = step
            weapon.save(update_fields=["damage_per_upgrade"])


@transaction.atomic
def give_bespoke_pieces_their_campaign(apps=None):
    """A master's own piece (`bespoke`) made before pieces had a campaign: it belongs to the campaign of those who carry
    it (itself or a copy), when they are all in one (game rule 27)."""
    Item, Weapon, ItemEffect, Attack, Character, Campaign = _models(apps)
    for item in Item.objects.filter(template__isnull=True, bespoke=True, campaign__isnull=True):
        carried = Character.objects.filter(inventory__item__in=Item.objects.filter(template=item)) | \
            Character.objects.filter(inventory__item=item)
        campaigns = set(carried.values_list("campaigns", flat=True)) - {None}
        if len(campaigns) == 1:
            item.campaign_id = campaigns.pop()
            item.save(update_fields=["campaign"])


MELEE_REACH = 4  # metres: the kusarikama's chain is still melee


def is_ranged(weapon):
    """Only attacks from afar: a to hit with a multiplier («-2 + dex x2», game rule 14), or attacks that all reach past
    melee (more than 4 m, or no set range: bombs, darts)."""
    from .rules import TO_HIT_MULTIPLIER
    if TO_HIT_MULTIPLIER.search(weapon.to_hit or ""):
        return True
    ranges = [a.range for a in weapon.attacks.all() if a.range != 0]  # 0: the wielder itself
    return bool(ranges) and all(r is None or r > MELEE_REACH for r in ranges)


def guess_category(weapon):
    """The category of a weapon that has none (rules.WEAPON_CATEGORY_BY_NAME): ranged if it only attacks from afar
    (a «Lanza arcana» is a spell, not a spear), else by its name, else by its damage step, else medium."""
    from . import rules
    if is_ranged(weapon):
        return "distancia"
    return (rules.weapon_category_for(weapon.item.name) or rules.CATEGORY_BY_STEP.get(weapon.damage_per_upgrade)
            or "media")


@transaction.atomic
def set_weapon_categories(apps=None):
    """Every weapon template without a category gets one (guess_category); copies take their template's. Returns how
    many templates got one."""
    Item, Weapon, *_ = _models(apps)
    given = 0
    for weapon in Weapon.objects.filter(item__template__isnull=True, category="").select_related("item"):
        weapon.category = guess_category(weapon)
        weapon.save(update_fields=["category"])
        given += 1
    for weapon in Weapon.objects.filter(item__template__isnull=False).select_related("item"):
        category = Weapon.objects.filter(item_id=weapon.item.template_id).values_list("category", flat=True).first()
        if category is not None and category != weapon.category:
            weapon.category = category
            weapon.save(update_fields=["category"])
    return given


def normalize_weapons(apps=None):
    """All of it, in order: the damage per upgrade from the table, the variants, the masters' pieces' campaign and the
    weapons' categories."""
    set_damage_steps(apps)
    moved = split_weapon_variants(apps)
    give_bespoke_pieces_their_campaign(apps)
    set_weapon_categories(apps)
    return moved
