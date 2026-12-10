"""Turnos: the combat order, whose turn it is and the end of each round.

The master runs the fight and decides who acts: the order (by initiative, by hand, or dragging the pictures of the
order strip) and whose turn it is. Players see the order and whose turn it is (the page refreshes itself by AJAX every
few seconds) and can change the hit points, AP and states of their own characters; the numbers of the enemy side are not
sent to them, only how wounded each one looks (a red veil over its picture, in ten steps) and the states it suffers (a
tag, and a GIF over its picture: it burns, it bleeds, it is frozen…, fx.py).

Two ways of taking turns (`Encounter.by_sides`):
- By sides (Aegis, game rule 22; what a fight of an Aegis campaign starts with): each round one side plays its whole
  phase and then the next. The side of the highest initiative goes first, unless the master chooses another. Each side
  plays its phase in its own way (`Encounter.side_modes`): in block (the Aegis default), the whole side at once, a single
  step of the fight («El grupo ha actuado»), with no numbers on its pictures; or one by one, each fighter when the table
  decides («Le toca»), and «Siguiente» goes on with whoever of the side has not acted yet. «Grupo uno a uno, enemigos en
  bloque» is that: the party one by one, the rest in block. All in block, a reminder keeps the free actions of the two
  highest initiatives (2 and 1 every round).
- One by one (D&D): each fighter in the order of the fight.

States take their toll at the start of each activation of whoever suffers them (game rule 31), once a round: «Quemado»
1d6 that ignores AP, «Sangrando 3» 3 hit points…; they go when their rounds run out (services.end_round). The master
makes states of their own for the campaign, with any GIF of the library. And has «Pifia» and «Crítico» on every card:
every screen plays it once.

A fight has two sides, the party and its enemies, and the master can add more (game rule 30): a third, a fourth… up to
six, each with its name. The table shows them two by two, in rows; by sides, the phases go from one side to the next,
starting with the one that attacks first.

A pair of the bestiary (Shayne and Aurox, `Character.acts_with`) side by side in the order takes one turn: both act at
once, as if they were one. A character hidden from the players (game rule 24) can be in a fight: they see its picture as
a dark silhouette and «???» for its name, until the master reveals it.
"""
import math
import random
import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Prefetch, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_noop
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from . import counters, fx, rules, silueta
from .ajax import is_ajax, respond
from .catalog_images import name_key
from .dynamics import is_dynamic, is_named_enemy, skill_parts
from .context_processors import my_states
from .factions import by_faction, campaign_factions
from .models import (
    ActiveEffect, Armor, ArmorDamage, Character, CharacterAbility, Combatant, Effect, Encounter, UniqueSkill,
    armor_max_ap,
)
from .permissions import CampaignMemberMixin, campaign_member, master_only, npc_templates_for
from .services import (
    KNOWLEDGE, MAX_AT_ONCE, active_encounter, activation_groups, acts_together, add_condition, condition_text,
    copy_into_fight, end_round, exhaust, knowledge_of, reader_knows, set_knowledge,
    group_names, into_fight, partner_for,
)
from .templatetags.mesa import avatar_color
from .views_characters import (
    HP_FIELDS, SheetError, armor_damage_amount, change_hp, hp_event_text, take_damage, unique_skill_of,
)

HP_ACTIONS = ("vida_menos", "vida_mas", "dano", "curar", "ap_menos", "ap_mas")
STATE_ACTIONS = ("estado_anadir", "estado_quitar", "estado_cambiar")
# The most a card's − or + changes at once (pressed many times in a row, or held).
MAX_STEPS = 999
# After these, a fight by sides lays its order out again and, while nobody has acted yet this round, gives the turn
# to the first of the side that starts: initiatives, fighters or the master's choice may have changed which one it is.
RESTART_ACTIONS = ("empezar", "anadir", "iniciativa", "primero", "ordenar", "lado", "bando_quitar", "modo", "modo_bando")
SIDE_ACTIONS = ("bando_anadir", "bando_quitar", "bando_nombre")
OWN_STATE_ACTIONS = ("estado_crear", "estado_borrar")
MAX_STATE_ROUNDS = 99
MAX_STATE_VALUE = 99
GRUPO, ENEMIGOS = Combatant.Side.GRUPO, Combatant.Side.ENEMIGOS
BLOQUE, INDIVIDUAL = "bloque", "individual"
# The three ways of taking turns the master chooses from: all by sides in block (Aegis), the party one by one and the
# rest in block, and one by one in the order of the fight (D&D).
MODES = {"bandos": (True, {}), "mixto": (True, {GRUPO: INDIVIDUAL}), "uno": (False, {})}
MODE_TEXT = {
    "bandos": "Turnos por bandos: cada bando actúa en bloque, primero el de la iniciativa más alta.",
    "mixto": "El grupo actúa uno a uno y los demás bandos, en bloque.",
    "uno": "Turnos uno a uno, por el orden del combate.",
}
# How long a «Pifia» or a «Crítico» is fresh: the screens that see it within this time play it, once.
FLASH_FRESH = timedelta(seconds=12)
FLASHES = {"pifia": "¡Pifia de {name}!", "critico": "¡Crítico de {name}!"}
# By sides: whose phase it is, which side attacks first and which one comes after (said on the page)...
PHASE_LABEL = {GRUPO: gettext_noop("Turno del grupo"), ENEMIGOS: gettext_noop("Turno de los enemigos")}
SIDE_LABEL = {GRUPO: gettext_noop("El grupo"), ENEMIGOS: gettext_noop("Los enemigos")}
AFTER_LABEL = {GRUPO: gettext_noop("el grupo"), ENEMIGOS: gettext_noop("los enemigos")}
# ...and in the messages of the actions (Spanish, like the others).
PHASE_TEXT = {GRUPO: "Turno del grupo", ENEMIGOS: "Turno de los enemigos"}
FIRST_TEXT = {GRUPO: "Ataca primero el grupo", ENEMIGOS: "Atacan primero los enemigos"}
DONE_TEXT = {GRUPO: "El grupo ha actuado", ENEMIGOS: "Los enemigos han actuado"}
MAX_SIDES = Encounter.MAX_SIDES
DICE = re.compile(r"^\s*(\d*)\s*d\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$", re.IGNORECASE)


# ---- The sides of the table (game rule 30): the party, its enemies and the extra ones, by their names ----

def side_label(encounter, key):
    """«El grupo», «Los enemigos», or an extra side's name."""
    return SIDE_LABEL.get(key) or encounter.extra_side_name(key) or key


def phase_label(encounter, key):
    return PHASE_LABEL.get(key) or f"Turno de {encounter.extra_side_name(key)}"


def after_label(encounter, key):
    return AFTER_LABEL.get(key) or encounter.extra_side_name(key)


def phase_text(encounter, key):
    return PHASE_TEXT.get(key) or f"Turno de {encounter.extra_side_name(key)}"


def first_text(encounter, key):
    return FIRST_TEXT.get(key) or f"Ataca primero {encounter.extra_side_name(key)}"


def done_text(encounter, key):
    return DONE_TEXT.get(key) or f"{encounter.extra_side_name(key)} ha actuado"


def side_order(encounter, combatants):
    """The sides in the order they play their phases: the one that attacks first, then the others as the table
    has them."""
    first = first_side(encounter, combatants)
    return [first] + [key for key in encounter.side_keys() if key != first]


def side_mode(encounter, key):
    """How a side plays its phase: in block (the Aegis default) or one by one."""
    return INDIVIDUAL if (encounter.side_modes or {}).get(key) == INDIVIDUAL else BLOQUE


def in_block(encounter, key):
    """By sides, a side that plays its whole phase at once: one step of the fight."""
    return encounter.by_sides and side_mode(encounter, key) == BLOQUE


def mode_of(encounter):
    """Which of the three ways the fight takes its turns: «bandos», «mixto», «uno», or «otro» (sides chosen one by one)."""
    if not encounter.by_sides:
        return "uno"
    modes = {key: side_mode(encounter, key) for key in encounter.side_keys()}
    if all(mode == BLOQUE for mode in modes.values()):
        return "bandos"
    if modes == {key: (INDIVIDUAL if key == GRUPO else BLOQUE) for key in modes}:
        return "mixto"
    return "otro"


# How wounded a fighter looks, for everyone: a red veil over its picture that thickens a little with each tenth of its
# hit points lost (WOUND_STEPS), from barely a tint to strong. Said in words for screen readers, in four.
WOUND_STEPS = 10
WOUNDS = ["", gettext_noop("Rasguños"), gettext_noop("Herido"), gettext_noop("Malherido"), gettext_noop("Al límite")]


def wound_level(hp, hp_max):
    """0 unhurt; 1 to 10 for each tenth of its hit points lost, rounded up (1 for the first point lost, 10 at 0 or
    below). Only the step reaches players: enough to judge how a fight goes, not to count hit points."""
    if hp is None or not hp_max or hp_max <= 0:
        return 0
    lost = int(hp_max) - max(int(hp), 0)
    if lost <= 0:
        return 0
    return min(WOUND_STEPS, (lost * WOUND_STEPS + int(hp_max) - 1) // int(hp_max))  # exact, in whole numbers


def wound_label(level):
    """The words for a wound step (for screen readers): Rasguños up to 20 % lost, Herido up to 50 %, Malherido up
    to 70 %, Al límite after that."""
    return WOUNDS[math.ceil(level * (len(WOUNDS) - 1) / WOUND_STEPS)] if level else ""


def effect_kind(name, gif=""):
    """The GIF of a state over a fighter's picture, by its own choice or by its name ("" for those with none:
    Cansancio, Ensordecido...). See fx.py."""
    return fx.kind_for(name, gif)


def _max_ap(armor, character):
    return armor_max_ap(armor, character.ap_bonus)


# ---- States that take their toll (game rule 31) ----

def roll(text):
    """A state's damage: «1d6», «2d4+1» or «3». (total, the dice said) — 0 when it says nothing a roll can read."""
    text = (text or "").strip()
    if text.isdigit():
        return int(text), ""
    match = DICE.match(text)
    if not match:
        return 0, ""
    count, sides = min(int(match.group(1) or 1), 20), max(2, int(match.group(2)))
    bonus = int(match.group(4) or 0) * (-1 if match.group(3) == "-" else 1)
    return max(0, sum(random.randint(1, sides) for _ in range(count)) + bonus), text


def _toll(combatant, effect, amount, dice, encounter):
    """One state's damage on one fighter: through its AP or not, as the state says."""
    name = combatant.display_name
    how = f"{amount}" + (f" ({dice})" if dice else "")
    if combatant.on_sheet:
        character = combatant.character
        try:
            if effect.tick_ignores_ap:
                before, event = change_hp(character, -amount, encounter)
                text = (f"{effect.name}: {name} pierde {how} de vida ({before} → {character.temp_hp})."
                        + hp_event_text(character, event, True))
            else:
                text = f"{effect.name}: " + take_damage(character, amount, 0, 0, encounter)
        except SheetError:
            return ""
        character.save(update_fields=HP_FIELDS)
        return text
    if combatant.instance and not effect.tick_ignores_ap:
        text = f"{effect.name}: " + _instance_damage(combatant, amount)
        combatant.save(update_fields=["hp", "ap"])
        return text
    if combatant.hp is None:
        return ""
    before = combatant.hp
    combatant.hp = max(0, before - amount)
    combatant.save(update_fields=["hp"])
    return (f"{effect.name}: {name} pierde {how} de vida ({before} → {combatant.hp})."
            + (" ¡Fuera de combate!" if before > 0 >= combatant.hp else ""))


def take_toll(encounter, fighters):
    """At the start of an activation (a fighter's, or a whole side's in block): the states that take hit points do it,
    once a round each («Quemado» 1d6, «Sangrando 3» 3…). Says what happened, for the master's message."""
    key = f"{encounter.pk}-{encounter.round}"
    texts = []
    for combatant in fighters:
        if out_of_fight(combatant):
            continue
        rows = (ActiveEffect.objects.filter(character_id=combatant.character_id) if combatant.on_sheet
                else ActiveEffect.objects.filter(combatant=combatant)).select_related("effect")
        for row in rows:
            if row.ticked == key or not row.effect.tick_dice:
                continue
            row.ticked = key
            row.save(update_fields=["ticked"])
            amount, dice = (row.value, "") if row.value else roll(row.effect.tick_dice)
            if amount > 0:
                texts.append(_toll(combatant, row.effect, amount, dice, encounter))
    return " ".join(t for t in texts if t)


# ---- By sides (Aegis, game rule 22) ----

def side_of(combatant):
    """The side of the table a fighter is on: the one the master put it on, or else the party (its characters and
    NPCs) or its enemies (anyone else)."""
    if combatant.side:
        return combatant.side
    return GRUPO if combatant.with_party else ENEMIGOS


def initiative_ranking(combatants):
    """The fighters with an initiative, the highest first. A tie goes to the first in the order of the fight
    (`combatants` comes in that order, and the sort keeps it)."""
    return sorted((c for c in combatants if c.initiative is not None), key=lambda c: -c.initiative)


def free_actions(combatants):
    """The free actions each fighter has every round, by its pk: 2 the highest initiative of the fight and 1 the
    second highest (rules.FREE_ACTIONS); nobody else has any. A reminder, in a fight all in block."""
    return {c.pk: n for c, n in zip(initiative_ranking(combatants), rules.FREE_ACTIONS)}


def first_side(encounter, combatants):
    """The side that plays its phase first: the master's choice, or else the side of the highest initiative (the
    party while nobody has one)."""
    if encounter.first_side and encounter.first_side in encounter.side_keys():
        return encounter.first_side
    ranking = initiative_ranking(combatants)
    return side_of(ranking[0]) if ranking else GRUPO


def play_order(encounter, combatants):
    """The order the fight is played in. By sides: the fighters of the side that goes first and then those of each
    other side, in turn, each side in the order of the fight. One by one: the order of the fight."""
    if not encounter.by_sides:
        return list(combatants)
    rank = {key: i for i, key in enumerate(side_order(encounter, combatants))}
    return sorted(combatants, key=lambda c: rank.get(side_of(c), len(rank)))


def out_of_fight(combatant):
    """Dead, or beaten (a generic NPC, one of its instances or an enemy without a sheet at 0 hit points): by sides,
    «Siguiente» passes it by (the master can still give it the turn with «Le toca»)."""
    if combatant.on_sheet:
        return combatant.character.dead or combatant.character.out_of_combat
    return combatant.hp is not None and combatant.hp <= 0


def _waiting(group):
    """By sides: a fighter (or a pair) that still has to act this round."""
    return not all(c.acted for c in group) and not all(out_of_fight(c) for c in group)


def _group_of(groups, combatant):
    """The turn (one fighter, or a pair) that holds a combatant."""
    return next(g for g, group in enumerate(groups) if combatant in group)


def _group_at(groups, index):
    """The group of the order that holds the combatant at `index`, and where that group starts."""
    start = 0
    for g, group in enumerate(groups):
        if index < start + len(group):
            return g, start
        start += len(group)
    return len(groups) - 1, start - len(groups[-1])


def _renumber(combatants):
    for order, combatant in enumerate(combatants):
        if combatant.order != order:
            combatant.order = order
            combatant.save(update_fields=["order"])


def _side_members(combatants, key):
    return [c for c in combatants if side_of(c) == key]


def _settle_sides(encounter, restart=False):
    """A fight by sides keeps its order by sides (the side that goes first, then the other), with the turn where it
    was. With `restart`, while nobody has acted yet this round, the turn goes to the first of the side that starts:
    after the initiatives, the fighters or the master's choice change, it may be another one."""
    if not encounter.by_sides:
        return
    combatants = list(encounter.combatants.select_related("character"))
    if not combatants:
        return
    actor = combatants[min(encounter.turn_index, len(combatants) - 1)]
    ordered = play_order(encounter, combatants)
    if ordered != combatants:
        _renumber(ordered)
    groups = activation_groups(ordered)
    if restart and not any(c.acted for c in ordered):
        group = next((group for group in groups if _waiting(group)), groups[0])
    else:
        group = groups[_group_of(groups, actor)]
    if in_block(encounter, side_of(group[0])):
        group = [_side_members(ordered, side_of(group[0]))[0]]  # a side in block: its turn is the side
    if ordered.index(group[0]) != encounter.turn_index:
        encounter.turn_index = ordered.index(group[0])
        encounter.save(update_fields=["turn_index"])


def _flash(combatant, now):
    """The master's «Pifia» or «Crítico» on this card, while it is fresh: (kind, its id: the card and the moment), or
    ("", None)."""
    if combatant.flash in fx.FLASHES and combatant.flash_at and now - combatant.flash_at < FLASH_FRESH:
        return combatant.flash, f"{combatant.pk}-{int(combatant.flash_at.timestamp() * 1000)}"
    return "", None


def turns_context(request, campaign, is_master):
    user = request.user
    encounter = active_encounter(campaign)
    context = {"campaign": campaign, "is_master": is_master, "encounter": encounter}
    if encounter is None:
        return context
    states = ActiveEffect.objects.select_related("effect").order_by("effect__name")
    in_order = list(encounter.combatants.select_related("character__player").prefetch_related(
        Prefetch("character__activeeffect_set", queryset=states), Prefetch("effects", queryset=states)))
    # Equipped armor of every character in the fight, in one query (max AP, game rule 2).
    armors = {a.carrier: a for a in Armor.objects.filter(
        equipped=True, item__inventory__character_id__in=[c.character_id for c in in_order if c.character_id]
    ).select_related("armor_type").annotate(carrier=F("item__inventory__character_id"))}
    # The master's reminder on each card of what makes its fight unique: its unique skill's name and the rule it breaks.
    # Its other gimmicks (abilities told as a dynamic: a final phase, an alternative) go after it.
    dynamics = {}
    if is_master and campaign.is_aegis:
        ids = [c.character_id for c in in_order if c.character_id]
        for s in UniqueSkill.objects.filter(character_id__in=ids, status=UniqueSkill.Status.APROBADA).select_related("ability"):
            dynamics.setdefault(s.character_id, []).insert(
                0, {"name": s.ability.name, "rule": skill_parts(s.ability.description)["rule"], "unique": True})
        for row in (CharacterAbility.objects.filter(character_id__in=ids, ability__unique=False)
                    .select_related("ability").order_by("ability__name")):
            if is_dynamic(row.ability.description):
                dynamics.setdefault(row.character_id, []).append(
                    {"name": row.ability.name, "rule": skill_parts(row.ability.description)["rule"]})
    by_sides = encounter.by_sides
    now = timezone.now()
    # The order it is played in (by sides: the side that goes first, then the others), and whose turn it is: one
    # combatant, a pair that acts at once, or (a side in block) the whole side. One by one, who comes after.
    combatants = play_order(encounter, in_order)
    groups = activation_groups(combatants)
    current = after = None
    if combatants:
        current = _group_of(groups, in_order[min(encounter.turn_index, len(in_order) - 1)])
        after = (current + 1) % len(groups) if len(groups) > 1 and not by_sides else None
    phase = side_of(groups[current][0]) if by_sides and current is not None else None
    block_phase = phase is not None and in_block(encounter, phase)
    rows, group_of, turns_of_side, place_in_side = [], {}, {}, {}
    # The campaign's counters that go on the cards (Cordura, Oxígeno… with «Sale en las cartas del combate»).
    on_cards = counters.combat_counters(campaign, [c.character for c in combatants if c.character_id and c.on_sheet],
                                        is_master, user)
    for g, group in enumerate(groups):
        # ‹ › move a turn within its side (by sides) or within the whole order.
        turns_of_side.setdefault(side_of(group[0]) if by_sides else None, []).append(g)
        for combatant in group:
            group_of[combatant.pk] = g
    for i, combatant in enumerate(combatants):
        character = combatant.character
        side = side_of(combatant)
        # One of a generic NPC (game rule 25): its numbers and states are its own, in this fight; its sheet, what it is.
        alone = combatant.instance
        pc = character is not None and not character.is_npc
        mine = pc and character.player_id == user.pk
        # Hidden from the players (game rule 24): they see a silhouette and «???» until the master reveals it.
        hidden = character is not None and character.hidden
        veiled = hidden and not is_master and not mine
        # Its silhouette (silueta.py), for everyone but its own player: the master sees what the players see. Without one,
        # the CSS filter does it.
        dark = silueta.silhouette_of(character) if hidden and not mine else ""
        # The enemy side's numbers are the master's alone: players judge how it goes from what the
        # master tells them, not from hit points. They see the party's, an NPC the master put in it
        # included (rule 23), and their own wherever it stands (a character turned against the group).
        shown = (is_master or mine or (character is not None and character.party_member and combatant.with_party)) and not veiled
        wound = wound_level(combatant.current_hp, combatant.max_hp)
        g = group_of[combatant.pk]
        side_turns = turns_of_side[side if by_sides else None]
        # Its number in the order: none in a side that plays in block (it is not a turn of its own); in a side one by
        # one, its place in the side; one by one (D&D), its place in the fight.
        place_in_side[side] = place_in_side.get(side, 0) + 1
        position = (None if in_block(encounter, side) else place_in_side[side]) if by_sides else i + 1
        # States show on every card (a fighter on fire is there for all to see); how many rounds they last, only where
        # the numbers do.
        effects = []
        for e in (character.activeeffect_set.all() if combatant.on_sheet else combatant.effects.all()):
            kind = effect_kind(e.effect.name, e.effect.gif)
            effects.append({"pk": e.pk, "name": e.effect.name, "value": e.value,
                            "rounds": e.remaining_turns if shown else None,
                            "kind": kind, "icon": fx.icon_for(e.effect.name, kind), "levels": kind in fx.LEVELS,
                            "description": e.effect.description})
        # One animation for each kind of state; a state with levels (Cansancio) shows its level: a drop for each.
        kinds = {}
        for e in effects:
            if e["kind"]:
                kinds.setdefault(e["kind"], e["value"])
        flash, flash_id = _flash(combatant, now)
        is_current = (side == phase) if block_phase else g == current
        rows.append({
            "c": combatant, "current": is_current, "pc": pc, "mine": mine, "shown": shown,
            "name": "???" if veiled else combatant.display_name, "hidden": hidden, "veiled": veiled,
            # The card: its side of the table, its place in the order, its picture.
            "party": combatant.with_party, "position": position, "next": g == after,
            "acted": by_sides and combatant.acted and not is_current,
            "portrait": (dark or character.portrait) if character is not None else "",
            "dark": bool(dark), "hidden_seen": hidden and not mine,
            # The whole picture («Ver la imagen entera»): never the real one of a hidden character to the players.
            "true_portrait": "" if veiled or character is None else character.portrait,
            "color": avatar_color(character if character is not None else combatant),
            "can_touch": is_master or mine,
            "kind": gettext_noop("?") if veiled else (
                gettext_noop("PJ") if pc else (gettext_noop("PNJ") if character else gettext_noop("Enemigo"))),
            "hp": combatant.current_hp if shown else None, "hp_max": combatant.max_hp if shown else None,
            # A quarter of its hit points or fewer: its numbers glow red on the card.
            "low": bool(shown and combatant.max_hp and combatant.current_hp is not None
                        and 0 < combatant.current_hp * 4 <= combatant.max_hp),
            "ap": (combatant.ap if alone else character.temp_ap) if character and shown else None,
            "ap_max": _max_ap(armors.get(character.pk), character) if character and shown else None,
            "instance": alone,
            "dead": bool(combatant.on_sheet and character.dead),
            "down": bool(combatant.on_sheet and character.knocked_down),
            # Beaten, not dead: a generic NPC (rule 25), one of its instances or an enemy without a sheet, at 0 hit points.
            "out": not (combatant.on_sheet and character.dead) and out_of_fight(combatant),
            "effects": effects, "fx": [{"kind": kind, "layers": fx.layers(kind, value)} for kind, value in kinds.items()],
            # «Más información»: its weapons, attacks and abilities, as far as the reader knows them (combat_info).
            "info_url": reverse("turns_info", args=[campaign.pk, combatant.pk]) if character is not None else "",
            "knowledge": knowledge_of(character) if character is not None else "",
            "dynamics": dynamics.get(combatant.character_id, []),
            "counters": on_cards.get(combatant.character_id, []) if shown and combatant.on_sheet else [],
            "flash": flash, "flash_id": flash_id, "flash_layers": fx.layers(flash) if flash else [],
            "hint": rules.ability_modifier(character.dexterity) if character and is_master else None,
            "wound": wound, "wound_label": wound_label(wound),
            # ‹ › move its turn (itself, or the pair it is in) one place in the order.
            "first": g == side_turns[0], "last": g == side_turns[-1],
            "partner": "" if veiled else next((o.display_name for o in groups[g] if o.pk != combatant.pk), ""),
            "sheet": shown and character is not None,
            # In the order strip, by sides: where each side starts.
            "side_change": by_sides and i > 0 and side != side_of(combatants[i - 1]),
            # Its side of the table (game rule 30), and whether it plays its phase in block.
            "side": side, "block": in_block(encounter, side),
        })
    actor_rows = [r for r in rows if r["current"]]
    next_rows = [r for r in rows if r["next"]]
    names = lambda rs: " y ".join(r["name"] for r in rs)  # noqa: E731 — as the players may see them («???»)
    context.update(rows=rows, actor=actor_rows[0]["c"] if actor_rows else None,
                   actor_row=actor_rows[0] if actor_rows else None, actor_rows=actor_rows[:6],
                   actor_names=side_label(encounter, phase) if block_phase else names(actor_rows),
                   block_phase=block_phase,
                   next_row=next_rows[0] if next_rows else None, next_names=names(next_rows),
                   # The two sides of the table, each in the order of the fight.
                   party_rows=[r for r in rows if r["side"] == GRUPO],
                   enemy_rows=[r for r in rows if r["side"] == ENEMIGOS],
                   my_turn=any(r["mine"] for r in actor_rows),
                   # The states to put on a card, for whoever can touch one: the catalog's and the master's own.
                   conditions=list(Effect.objects.conditions(campaign)) if is_master or any(r["mine"] for r in rows) else [])
    # The same, with their pictures, for the box that puts one on a card (cards.js): once for the whole fight.
    kinds = {e.pk: effect_kind(e.name, e.gif) for e in context["conditions"]}
    context["condition_data"] = [{"pk": e.pk, "name": e.name, "kind": kinds[e.pk], "icon": fx.icon_for(e.name, kinds[e.pk]),
                                  "levels": kinds[e.pk] in fx.LEVELS} for e in context["conditions"]]
    # Every side of the table (game rule 30), in rows of two: the party and its enemies, then the extra ones.
    keys = encounter.side_keys()
    sides = [{"key": key, "name": side_label(encounter, key), "extra": key not in (GRUPO, ENEMIGOS), "n": i + 1,
              "mode": side_mode(encounter, key), "block": in_block(encounter, key),
              "playing": by_sides and key == phase, "rows": [r for r in rows if r["side"] == key]}
             for i, key in enumerate(keys)]
    # A fighter of a side taken away goes back to the party or to its enemies.
    for r in rows:
        if r["side"] not in keys:
            r["side"] = GRUPO if r["c"].with_party else ENEMIGOS
            sides[0 if r["side"] == GRUPO else 1]["rows"].append(r)
    # The order strip: by sides, one stretch per side in the order of the phases; one by one, a single stretch.
    by_key = {side["key"]: side for side in sides}
    strip = ([{**by_key[key], "rows": [r for r in rows if r["side"] == key]} for key in side_order(encounter, in_order)
              if key in by_key] if by_sides else [{"key": "", "name": "", "block": False, "playing": False, "rows": rows}])
    context.update(sides=sides, side_rows=[sides[i:i + 2] for i in range(0, len(sides), 2)], strip=strip,
                   many_sides=len(sides) > 2, can_add_side=len(sides) < MAX_SIDES, max_sides=MAX_SIDES,
                   mode=mode_of(encounter))
    if by_sides:
        first = first_side(encounter, in_order)
        waiting = [h for h, group in enumerate(groups) if h != current and _waiting(group)]
        # What comes after the side whose phase it is: the next side, in the order of the phases, with someone to act.
        playing = side_order(encounter, in_order)
        still = {side_of(groups[h][0]) for h in waiting}
        later = playing[playing.index(phase) + 1:] if phase in playing else playing
        coming_side = next((key for key in later if key in still and key != phase), None)
        all_block = all(in_block(encounter, key) for key in keys)
        visible = {r["c"].pk: r for r in rows}
        context.update(
            first_side=first, first_label=side_label(encounter, first), first_auto=not encounter.first_side,
            phase_label=phase_label(encounter, phase) if phase else "",
            # Who of the side whose phase it is still has to act, in no fixed order (a side in block acts at once).
            waiting_names="" if block_phase else ", ".join(
                names([visible[c.pk] for c in groups[h]]) for h in waiting if side_of(groups[h][0]) == phase),
            after_label=after_label(encounter, coming_side) if coming_side else "",
            # All in block: the free actions of the two highest initiatives, as a reminder.
            free_reminder=all_block,
            free_leaders=[{"name": visible[c.pk]["name"], "initiative": c.initiative, "free": n, "tokens": range(n),
                           "party": c.with_party} for c, n in zip(initiative_ranking(combatants), rules.FREE_ACTIONS)]
            if all_block else [],
            # A player whose side is playing its phase one by one, with a character still to act.
            my_side_turn=not block_phase and not any(r["mine"] for r in actor_rows) and any(
                r["mine"] and r["side"] == phase and not r["acted"] for r in rows),
        )
    # A player's reminder of what their characters suffer, at the top of the part that refreshes (game rule 31).
    context["my_states"] = [] if is_master else my_states(user, campaign)
    if is_master:
        # Who can still come in: anyone not in the fight yet, and a generic NPC however many of it there are already.
        inside = {c.character_id for c in combatants if c.on_sheet}
        in_campaign = (Character.objects.filter(campaigns=campaign).select_related("faction", "char_class", "acts_with")
                       .order_by("name"))
        # The NPCs and the templates by faction (game rule 29), as «Personajes» shows them; a search box filters them.
        factions = campaign_factions(campaign)
        add_npcs = list(in_campaign.filter(is_npc=True).exclude(Q(pk__in=inside) & Q(unique_person=True)))
        add_templates = list(npc_templates_for(campaign).select_related("acts_with", "faction", "char_class")
                             .order_by("name"))
        for character in add_npcs + add_templates:
            character.search = name_key(" ".join(
                [character.name] + ([character.faction.title] if character.faction_id in factions else [])
                + ([character.char_class.name] if character.char_class_id else [])))
        # The bestiary: each NPC once, as a card. A template comes in as one (its partner behind it); an NPC of the
        # campaign that is not a template (a copy), as itself. A person already fighting stays, marked, not addable.
        bestiary, seen = [], set()
        for character, kind in [(t, "plantilla") for t in add_templates] + [(c, "personaje") for c in add_npcs]:
            if character.pk in seen:
                continue
            seen.add(character.pk)
            character.add_as = kind
            character.fighting = not character.generic and character.pk in inside
            bestiary.append(character)
        bestiary.sort(key=lambda c: name_key(c.name))
        context.update(
            add_pcs=in_campaign.filter(is_npc=False, status=Character.Status.APROBADO).exclude(pk__in=inside),
            add_npcs=add_npcs, add_npc_groups=by_faction(add_npcs, factions),
            add_templates=add_templates, add_template_groups=by_faction(add_templates, factions),
            bestiary=bestiary, bestiary_groups=by_faction(bestiary, factions),
            max_at_once=MAX_AT_ONCE,
            # The master's own states (game rule 31), and the library of GIFs to give them one.
            own_states=list(Effect.objects.filter(campaign=campaign).order_by("name")),
            gif_choices=fx.choices(),
        )
    return context


class TurnsView(CampaignMemberMixin, TemplateView):
    template_name = "turns.html"

    def get(self, request, *args, **kwargs):
        if is_ajax(request):
            html = render_to_string("partials/turns_list.html", turns_context(request, self.campaign, self.is_master), request=request)
            return JsonResponse({"html": html, "target": "#turnos"})
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(turns_context(self.request, self.campaign, self.is_master))
        return context


# ---- «Más información» of a card: its weapons, attacks and abilities (game rule 24) ----

def _weapon_rows(character):
    """Its equipped weapons, each with its to-hit bonus, its attacks (damage, reach) and its traits."""
    rows = []
    weapons = (character.inventory_set.filter(item__weapon__equipped=True)
               .select_related("item__weapon").prefetch_related("item__itemeffect_set__effect").order_by("item__name"))
    for row in weapons:
        weapon = row.item.weapon
        try:
            to_hit = weapon.to_hit_bonus(character)
        except ValueError:
            to_hit = None
        attacks = []
        for attack in weapon.attacks.prefetch_related("dice", "armor_damages"):
            meta = ["Alcance sin definir" if attack.range is None else f"Alcance {attack.range} m"]
            if attack.area:
                meta.append(f"área {attack.area} m")
            if attack.cooldown:
                meta.append(f"enfriamiento {attack.cooldown} rondas")
            meta += [str(damage) for damage in attack.armor_damages.all()]
            attacks.append({"name": attack.name, "damage": weapon.damage_text(attack, character), "meta": " · ".join(meta)})
        traits = [e.effect.name + (f" {e.value}" if e.value is not None else "") for e in row.item.itemeffect_set.all()]
        rows.append({"name": row.item.name, "to_hit": to_hit, "attacks": attacks, "traits": traits,
                     "text": row.item.description})
    return rows


def combat_info(request, campaign, combatant):
    """What a reader may know of a fighter (game rule 24). The master and its own player: everything. The players: of a
    hidden one, nothing (not even how it looks); of an unknown one, how it looks; of a known one (and of the party),
    its weapons, attacks and abilities."""
    character = combatant.character
    is_master = request.is_master
    context = {"campaign": campaign, "is_master": is_master, "c": combatant, "character": character,
               "knowledge_choices": KNOWLEDGE.items()}
    if character is None:  # an enemy without a sheet: only its name
        return {**context, "level": "sin-ficha", "name": combatant.display_name}
    level = reader_knows(character, request.user, is_master)
    context.update(level=level, knowledge=knowledge_of(character),
                   name="???" if level == "oculto" else combatant.display_name,
                   portrait="" if level == "oculto" else character.portrait)
    if level != "conocido":
        return context
    skill = unique_skill_of(character) if campaign.is_aegis else None
    if skill and skill.status != skill.Status.APROBADA:
        skill = None
    abilities = [row for row in character.characterability_set.select_related("ability").order_by("ability__name")
                 if not (skill and row.ability_id == skill.ability_id)]
    # Its other gimmicks (abilities told as a dynamic) go as cards, like its unique skill.
    gimmicks = [row for row in abilities if campaign.is_aegis and not row.ability.unique and is_dynamic(row.ability.description)]
    abilities = [row for row in abilities if row not in gimmicks]
    context.update(weapons=_weapon_rows(character), abilities=abilities, unique_skill=skill, gimmicks=gimmicks,
                   enemy_dynamic=is_master and is_named_enemy(character),
                   spells=list(character.spells.order_by("level", "name").values_list("name", flat=True)),
                   race=character.race, char_class=character.char_class, level_number=character.level)
    return context


@campaign_member
def turns_info(request, campaign, pk):
    """«Más información» of a card: a box over the fight (mesa.js opens it, the page behind blurred). The master says
    here what the players know of it (oculto, desconocido, conocido)."""
    combatant = get_object_or_404(Combatant.objects.select_related("character__race", "character__char_class"),
                                  pk=pk, encounter__campaign=campaign)
    msg = ""
    if request.method == "POST":
        master_only(request)
        if combatant.character is not None:
            msg = set_knowledge(combatant.character, request.POST.get("conocimiento", ""))
    context = combat_info(request, campaign, combatant)
    if is_ajax(request):
        html = render_to_string("partials/combat_info.html", context, request=request)
        return JsonResponse({"html": html, "target": "#info-combate-cuerpo", "msg": msg})
    return render(request, "combat_info_page.html", context)


class TurnError(Exception):
    pass


def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _instance_damage(combatant, amount, penetrating=0, shredding=0):
    """A hit on one of a generic NPC (game rule 25), as on a sheet (game rule 3): True Damage = Damage − AP goes to
    its hit points, penetrante ignores that many AP for this hit and triturante takes them away afterwards. It never
    dies: at 0 it is out of the fight."""
    damages = [(kind, n) for kind, n in ((ArmorDamage.Type.PENETRATING, penetrating),
                                         (ArmorDamage.Type.SHREDDING, shredding)) if n]
    ap = combatant.ap or 0
    met = rules.ap_against_attack(ap, damages)
    true = rules.true_damage(amount, ap, damages)
    before = combatant.hp
    combatant.hp = rules.clamp(before - true, 0, combatant.hp_max)
    combatant.ap = rules.ap_after_attack(ap, damages)
    how = f"{amount} − {met} AP = {true}" if met else f"{amount}"
    if penetrating:
        how += f" (penetrante {penetrating})"
    msg = f"{combatant.display_name} recibe {how} de daño: vida {before} → {combatant.hp}."
    if combatant.ap != ap:
        msg += f" Triturante {shredding}: AP {ap} → {combatant.ap}."
    return msg + (" ¡Fuera de combate!" if before > 0 >= combatant.hp else "")


def _touch(request, combatant, action, encounter):
    """Hit points and AP from the turns list: on the sheet for characters, on the combatant for enemies and for each
    one of a generic NPC. For characters and those instances, damage goes through their AP; characters can be knocked
    down or die (house rule)."""
    amount = _number(request.POST.get("cantidad"))
    if action in ("dano", "curar"):
        if amount is None or amount <= 0:
            raise TurnError("Escribe una cantidad mayor que 0.")
        delta = -amount if action == "dano" else amount
    else:
        # The − and + of a card: one, or as many as were pressed in a row (`pasos`: the card counts them and sends
        # them at once, cards.js). Not `cantidad`, the damage's box, which may hold a number meanwhile.
        steps = _number(request.POST.get("pasos"))
        steps = 1 if steps is None or steps < 1 else min(steps, MAX_STEPS)
        delta = -steps if action.endswith("menos") else steps
    character = combatant.character
    name = combatant.display_name
    if action.startswith("ap"):
        if character is None:
            raise TurnError(f"{name} no lleva armadura de ficha.")
        if combatant.instance:
            combatant.ap = rules.clamp((combatant.ap or 0) + delta, 0, character.max_ap)
            combatant.save(update_fields=["ap"])
            return ""
        character.temp_ap = rules.clamp(character.temp_ap + delta, 0, character.max_ap)
        character.save(update_fields=["temp_ap"])
        return ""
    if combatant.instance and action == "dano":
        try:
            msg = _instance_damage(combatant, amount, armor_damage_amount(request.POST.get("penetrante")),
                                   armor_damage_amount(request.POST.get("triturante")))
        except SheetError as error:
            raise TurnError(str(error))
        combatant.save(update_fields=["hp", "ap"])
        return msg
    if combatant.on_sheet:
        try:
            if action == "dano":
                msg = take_damage(character, amount, armor_damage_amount(request.POST.get("penetrante")),
                                  armor_damage_amount(request.POST.get("triturante")), encounter)
            else:
                before, event = change_hp(character, delta, encounter)
                msg = (f"{name}: vida {before} → {character.temp_hp}." if action == "curar" else "")
                msg = (msg + hp_event_text(character, event, True)).strip()
        except SheetError as error:
            raise TurnError(str(error))
        character.save(update_fields=HP_FIELDS)
        return msg
    # Enemies without a sheet and instances: their own hit points (an enemy without a sheet has no AP).
    if combatant.hp is None:
        raise TurnError(f"{name} no tiene vida apuntada.")
    before = combatant.hp
    combatant.hp = max(0, before + delta) if combatant.hp_max is None else rules.clamp(before + delta, 0, combatant.hp_max)
    combatant.save(update_fields=["hp"])
    after = combatant.hp
    if action in ("dano", "curar"):
        return f"{name}: vida {before} → {after}." + (" ¡Fuera de combate!" if after == 0 else "")
    return ""


def _state(post, combatant, action, campaign):
    """A state put on a card (from its list, for some rounds, with an intensity if it has one: Sangrado 3) or taken off
    it (the × of its tag): on the character's sheet, or on the combatant for an enemy without one and for each one of a
    generic NPC."""
    owner = {"character": combatant.character} if combatant.on_sheet else {"combatant": combatant}
    name = combatant.display_name
    if action == "estado_anadir":
        if not post.get("efecto"):
            raise TurnError("Elige un estado.")
        effect = get_object_or_404(Effect.objects.conditions(campaign), pk=_number(post.get("efecto")))
        rounds = _number(post.get("rondas"))
        rounds = 1 if rounds is None or rounds < 1 else min(rounds, MAX_STATE_ROUNDS)
        value = _number(post.get("intensidad"))
        value = rules.clamp(value, 1, MAX_STATE_VALUE) if value else None
        row = add_condition(effect, rounds, value=value, **owner)
        return condition_text(name, effect, row, rounds, value)
    row = get_object_or_404(ActiveEffect.objects.select_related("effect"), pk=_number(post.get("estado")), **owner)
    if action == "estado_cambiar":
        # Its rounds and its intensity, from its tag on the card: what is sent is what it is now.
        rounds, value = _number(post.get("rondas")), _number(post.get("intensidad"))
        fields = []
        if rounds is not None:
            row.remaining_turns = rules.clamp(rounds, 1, MAX_STATE_ROUNDS)
            fields.append("remaining_turns")
        # Cansancio's intensity is its level: never none, and at the last one its sufferer dies (as add_condition).
        levels = fx.kind_for(row.effect.name, row.effect.gif) in fx.LEVELS
        if "intensidad" in post:
            top = fx.EXHAUSTION_DEATH if levels else MAX_STATE_VALUE
            row.value = rules.clamp(value, 1, top) if value else (1 if levels else None)
            fields.append("value")
        if not fields:
            raise TurnError("¿Qué cambias del estado?")
        row.save(update_fields=fields)
        if levels:
            row.killed = row.value >= fx.EXHAUSTION_DEATH and exhaust(**owner)
            return condition_text(name, row.effect, row, row.remaining_turns, row.value)
        strength = f" {row.value}" if row.value else ""
        rounds_text = "1 ronda" if row.remaining_turns == 1 else f"{row.remaining_turns} rondas"
        return f"{name}: {row.effect.name}{strength}, {rounds_text}."
    row.delete()
    return f"{name}: sin {row.effect.name}."


def _own_state(post, campaign, action):
    """The master's own states (game rule 31): a special bleeding, a cursed fire… with a GIF of the library, what it
    takes each activation and whether that goes through AP. Or one of them deleted (it leaves every card it was on)."""
    if action == "estado_borrar":
        effect = get_object_or_404(Effect, pk=_number(post.get("efecto")), campaign=campaign)
        effect.delete()
        return f"Estado borrado: {effect.name}."
    name = post.get("nombre", "").strip()[:100]
    if not name:
        raise TurnError("Ponle nombre al estado.")
    if Effect.objects.conditions(campaign).filter(name__iexact=name).exists():
        raise TurnError(f"Ya hay un estado que se llama «{name}».")
    gif = post.get("gif", "")
    if gif not in fx.LIBRARY:
        raise TurnError("Elige su GIF.")
    dice = post.get("dano", "").strip()[:20]
    if dice.strip("0") == "":
        dice = ""
    if dice and not (dice.isdigit() or DICE.match(dice)):
        raise TurnError("El daño por activación se escribe como 1d6, 2d4+1 o 3.")
    Effect.objects.create(name=name, description=post.get("descripcion", "").strip()[:2000], gif=gif, tick_dice=dice,
                          tick_ignores_ap=post.get("ignora_ap") == "1", campaign=campaign)
    return f"Nuevo estado: {name}." + (f" Quita {dice} al empezar cada activación." if dice else "")


def joined_text(joined):
    """«Bandido 1, Bandido 2 y Bandido 3 entran en el combate.»; a pair, «… : actúan a la vez.»"""
    names = [c.display_name for c in joined]
    text = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " y " + names[-1]
    pair = len(activation_groups(joined)) < len(joined)
    return f"{text} {'entra' if len(names) == 1 else 'entran'} en el combate" + (": actúan a la vez." if pair else ".")


def _keep_pairs_together(combatants):
    """After sorting: each partner goes right behind the first of its pair (they act at once, with the
    best initiative of the two)."""
    ordered = []
    for combatant in combatants:
        if combatant in ordered:
            continue
        ordered.append(combatant)
        mate = next((o for o in combatants if o not in ordered and acts_together(combatant.character, o.character)), None)
        if mate is not None:
            ordered.append(mate)
    return ordered


def _starting(encounter, combatants, coming):
    """Whoever starts an activation now: the group that has the turn, or (a side in block) the whole side. Where the
    turn goes, and the fighters whose states take their toll."""
    side = side_of(coming[0])
    if in_block(encounter, side):
        members = _side_members(combatants, side)
        return combatants.index(members[0]), members
    return combatants.index(coming[0]), coming


def _announce(encounter, coming, switched):
    """«Turno de Kaida.», «Turno de los enemigos: Orco 1.», or (in block) «Turno de los enemigos.»"""
    side = side_of(coming[0])
    if in_block(encounter, side):
        return f"{phase_text(encounter, side)}."
    if switched:
        return f"{phase_text(encounter, side)}: {group_names(coming)}."
    return f"Turno de {group_names(coming)}."


def _next_by_sides(encounter, combatants, groups):
    """By sides, «Siguiente»: whoever had the turn has acted (in block, its whole side). Next, whoever of its side has
    not acted yet (one by one: the first in the order; the table can give the turn to another with «Le toca»), then the
    next side; when everyone has acted, a new round, and the side that goes first starts again. Fighters out of the
    fight are passed by. The states of whoever starts an activation take their toll."""
    current, _ = _group_at(groups, min(encounter.turn_index, len(combatants) - 1))
    side = side_of(groups[current][0])
    block = in_block(encounter, side)
    done = _side_members(combatants, side) if block else groups[current]
    for combatant in done:
        if not combatant.acted:
            combatant.acted = True
            combatant.save(update_fields=["acted"])
    waiting = [group for group in groups if _waiting(group)]
    coming = None if block else next((group for group in waiting if side_of(group[0]) == side), None)
    if coming is None:
        order = side_order(encounter, combatants)
        later = order[order.index(side) + 1:] if side in order else order
        coming = next((group for key in later for group in waiting if side_of(group[0]) == key),
                      waiting[0] if waiting else None)
    prefix = f"{done_text(encounter, side)}. " if block else ""
    if coming is None:
        encounter.round += 1
        end_round(encounter)  # everyone can act again
        for combatant in combatants:
            combatant.acted = False
        coming = next((group for group in groups if _waiting(group)), groups[0])
        msg = prefix + f"Ronda {encounter.round}. " + _announce(encounter, coming, True)
    else:
        msg = prefix + _announce(encounter, coming, side_of(coming[0]) != side)
    encounter.turn_index, starting = _starting(encounter, combatants, coming)
    encounter.save(update_fields=["turn_index", "round"])
    toll = take_toll(encounter, starting)
    return (msg + " " + toll).strip()


def _side_action(post, encounter, action):
    """The master's sides (game rule 30): a new one (up to MAX_SIDES, «Bando 3» unless it gets a name), another name
    for an extra one, or an extra one taken away: its fighters go back to the party (its own) or to its enemies."""
    keys = encounter.side_keys()
    if action == "bando_anadir":
        if len(keys) >= MAX_SIDES:
            raise TurnError(f"Un combate tiene como mucho {MAX_SIDES} bandos.")
        number = next(n for n in range(3, MAX_SIDES + 1) if f"bando-{n}" not in keys)
        name = post.get("nombre", "").strip()[:60] or f"Bando {len(keys) + 1}"
        encounter.extra_sides = encounter.extra_sides + [{"key": f"bando-{number}", "name": name}]
        encounter.save(update_fields=["extra_sides"])
        return f"Nuevo bando en la mesa: {name}."
    key = post.get("bando", "")
    side = next((side for side in encounter.extra_sides if side["key"] == key), None)
    if side is None:
        raise TurnError("Ese bando no se puede cambiar: el grupo y los enemigos están siempre.")
    if action == "bando_nombre":
        name = post.get("nombre", "").strip()[:60]
        if not name or name == side["name"]:
            return ""
        encounter.extra_sides = [dict(s, name=name) if s["key"] == key else s for s in encounter.extra_sides]
        encounter.save(update_fields=["extra_sides"])
        return f"El bando «{side['name']}» se llama ahora «{name}»."
    encounter.extra_sides = [s for s in encounter.extra_sides if s["key"] != key]
    fields = ["extra_sides"]
    if encounter.first_side == key:
        encounter.first_side = ""
        fields.append("first_side")
    encounter.side_modes = {k: v for k, v in (encounter.side_modes or {}).items() if k != key}
    fields.append("side_modes")
    encounter.save(update_fields=fields)
    moved = encounter.combatants.filter(side=key).update(side="")
    return f"Fuera el bando «{side['name']}»." + (
        f" Sus {moved} combatientes vuelven al grupo o a los enemigos." if moved > 1
        else " Su combatiente vuelve al grupo o a los enemigos." if moved else "")


def _move(encounter, combatants, groups, combatant, before_pk):
    """Dragged in the order strip: its turn (itself, or its pair) goes right before another's, or to the end of its
    side (by sides) or of the fight. By sides it stays in its side. Whoever has the turn keeps it."""
    actor = combatants[min(encounter.turn_index, len(combatants) - 1)]
    g, _ = _group_at(groups, combatants.index(combatant))
    moving = groups[g]
    rest = [group for h, group in enumerate(groups) if h != g]
    target = next((group for group in rest if any(c.pk == before_pk for c in group)), None)
    side = side_of(moving[0])
    if target is not None and encounter.by_sides and side_of(target[0]) != side:
        target = None  # by sides a card stays in its side: dropped on another, it goes to the end of its own
    if target is not None:
        at = rest.index(target)
    elif encounter.by_sides:
        mine = [h for h, group in enumerate(rest) if side_of(group[0]) == side]
        at = mine[-1] + 1 if mine else len(rest)
    else:
        at = len(rest)
    rest.insert(at, moving)
    ordered = [c for group in rest for c in group]
    if ordered == combatants:
        return ""
    _renumber(ordered)
    encounter.turn_index = _group_at(activation_groups(ordered), ordered.index(actor))[1]
    encounter.save(update_fields=["turn_index"])
    return f"{group_names(moving)}: nuevo puesto en el orden."


def _master_action(request, campaign, encounter, action):
    post = request.POST
    if action == "empezar":
        if encounter is not None:
            raise TurnError("Ya hay un combate en marcha.")
        try:
            # Aegis plays by sides, every side in block; the SRD, one by one. The master can change it during the fight.
            encounter = Encounter.objects.create(campaign=campaign, by_sides=campaign.is_aegis)
        except IntegrityError:
            raise TurnError("Ya hay un combate en marcha.")
        # The party (its NPCs too), but not a hidden character: that would give it away (rule 24). The master adds
        # one when it shows up, as a silhouette for the players.
        for order, character in enumerate(campaign.party.filter(hidden=False).order_by("name")):
            Combatant.objects.create(encounter=encounter, character=character, order=order)
        return "Empieza el combate con el grupo. Añade a los enemigos y apunta la iniciativa."
    if action in OWN_STATE_ACTIONS:
        return _own_state(post, campaign, action)
    if encounter is None:
        raise TurnError("No hay ningún combate en marcha.")
    combatants = list(encounter.combatants.select_related("character"))
    groups = activation_groups(combatants)
    by_sides = encounter.by_sides
    if action == "modo":
        wanted = post.get("modo")
        if wanted not in MODES:
            raise TurnError("Elige cómo van los turnos.")
        sides_on, modes = MODES[wanted]
        if wanted == mode_of(encounter):
            return ""
        encounter.by_sides, encounter.side_modes = sides_on, dict(modes)
        encounter.save(update_fields=["by_sides", "side_modes"])
        encounter.combatants.update(acted=False, free_actions_used=0)
        return MODE_TEXT[wanted]
    if action == "modo_bando":
        # One side's way of playing its phase: in block or one by one (by sides).
        key, value = post.get("bando", ""), post.get("valor", "")
        if key not in encounter.side_keys() or value not in (BLOQUE, INDIVIDUAL):
            raise TurnError("Elige un bando y cómo juega su fase.")
        encounter.side_modes = {**(encounter.side_modes or {}), key: value}
        encounter.save(update_fields=["side_modes"])
        return f"{side_label(encounter, key)}: " + ("actúa en bloque." if value == BLOQUE else "actúa uno a uno.")
    if action == "primero":
        # Which side attacks first: the master's choice, or back to the side of the highest initiative ("").
        choice = post.get("bando", "")
        if choice and choice not in encounter.side_keys():
            raise TurnError("Elige qué bando ataca primero.")
        encounter.first_side = choice
        encounter.save(update_fields=["first_side"])
        return first_text(encounter, first_side(encounter, combatants)) + (
            ", por la iniciativa más alta." if not choice else ".")
    if action in SIDE_ACTIONS:
        return _side_action(post, encounter, action)
    if action == "ronda":
        # A new round when the master says so: cooldowns and effects tick, and the first of the order acts (by sides,
        # the side that goes first), unless the master gives the turn to another.
        encounter.round += 1
        encounter.turn_index = 0
        end_round(encounter)
        if not groups:
            encounter.save(update_fields=["turn_index", "round"])
            return f"Ronda {encounter.round}."
        coming = groups[0]
        if by_sides:
            for combatant in combatants:
                combatant.acted = False
            coming = next((group for group in groups if _waiting(group)), groups[0])
        encounter.turn_index, starting = _starting(encounter, combatants, coming) if by_sides else (0, coming)
        encounter.save(update_fields=["turn_index", "round"])
        msg = f"Ronda {encounter.round}. " + (_announce(encounter, coming, True) if by_sides else f"Turno de {group_names(coming)}.")
        return (msg + " " + take_toll(encounter, starting)).strip()
    if action == "siguiente":
        if not combatants:
            raise TurnError("Añade combatientes antes de pasar el turno.")
        if by_sides:
            return _next_by_sides(encounter, combatants, groups)
        # The turn passes to the next of the order; a pair takes one turn, so it passes both.
        current, start = _group_at(groups, min(encounter.turn_index, len(combatants) - 1))
        msg = ""
        if current + 1 >= len(groups):
            encounter.turn_index, coming = 0, groups[0]
            encounter.round += 1
            end_round(encounter)
            msg = f"Ronda {encounter.round}. "
        else:
            encounter.turn_index, coming = start + len(groups[current]), groups[current + 1]
        encounter.save(update_fields=["turn_index", "round"])
        return (msg + f"Turno de {group_names(coming)}. " + take_toll(encounter, coming)).strip()
    if action == "ordenar":
        actor = combatants[min(encounter.turn_index, len(combatants) - 1)] if combatants else None
        combatants.sort(key=lambda c: (c.initiative is None, -(c.initiative or 0), c.display_name))
        combatants = _keep_pairs_together(combatants)
        _renumber(combatants)
        if actor is not None:
            encounter.turn_index = _group_at(activation_groups(combatants), combatants.index(actor))[1]
            encounter.save(update_fields=["turn_index"])
        return "Orden por iniciativa." + (" Cada bando, de la más alta a la más baja." if by_sides else "")
    if action == "terminar":
        encounter.active = False
        encounter.save(update_fields=["active"])
        return f"Combate terminado en la ronda {encounter.round}."
    if action == "anadir":
        initiative = _number(post.get("iniciativa"))
        # How many of a generic NPC: each one lives only in this fight (game rule 25). A person comes in once.
        # The bestiary sends one form for all its cards: how many of each, as «cuantos-<its pk>».
        who = post.get("plantilla") or post.get("personaje")
        how_many = rules.clamp(_number(post.get("cuantos") or post.get(f"cuantos-{who}")) or 1, 1, MAX_AT_ONCE)
        # The side they join (game rule 30); empty: the party for its own, the enemies for anyone else.
        side = post.get("bando", "") if post.get("bando", "") in encounter.side_keys() else ""
        if post.get("plantilla") or post.get("personaje"):
            if post.get("plantilla"):
                character = get_object_or_404(npc_templates_for(campaign).select_related("acts_with"), pk=post["plantilla"])
            else:
                character = get_object_or_404(Character, pk=post["personaje"], campaigns=campaign)
            try:
                if post.get("plantilla"):
                    joined = copy_into_fight(character, campaign, encounter, initiative, how_many)
                else:
                    # Its partner, if it has one in the campaign, comes in right behind it.
                    inside = [c.character_id for c in combatants if c.on_sheet]
                    joined = into_fight(character, campaign, encounter, initiative, how_many,
                                        partner_for(character, campaign, inside))
            except ValueError as error:
                raise TurnError(str(error))
            if side:
                Combatant.objects.filter(pk__in=[c.pk for c in joined]).update(side=side)
            hidden = " Está oculto: los jugadores ven su silueta." if character.hidden else ""
            return joined_text(joined) + (f" Bando: {side_label(encounter, side)}." if side else "") + hidden
        order = max((c.order for c in combatants), default=-1) + 1
        name = post.get("nombre", "").strip()[:100]
        hp = _number(post.get("vida"))
        if not name or hp is None or hp <= 0:
            raise TurnError("Pon nombre y vida al enemigo.")
        Combatant.objects.create(encounter=encounter, name=name, hp=hp, hp_max=hp, order=order, initiative=initiative,
                                 side=side)
        return f"{name} entra en el combate." + (f" Bando: {side_label(encounter, side)}." if side else "")
    combatant = get_object_or_404(Combatant, pk=post.get("combatiente"), encounter=encounter)
    if action == "iniciativa":
        combatant.initiative = _number(post.get("valor"))
        combatant.save(update_fields=["initiative"])
        return ""
    if action in FLASHES:
        # «Pifia» or «Crítico»: every screen that sees the card while it is fresh plays it once.
        combatant.flash, combatant.flash_at = action, timezone.now()
        combatant.save(update_fields=["flash", "flash_at"])
        return FLASHES[action].format(name=combatant.display_name)
    if action == "revelar":
        # A hidden character shows itself (game rule 24): out of the shadow, for everyone.
        if combatant.character is None or not combatant.character.hidden:
            return ""
        Character.objects.filter(pk=combatant.character_id).update(hidden=False)
        return f"{combatant.display_name} se revela: los jugadores ya lo ven."
    if action == "turno":
        # The master gives the turn to whoever they want, whatever the order says (to a pair, both; to a side in block,
        # the whole side). By sides, this is how the table decides on the fly who acts now.
        g, start = _group_at(groups, combatants.index(combatant))
        if by_sides:
            index, starting = _starting(encounter, combatants, groups[g])
        else:
            index, starting = start, groups[g]
        encounter.turn_index = index
        encounter.save(update_fields=["turn_index"])
        side = side_of(combatant)
        msg = f"{phase_text(encounter, side)}." if by_sides and in_block(encounter, side) else f"Turno de {group_names(groups[g])}."
        return (msg + " " + take_toll(encounter, starting)).strip()
    if action == "mover":
        return _move(encounter, combatants, groups, combatant, _number(post.get("antes_de")))
    if action in ("antes", "despues"):
        # One place earlier or later in the order (a pair moves as one; by sides, within its side); whoever has the
        # turn keeps it.
        actor = combatants[min(encounter.turn_index, len(combatants) - 1)]
        g, _ = _group_at(groups, combatants.index(combatant))
        h = g - 1 if action == "antes" else g + 1
        if 0 <= h < len(groups) and (not by_sides or side_of(groups[h][0]) == side_of(groups[g][0])):
            groups[g], groups[h] = groups[h], groups[g]
            combatants = [c for group in groups for c in group]
            _renumber(combatants)
            encounter.turn_index = _group_at(activation_groups(combatants), combatants.index(actor))[1]
            encounter.save(update_fields=["turn_index"])
        return ""
    if action == "lado":
        # The card goes to another side of the table: an NPC who fights with the party, a traitor, a third side... The
        # side chosen; without one (the ⇄ of a table of two), the other side.
        wanted = post.get("bando", "")
        if wanted not in encounter.side_keys():
            wanted = ENEMIGOS if side_of(combatant) == GRUPO else GRUPO
        combatant.side = wanted
        combatant.save(update_fields=["side"])
        if wanted in (GRUPO, ENEMIGOS):
            return f"{combatant.display_name} lucha ahora {'con' if wanted == GRUPO else 'contra'} el grupo."
        return f"{combatant.display_name} lucha ahora en {side_label(encounter, wanted)}."
    if action == "quitar":
        index = combatants.index(combatant)
        combatant.delete()
        if index < encounter.turn_index:
            encounter.turn_index -= 1
        encounter.turn_index = max(0, min(encounter.turn_index, len(combatants) - 2))
        encounter.save(update_fields=["turn_index"])
        return f"{combatant.display_name} sale del combate."
    raise Http404("Acción desconocida.")


@require_POST
@campaign_member
def turns_action(request, campaign):
    action = request.POST.get("accion", "")
    try:
        with transaction.atomic():
            encounter = Encounter.objects.select_for_update().filter(campaign=campaign, active=True).first()
            if action in HP_ACTIONS + STATE_ACTIONS:
                if encounter is None:
                    raise TurnError("No hay ningún combate en marcha.")
                combatant = get_object_or_404(Combatant.objects.select_related("character"),
                                              pk=request.POST.get("combatiente"), encounter=encounter)
                character = combatant.character
                # Players only touch their own characters; the master, everyone.
                if not request.is_master and not (character and not character.is_npc and character.player_id == request.user.pk):
                    master_only(request)
                if action in STATE_ACTIONS:
                    msg = _state(request.POST, combatant, action, campaign)
                else:
                    msg = _touch(request, combatant, action, encounter)
            else:
                master_only(request)
                # By sides, the order follows the sides before and after each of the master's actions.
                if encounter is not None:
                    _settle_sides(encounter)
                msg = _master_action(request, campaign, encounter, action)
                encounter = Encounter.objects.filter(campaign=campaign, active=True).first()
                if encounter is not None:
                    _settle_sides(encounter, restart=action in RESTART_ACTIONS)
    except TurnError as error:
        msg, failed = str(error), True
    else:
        failed = False
    return respond(request, redirect_to=reverse("turns", args=[campaign.pk]), template="partials/turns_list.html",
                   context=turns_context(request, campaign, request.is_master), target="#turnos", msg=msg, error=failed)
