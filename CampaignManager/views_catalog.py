"""Catálogo: what there is in the game, for everyone in the campaign to look up. Weapons, armor, items and spells,
each with its picture (the catalog's icons, catalog_images.py) and its numbers, and a glossary of the weapon traits
and the states that cards and sheets name.

Who sees what. The general catalog, everyone. A piece a master made for one character (`bespoke`): players see it
when the party carries it (they can open the party's sheets anyway). The campaign's masters see what the players see
and, with «Piezas de los PNJ» (`pnj=1`), also the pieces of the campaign's NPCs, marked «Solo máster». NPCs' own pieces
never reach players: they would give an NPC away. A hidden piece (`Item.hidden`, game rule 28: the unique weapons start
so) is only the masters', marked «Oculta», until one of them publishes it. Spells are all there; the classes to filter
them by are the campaign's (no Aegis-only class in the SRD).

Weapons go in four groups by their category (ranged, light, medium, heavy: `Weapon.category`) and items in two
(consumables and permanent ones); a chip shows one group alone (`cat`).

A spell's card unfolds with its text loaded on demand (`catalog_spell`): the 348 spells with their texts would make a
heavy page. Without JavaScript, the card leads to the spell's page in «Reglas».
"""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, prefetch_related_objects
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import Truncator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop, ngettext
from django.views.generic import TemplateView

from . import bespoke
from .ajax import is_ajax
from .catalog_images import name_key
from .forms import ArmorPieceForm, AttackFormSet, PieceForm, SpellPieceForm, TraitFormSet, WeaponPieceForm
from .models import (
    Armor, ArmorType, Attack, Character, CharacterClass, Effect, Inventory, Item, ItemEffect, Spell, Weapon, parse_to_hit,
)
from .permissions import (
    CampaignMemberMixin, campaign_member, can_change_piece, item_carriers, item_in_use_elsewhere, master_only,
    shown_pieces, spell_in_use_elsewhere,
)
from .views_turns import effect_kind

NEW_LABEL = {"armas": gettext_noop("Nueva arma"), "armaduras": gettext_noop("Nueva armadura"),
             "objetos": gettext_noop("Nuevo objeto"), "conjuros": gettext_noop("Nuevo conjuro")}
TABS = [("armas", gettext_noop("Armas")), ("armaduras", gettext_noop("Armaduras")), ("objetos", gettext_noop("Objetos")),
        ("conjuros", gettext_noop("Conjuros")), ("rasgos", gettext_noop("Rasgos y estados"))]
STATS = {"str": gettext_noop("Fuerza"), "dex": gettext_noop("Destreza")}
SPELL_LEVELS = list(range(10))
# The groups of the weapons (by Weapon.category) and of the items, in their order; «Sin categoría» last, if any.
GROUPS = {
    "armas": [("distancia", gettext_noop("A distancia")), ("ligera", gettext_noop("Ligeras")),
              ("media", gettext_noop("Medias")), ("pesada", gettext_noop("Pesadas"))],
    "objetos": [("consumibles", gettext_noop("Consumibles")), ("permanentes", gettext_noop("Permanentes"))],
}
ALL_OF_GROUP = {"armas": gettext_noop("Todas"), "objetos": gettext_noop("Todos")}
NO_GROUP = gettext_noop("Sin categoría")


def _carried(characters):
    """The item templates these characters carry, themselves or as copies: {template id: [names]}."""
    carriers = {}
    rows = Inventory.objects.filter(character__in=characters).select_related("character", "item").order_by("character__name")
    for row in rows:
        names = carriers.setdefault(row.item.template_id or row.item_id, [])
        if row.character.name not in names:
            names.append(row.character.name)
    return carriers


def _kind(item):
    if getattr(item, "weapon", None) is not None:
        return "armas"
    return "armaduras" if getattr(item, "armor", None) is not None else "objetos"


def _group(item, kind):
    """The group of its part of the catalog: a weapon's category; consumable or permanent for an item."""
    if kind == "armas":
        return item.weapon.category or ""
    if kind == "objetos":
        return "consumibles" if item.consumable else "permanentes"
    return ""


def to_hit_text(formula):
    """«1 + dex» → «1 + Destreza»; «-3 + dex x2» → «-3 + 2 × Destreza» (game rule 14)."""
    try:
        integer, stat, multiplier = parse_to_hit(formula)
    except ValueError:
        return formula
    ability = _(STATS.get(stat, stat))
    part = f"{multiplier} × {ability}" if multiplier != 1 else ability
    return f"{integer} + {part}" if integer else part


def damage_text(attack):
    """An attack's damage without a character: its dice added up by sides, `extra` and the ability whose modifier it
    adds («2d8 + 7», «2d6 + 5 + mod. de Fuerza»), and the dice it adds per extra level («1d6»)."""
    dice, scaling = {}, []
    for roll in attack.dice.all():
        if roll.per_extra_level:
            scaling.append(f"{roll.amount}d{roll.sides}")
        else:
            dice[roll.sides] = dice.get(roll.sides, 0) + roll.amount
    text = " + ".join(f"{amount}d{sides}" for sides, amount in sorted(dice.items(), reverse=True))
    if attack.extra:
        text = f"{text} {'+' if attack.extra > 0 else '-'} {abs(attack.extra)}" if text else str(attack.extra)
    if attack.stat_bonus:
        bonus = _("mod. de %(ability)s") % {"ability": _(STATS.get(attack.stat_bonus, attack.stat_bonus))}
        text = f"{text} + {bonus}" if text else bonus
    return text or "0", " + ".join(scaling)


def attack_rows(attacks, prefix=""):
    """The attacks of a weapon or a spell, for a card: name (without the weapon's own name in front), damage, the
    dice per extra level, range, area and cooldown, and the armor damage."""
    rows = []
    for attack in attacks:
        name = attack.name[len(prefix) + 3:] if prefix and attack.name.startswith(prefix + " · ") else attack.name
        meta = [_("alcance sin definir") if attack.range is None else _("alcance %(n)s m") % {"n": attack.range}]
        if attack.area:
            meta.append(_("área %(n)s m") % {"n": attack.area})
        if attack.cooldown:
            meta.append(_("enfriamiento %(n)s rondas") % {"n": attack.cooldown})
        damage, scaling = damage_text(attack)
        rows.append({"name": name, "damage": damage, "scaling": scaling, "meta": " · ".join(meta),
                     "armor": [str(d) for d in attack.armor_damages.all()]})
    return rows


def _traits(item):
    """Its traits (ItemEffect, with their value) and, for armor, its type's."""
    traits = [{"label": row.effect.name + (f" {row.value}" if row.value is not None else ""), "name": row.effect.name,
               "description": row.effect.description} for row in item.itemeffect_set.all()]
    armor = getattr(item, "armor", None)
    if armor is not None:
        traits += [{"label": e.name, "name": e.name, "description": e.description} for e in armor.armor_type.effects.all()]
    return traits


def _marks(item, party_carriers, is_master):
    """The pills by a piece's name: hidden from the players (game rule 28: only masters get it), one of this campaign
    (game rule 27), a master's own piece, and whether the players see it."""
    own = [{"label": gettext_noop("Oculta"), "cls": "p-morado"}] if item.hidden else []
    own += [{"label": gettext_noop("De la campaña"), "cls": "p-acento"}] if item.campaign_id else []
    if not item.bespoke:
        return own
    if item.pk in party_carriers:
        return own + [{"label": gettext_noop("Del grupo"), "cls": "p-verde"}]
    return own + [{"label": gettext_noop("Pieza propia"), "cls": ""}] + (
        [{"label": gettext_noop("Solo máster"), "cls": "p-morado"}] if is_master else [])


def item_card(item, party_carriers, is_master):
    kind = _kind(item)
    card = {"id": f"objeto-{item.pk}", "name": item.name, "image": item.image, "search": name_key(item.name),
            "marks": _marks(item, party_carriers, is_master), "traits": _traits(item), "description": item.description,
            "carriers": party_carriers.get(item.pk, []), "facts": [], "attacks": [], "group": _group(item, kind)}
    if item.price is not None:
        card["facts"].append((_("Precio"), item.price))
    if kind == "armas":
        weapon = item.weapon
        attacks = list(weapon.attacks.all())
        card["attacks"] = attack_rows(attacks, prefix=item.name)
        card["line"] = (_("Golpe %(formula)s") % {"formula": to_hit_text(weapon.to_hit)}
                        + " · " + ngettext("%(n)s ataque", "%(n)s ataques", len(attacks)) % {"n": len(attacks)})
        card["facts"].insert(0, (_("Golpe"), to_hit_text(weapon.to_hit)))
        if weapon.category:
            card["facts"].insert(0, (_("Categoría"), _(weapon.get_category_display())))
        card["facts"].append((_("Daño por mejora"), f"+{weapon.damage_per_upgrade}" if weapon.damage_per_upgrade else "—"))
    elif kind == "armaduras":
        armor = item.armor
        ap, magic = armor.ap + armor.armor_type.ap, armor.magic_ap + armor.armor_type.magic_ap
        card["line"] = f"{armor.armor_type.type} · AP {ap} · " + _("AP mágico %(n)s") % {"n": magic}
        card["facts"] += [(_("Tipo"), armor.armor_type.type), ("AP", ap), (_("AP mágico"), magic)]
    else:
        card["line"] = Truncator(item.description).chars(110)
        if item.consumable:
            card["marks"] = [{"label": gettext_noop("Consumible"), "cls": "p-ambar"}] + card["marks"]
    card["trait_rows"] = card["traits"]
    return card


def spell_level_label(level):
    return _("Truco") if level == 0 else _("Nivel %(n)s") % {"n": level}


def spell_range_text(spell):
    """As the sheet says it: 0 is the caster or touch; none, a range that is not a distance."""
    if spell.range is None:
        return _("Especial")
    return _("Personal o toque") if spell.range == 0 else f"{spell.range} m"


def spell_card(spell, campaign):
    first = next(iter(spell.attacks.all()), None)
    line = " · ".join([spell_level_label(spell.level), Truncator(spell.casting_time).chars(40), spell_range_text(spell)])
    return {"id": f"conjuro-{spell.pk}", "name": spell.name, "image": spell.image, "search": name_key(spell.name),
            "line": line, "badge": damage_text(first)[0] if first is not None else "",
            "body_url": reverse("catalog_spell", args=[campaign.pk, spell.pk]),
            "fallback_url": reverse("spell_detail", args=[spell.pk])}


def campaign_classes(campaign, party):
    """The classes whose spells can be filtered: those with spells, of the general catalog or of a character of the
    party (as the reader sees it), and Aegis-only ones only in Aegis campaigns."""
    party_classes = party.values_list("char_class_id", flat=True)
    classes = CharacterClass.objects.filter(spells__isnull=False).filter(Q(bespoke=False) | Q(pk__in=party_classes))
    if not campaign.is_aegis:
        classes = classes.filter(aegis_only=False)
    return classes.distinct().order_by("name")


def spell_body_card(spell, campaign, party):
    """Everything a spell's card unfolds: its text, its numbers, who casts it and who of the party knows it (the party
    as the reader sees it: no hidden character for a player)."""
    classes = {c.pk for c in campaign_classes(campaign, party)}
    knowers = list(party.filter(spells=spell).order_by("name").values_list("name", flat=True))
    card = {"description": spell.description, "attacks": attack_rows(spell.attacks.all()), "facts": [
        (_("Nivel"), spell_level_label(spell.level)), (_("Tiempo de lanzamiento"), spell.casting_time),
        (_("Alcance"), spell_range_text(spell)), (_("Duración"), spell.duration),
        (_("Componentes"), ", ".join(c.type for c in spell.components.all()) or "—"),
    ]}
    effects = [e.name for e in spell.effects.all()]
    if effects:
        card["facts"].append((_("Efectos"), ", ".join(effects)))
    casters = [c.name for c in spell.characterclass_set.all() if c.pk in classes]
    if casters:
        card["facts"].append((_("Clases"), ", ".join(casters)))
    card["links_label"], card["links"] = _("Lo conocen en el grupo"), knowers
    return card


def _manage_links(campaign, piece, what):
    """«Editar» and «Borrar» for a master, if the piece is theirs to change (game rule 27), and for an item «Publicar» or
    «Ocultar» (game rule 28): None otherwise."""
    if piece.campaign_id not in (None, campaign.pk):
        return None
    links = {"edit": reverse(f"catalog_{what}_edit", args=[campaign.pk, piece.pk]),
             "delete": reverse(f"catalog_{what}_delete", args=[campaign.pk, piece.pk])}
    if what == "pieza":
        links.update(visibility=reverse("catalog_pieza_visibility", args=[campaign.pk, piece.pk]), hidden=piece.hidden)
    return links


def _group_chips(kind, items, current):
    """The chips of a part's groups, with how many pieces each has: «Todas» and then each group that has any."""
    counts = {}
    for item in items:
        key = _group(item, kind)
        counts[key] = counts.get(key, 0) + 1
    chips = [{"key": "", "label": ALL_OF_GROUP[kind], "count": len(items), "current": not current}]
    chips += [{"key": key, "label": label, "count": counts[key], "current": key == current}
              for key, label in GROUPS[kind] if counts.get(key)]
    return chips


def _grouped(kind, cards):
    """The cards in their groups, in order, each with its heading; a part without groups, in one (the traits' with its
    heading, the spells' without)."""
    if kind not in GROUPS:
        label = gettext_noop("Rasgos de armas y armaduras") if kind == "rasgos" else ""
        return [{"key": "", "label": label, "cards": cards}] if cards else []
    groups = [{"key": key, "label": label, "cards": [c for c in cards if c["group"] == key]}
              for key, label in GROUPS[kind] + [("", NO_GROUP)]]
    return [g for g in groups if g["cards"]]


def catalog_context(request, campaign, is_master):
    kind = request.GET.get("tipo", "")
    kind = kind if kind in dict(TABS) else "armas"
    q = request.GET.get("q", "").strip()[:80]
    level = request.GET.get("nivel", "")
    level = level if level.isdigit() and int(level) in SPELL_LEVELS else ""
    spell_class = request.GET.get("clase", "")
    group = request.GET.get("cat", "")
    group = group if group in dict(GROUPS.get(kind, [])) else ""
    with_npcs = is_master and request.GET.get("pnj") == "1"

    # What the reader may see: the general catalog and the pieces carried in the campaign (see the module's text).
    party = campaign.party_for(request.user)
    party_carriers = _carried(party)
    shown = Q(bespoke=False) | Q(pk__in=list(party_carriers))
    if with_npcs:
        shown |= Q(pk__in=list(_carried(Character.objects.filter(campaigns=campaign, is_npc=True))))
    # The general catalog and this campaign's own pieces; another campaign's never (game rule 27). The hidden ones only
    # for its masters (game rule 28).
    items = list(Item.objects.filter(template__isnull=True).for_campaign(campaign).filter(shown)
                 .filter(shown_pieces(request.user, campaign))
                 .select_related("weapon", "armor__armor_type").order_by("name"))
    by_kind = {"armas": [], "armaduras": [], "objetos": []}
    for item in items:
        by_kind[_kind(item)].append(item)
    traits = list(Effect.objects.filter(Q(itemeffect__item__in=items) | Q(armortype__isnull=False)).distinct().order_by("name"))
    states = list(Effect.objects.conditions())
    counts = {"armas": len(by_kind["armas"]), "armaduras": len(by_kind["armaduras"]), "objetos": len(by_kind["objetos"]),
              "conjuros": Spell.objects.for_campaign(campaign).count(), "rasgos": len(traits) + len(states)}

    # What every link of the section keeps: the search and, for a master, the NPCs' pieces.
    keep = urlencode([(k, v) for k, v in (("q", q), ("pnj", "1" if with_npcs else "")) if v])
    context = {"campaign": campaign, "is_master": is_master, "kind": kind, "q": q, "level": level, "group": group,
               "spell_class": spell_class, "levels": SPELL_LEVELS, "states": [], "with_npcs": with_npcs, "keep": keep,
               "npc_toggle": urlencode([(k, v) for k, v in (("tipo", kind), ("cat", group), ("q", q),
                                                            ("pnj", "" if with_npcs else "1")) if v]),
               "tabs": [{"key": key, "label": label, "count": counts[key], "current": key == kind} for key, label in TABS]}
    if kind in by_kind:
        chosen = by_kind[kind]
        if kind in GROUPS:
            context["group_chips"] = _group_chips(kind, chosen, group)
            chosen = [item for item in chosen if not group or _group(item, kind) == group]
        prefetch_related_objects(chosen, "itemeffect_set__effect", "armor__armor_type__effects",
                                 "weapon__attacks__dice", "weapon__attacks__armor_damages")
        cards = [item_card(item, party_carriers, is_master) for item in chosen]
        if is_master:
            for card, item in zip(cards, chosen):
                card["manage"] = _manage_links(campaign, item, "pieza")
    elif kind == "conjuros":
        classes = list(campaign_classes(campaign, party))
        spells = Spell.objects.for_campaign(campaign).prefetch_related("attacks__dice").order_by("level", "name")
        if level:
            spells = spells.filter(level=int(level))
        if spell_class.isdigit() and any(str(c.pk) == spell_class for c in classes):
            spells = spells.filter(characterclass__pk=int(spell_class))
        else:
            spell_class = ""
        context.update(spell_classes=classes, spell_class=spell_class)
        cards = [spell_card(spell, campaign) for spell in spells]
        if is_master:
            for card, spell in zip(cards, spells):
                card["manage"] = _manage_links(campaign, spell, "conjuro")
    else:
        # The glossary: the traits of the pieces the reader sees, with those pieces; and the states.
        with_trait = {}
        for row in ItemEffect.objects.filter(item__in=items).select_related("item").order_by("item__name"):
            with_trait.setdefault(row.effect_id, []).append(row.item.name + (f" {row.value}" if row.value is not None else ""))
        cards = [{"id": f"rasgo-{e.pk}", "name": e.name, "search": name_key(e.name), "line": Truncator(e.description).chars(110),
                  "description": e.description, "links_label": _("Lo tienen"), "links": with_trait.get(e.pk, []),
                  "facts": [(_("Duración"), e.duration)] if e.duration else []} for e in traits]
        context["states"] = [{"id": f"estado-{e.pk}", "name": e.name, "search": name_key(e.name), "tone": effect_kind(e.name),
                              "line": Truncator(e.description).chars(110), "description": e.description,
                              "facts": [(_("Duración"), e.duration)] if e.duration else []} for e in states]
    if q:  # without JavaScript; with it, the page filters as you type (every word, as here)
        words = name_key(q).split()
        cards = [c for c in cards if all(word in c["search"] for word in words)]
        context["states"] = [c for c in context["states"] if all(word in c["search"] for word in words)]
    context["cards"] = cards
    context["groups"] = _grouped(kind, cards)
    context["shown"] = len(cards) + len(context["states"])
    # Masters make new pieces of the part they are looking at, of the group they are looking at; they belong to this
    # campaign (game rule 27).
    if is_master and kind in NEW_LABEL:
        context["new_url"], context["new_label"] = reverse("catalog_new", args=[campaign.pk, kind]), NEW_LABEL[kind]
        if group:
            context["new_url"] += "?" + urlencode({"cat": group})
    return context


class CatalogView(CampaignMemberMixin, TemplateView):
    template_name = "catalog.html"

    def get(self, request, *args, **kwargs):
        if is_ajax(request):
            html = render_to_string("partials/catalog_section.html",
                                    catalog_context(request, self.campaign, self.is_master), request=request)
            return JsonResponse({"html": html, "target": "#catalogo"})
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(catalog_context(self.request, self.campaign, self.is_master))
        return context


@campaign_member
def catalog_spell(request, campaign, pk):
    """What a spell's card unfolds, loaded when it is opened. Without JavaScript, its page in «Reglas»."""
    spell = get_object_or_404(Spell.objects.for_campaign(campaign).prefetch_related(
        "components", "effects", "characterclass_set", "attacks__dice", "attacks__armor_damages"), pk=pk)
    if not is_ajax(request):
        return redirect("spell_detail", pk=spell.pk)
    card = spell_body_card(spell, campaign, campaign.party_for(request.user))
    if request.is_master:
        card["manage"] = _manage_links(campaign, spell, "conjuro")
    html = render_to_string("partials/catalog_body.html", {"c": card, "is_master": request.is_master}, request=request)
    return JsonResponse({"html": html})


# ---------------------------------------------------------------------------
# The master's catalog (game rule 27): new pieces, changes and deletions. A piece made here is this campaign's; the
# general catalog's pieces are every campaign's, so any master changes them, and a change to a weapon or armor
# template reaches every copy (game rule 26, Item.sync_copies).
# ---------------------------------------------------------------------------

PIECE_KINDS = ("armas", "armaduras", "objetos")
KIND_NAME = {"armas": gettext_noop("arma"), "armaduras": gettext_noop("armadura"), "objetos": gettext_noop("objeto"),
             "conjuros": gettext_noop("conjuro")}


def _catalog_url(campaign, kind, anchor="", group=""):
    return (reverse("catalog", args=[campaign.pk]) + f"?tipo={kind}" + (f"&cat={group}" if group else "")
            + (f"#cat-{anchor}" if anchor else ""))


def _own_piece(request, campaign, pk):
    """An item template the master may change from this campaign (else 404 or 403)."""
    master_only(request)
    piece = get_object_or_404(Item.objects.filter(template__isnull=True).for_campaign(campaign)
                              .select_related("weapon", "armor__armor_type"), pk=pk)
    if not can_change_piece(request.user, campaign, piece):
        raise PermissionDenied("Esa pieza es de otra campaña.")
    return piece


def _own_spell(request, campaign, pk):
    master_only(request)
    spell = get_object_or_404(Spell.objects.for_campaign(campaign), pk=pk)
    if not can_change_piece(request.user, campaign, spell):
        raise PermissionDenied("Ese conjuro es de otra campaña.")
    return spell


def _attack_initial(attacks, spell=False):
    """The attacks as the formset shows them, each with the row it changes."""
    rows = []
    for attack in attacks:
        dice = list(attack.dice.all())
        damages = list(attack.armor_damages.all())
        rows.append({
            "attack": attack.pk, "name": attack.name, "extra": attack.extra, "stat_bonus": attack.stat_bonus or "",
            "range": attack.range, "area": attack.area, "cooldown": attack.cooldown,
            "dice": " + ".join(f"{d.amount}d{d.sides}" for d in dice if not d.per_extra_level),
            "scaling": " + ".join(f"{d.amount}d{d.sides}" for d in dice if d.per_extra_level) if spell else "",
            "pierce": sum(d.amount for d in damages if d.type == "penetrating") or None,
            "shred": sum(d.amount for d in damages if d.type == "shredding") or None,
        })
    return rows


def _save_attacks(formset, current, shared_elsewhere):
    """The attacks the formset leaves: each one written changes its row in place (copies share it), or makes a new row
    if it is new or another piece also uses that row. Returns (kept, dropped)."""
    by_pk = {attack.pk: attack for attack in current}
    kept = []
    for form in formset.forms:
        data = form.attack_data() if form.cleaned_data else None
        if data is None:
            continue
        attack = by_pk.get(data["pk"])
        if attack is not None and shared_elsewhere(attack):
            attack = None  # changing it would change another piece: this one gets its own
        kept.append(bespoke.save_attack(data, attack))
    return kept, [a for a in current if a not in kept]


def _drop_unused(attacks):
    """Attack rows nothing uses any more."""
    Attack.objects.filter(pk__in=[a.pk for a in attacks], weapon__isnull=True, spell__isnull=True).delete()


def _save_traits(item, formset):
    values = {}
    for form in formset.forms:
        data = form.cleaned_data or {}
        if data.get("effect") and not data.get("DELETE"):
            values[data["effect"].pk] = data.get("value")
    ItemEffect.objects.filter(item=item).delete()
    ItemEffect.objects.bulk_create(ItemEffect(item=item, effect_id=effect, value=value) for effect, value in values.items())


@campaign_member
def catalog_piece(request, campaign, pk=None, kind=None):
    """A weapon, armor or item of the catalog, new (of this campaign) or changed. A weapon: its to hit, the damage
    each upgrade adds, its attacks and its traits; an armor: its type, its AP and its traits. Changing a template
    changes every copy, whoever carries it (game rule 26)."""
    piece = _own_piece(request, campaign, pk) if pk else None
    if piece is None:
        master_only(request)
        if kind not in PIECE_KINDS:
            raise Http404("No es una parte del catálogo.")
    else:
        kind = _kind(piece)
    data = (request.POST,) if request.method == "POST" else ()
    weapon, armor = (getattr(piece, "weapon", None), getattr(piece, "armor", None)) if piece else (None, None)
    # What its copies follow, as it is before the change (validating the form already writes on `piece`).
    before = piece.snapshot() if piece else None
    form = PieceForm(*data, instance=piece or Item())
    forms_ = [form]
    weapon_form = armor_form = attacks = traits = None
    group = request.GET.get("cat", "")  # a new piece of the group the master was looking at
    if piece is None and kind == "objetos" and group == "consumibles":
        form.initial["consumable"] = True
    if kind == "armas":
        category = weapon.category if weapon else (group if group in dict(GROUPS["armas"]) else Weapon.Category.MEDIUM)
        weapon_form = WeaponPieceForm(*data, initial={"to_hit": weapon.to_hit if weapon else "str", "category": category,
                                                      "damage_per_upgrade": weapon.damage_per_upgrade if weapon else 2})
        attacks = AttackFormSet(*data, prefix="ataques", initial=_attack_initial(weapon.attacks.all()) if weapon else [])
        forms_ += [weapon_form, attacks]
    if kind == "armaduras":
        armor_form = ArmorPieceForm(*data, initial={
            "armor_type": armor.armor_type.type if armor else bespoke.ARMOR_TYPE_NAMES[0],
            "ap": armor.ap + armor.armor_type.ap if armor else 0,
            "magic_ap": armor.magic_ap + armor.armor_type.magic_ap if armor else 0})
        forms_.append(armor_form)
    if kind in ("armas", "armaduras"):
        traits = TraitFormSet(*data, prefix="rasgos", initial=[
            {"effect": row.effect_id, "value": row.value} for row in piece.itemeffect_set.all()] if piece else [])
        forms_.append(traits)
    if request.method == "POST" and all(f.is_valid() for f in forms_):
        with transaction.atomic():
            item = form.save(commit=False)
            if piece is None:
                item.campaign = campaign  # made in this campaign: it is its own (game rule 27)
            item.save()
            dropped = []
            if weapon_form is not None:
                weapon = weapon or Weapon(item=item)
                weapon.to_hit = weapon_form.cleaned_data["to_hit"]
                weapon.category = weapon_form.cleaned_data["category"]
                weapon.damage_per_upgrade = weapon_form.cleaned_data["damage_per_upgrade"]
                weapon.save()
                current = list(weapon.attacks.all())
                kept, dropped = _save_attacks(attacks, current, lambda a: (
                    a.weapon_set.exclude(item=item).exclude(item__template=item).exists() or a.spell_set.exists()))
                weapon.attacks.set(kept)
            if armor_form is not None:
                cleaned = armor_form.cleaned_data
                armor_type, _created = ArmorType.objects.get_or_create(type=cleaned["armor_type"],
                                                                      defaults={"ap": 0, "magic_ap": 0})
                armor = armor or Armor(item=item)
                armor.armor_type = armor_type
                armor.ap, armor.magic_ap = cleaned["ap"] - armor_type.ap, cleaned["magic_ap"] - armor_type.magic_ap
                armor.save()
            if traits is not None:
                _save_traits(item, traits)
            item = Item.objects.select_related("weapon", "armor").get(pk=item.pk)
            copies = item.sync_copies(before) if before is not None else 0
            _drop_unused(dropped)
        msg = f"«{item.name}» guardado." if piece else f"«{item.name}» añadido al catálogo de la campaña."
        if copies:
            msg += " Su copia también cambia." if copies == 1 else f" Sus {copies} copias también cambian."
        messages.success(request, msg)
        return redirect(_catalog_url(campaign, kind, f"objeto-{item.pk}", _group(item, kind)))
    return render(request, "catalog_piece.html", {
        "campaign": campaign, "is_master": True, "piece": piece, "kind": kind, "kind_name": KIND_NAME[kind],
        "form": form, "weapon_form": weapon_form, "armor_form": armor_form, "attacks": attacks, "traits": traits,
        "copies": piece.copies.count() if piece else 0,
        "back": _catalog_url(campaign, kind, f"objeto-{piece.pk}" if piece else ""),
    })


@campaign_member
def catalog_piece_visibility(request, campaign, pk):
    """«Publicar» (the players see it from now on) or «Ocultar» (only the masters, again) a piece of the catalog
    (game rule 28). Only by POST, from the piece's card."""
    piece = _own_piece(request, campaign, pk)
    kind = _kind(piece)
    back = _catalog_url(campaign, kind, f"objeto-{piece.pk}", _group(piece, kind))
    if request.method != "POST":
        return redirect(back)
    hidden = request.POST.get("oculta") == "1"
    if hidden != piece.hidden:
        piece.hidden = hidden
        piece.save(update_fields=["hidden"])
    messages.success(request, f"«{piece.name}» oculta: solo la veis los másteres." if hidden
                     else f"«{piece.name}» publicada: los jugadores ya la ven en el catálogo.")
    return redirect(back)


@campaign_member
def catalog_spell_piece(request, campaign, pk=None):
    """A spell of the catalog, new (of this campaign) or changed: its numbers, components, classes and attacks."""
    spell = _own_spell(request, campaign, pk) if pk else None
    master_only(request)
    data = (request.POST,) if request.method == "POST" else ()
    form = SpellPieceForm(*data, instance=spell or Spell(), campaign=campaign)
    attacks = AttackFormSet(*data, prefix="ataques",
                            initial=_attack_initial(spell.attacks.all(), spell=True) if spell else [])
    if request.method == "POST" and form.is_valid() and attacks.is_valid():
        with transaction.atomic():
            new = form.save(commit=False)
            if spell is None:
                new.campaign = campaign
            new.save()
            form.save_m2m()
            new.characterclass_set.set(form.cleaned_data["classes"])
            current = list(new.attacks.all())
            kept, dropped = _save_attacks(attacks, current, lambda a: (
                a.weapon_set.exists() or a.spell_set.exclude(pk=new.pk).exists()))
            new.attacks.set(kept)
            _drop_unused(dropped)
        messages.success(request, f"«{new.name}» guardado." if spell else f"«{new.name}» añadido al catálogo de la campaña.")
        return redirect(_catalog_url(campaign, "conjuros", f"conjuro-{new.pk}"))
    return render(request, "catalog_piece.html", {
        "campaign": campaign, "is_master": True, "piece": spell, "kind": "conjuros", "kind_name": KIND_NAME["conjuros"],
        "form": form, "attacks": attacks, "spell": True,
        "back": _catalog_url(campaign, "conjuros", f"conjuro-{spell.pk}" if spell else ""),
    })


def confirm_delete(request, campaign, *, title, going, blockers, back, button, kept=""):
    """The page that says what a deletion takes with it, or why it cannot be done, before doing it."""
    return render(request, "confirm_delete.html", {
        "campaign": campaign, "is_master": True, "title": title, "going": going, "blockers": blockers, "back": back,
        "button": button, "kept": kept})


@transaction.atomic
def delete_piece(item):
    """An item template goes with its copies, out of every inventory; and so do the attacks only it used."""
    weapon = getattr(item, "weapon", None)
    attacks = list(weapon.attacks.all()) if weapon is not None else []
    Item.objects.filter(template=item).delete()
    item.delete()
    _drop_unused(attacks)


@campaign_member
def catalog_piece_delete(request, campaign, pk):
    """Deleting a weapon, armor or item: it goes with its copies from every inventory. Not while someone carries it
    in a campaign the master does not direct (game rule 27)."""
    piece = _own_piece(request, campaign, pk)
    kind = _kind(piece)
    blockers = list(item_in_use_elsewhere(request.user, piece))
    if request.method == "POST" and not blockers:
        name = piece.name
        delete_piece(piece)
        messages.success(request, f"«{name}» borrado del catálogo.")
        return redirect(_catalog_url(campaign, kind))
    carriers = [c.name for c in item_carriers(piece).order_by("name")]
    going = [_("La pieza «%(name)s» del catálogo") % {"name": piece.name}]
    if carriers:
        going.append(_("Sale del inventario de: %(names)s") % {"names": ", ".join(carriers)})
    return confirm_delete(request, campaign, title=_("¿Borrar «%(name)s»?") % {"name": piece.name}, going=going,
                          blockers=blockers, back=_catalog_url(campaign, kind, f"objeto-{piece.pk}"),
                          button=_("Borrar la pieza"))


@campaign_member
def catalog_spell_delete(request, campaign, pk):
    """Deleting a spell: whoever knows it forgets it and the classes stop casting it. Not while someone knows it in a
    campaign the master does not direct (game rule 27)."""
    spell = _own_spell(request, campaign, pk)
    blockers = list(spell_in_use_elsewhere(request.user, spell))
    if request.method == "POST" and not blockers:
        name = spell.name
        attacks = list(spell.attacks.all())
        spell.delete()
        _drop_unused(attacks)
        messages.success(request, f"«{name}» borrado del catálogo.")
        return redirect(_catalog_url(campaign, "conjuros"))
    knowers = list(Character.objects.filter(spells=spell).order_by("name").values_list("name", flat=True))
    classes = list(spell.characterclass_set.order_by("name").values_list("name", flat=True))
    going = [_("El conjuro «%(name)s» del catálogo") % {"name": spell.name}]
    if knowers:
        going.append(_("Lo olvidan: %(names)s") % {"names": ", ".join(knowers)})
    if classes:
        going.append(_("Sale de la lista de: %(names)s") % {"names": ", ".join(classes)})
    return confirm_delete(request, campaign, title=_("¿Borrar «%(name)s»?") % {"name": spell.name}, going=going,
                          blockers=blockers, back=_catalog_url(campaign, "conjuros", f"conjuro-{spell.pk}"),
                          button=_("Borrar el conjuro"))


def catalog_new(request, campaign_id, kind):
    """«Nueva arma», «Nueva armadura», «Nuevo objeto» or «Nuevo conjuro», by the part of the catalog."""
    if kind == "conjuros":
        return catalog_spell_piece(request, campaign_id)
    return catalog_piece(request, campaign_id, kind=kind)
