"""Logic shared by several screens (home, menu badges, turns)."""
import re

from django.db.models import F, Max, OuterRef, Q, Subquery

from . import fx, rules
from .models import ActiveEffect, Character, CharacterAbility, Combatant, Encounter, Post, Scene


def scenes_awaiting(user, campaign, is_master):
    """Open scenes where it is the reader's turn to write: the last message they
    can see is not theirs. Masters see every open scene; players, the ones with
    one of their characters. Two queries, whatever the number of scenes."""
    visible = Post.objects.visible_for(user, campaign)
    last_id = visible.filter(scene=OuterRef("pk")).order_by("-created_at", "-id").values("id")[:1]
    scenes = Scene.objects.filter(campaign=campaign, is_open=True).annotate(last_post_id=Subquery(last_id))
    if not is_master:
        scenes = scenes.filter(participants__player=user).distinct()
    scenes = [scene for scene in scenes if scene.last_post_id]
    posts = Post.objects.select_related("author", "as_character").in_bulk([scene.last_post_id for scene in scenes])
    return [(scene, posts[scene.last_post_id]) for scene in scenes if posts[scene.last_post_id].author_id != user.pk]


def active_encounter(campaign):
    return Encounter.objects.filter(campaign=campaign, active=True).first()


def current_combatant(encounter):
    if encounter is None:
        return None
    combatants = list(encounter.combatants.select_related("character"))
    if not combatants:
        return None
    return combatants[min(encounter.turn_index, len(combatants) - 1)]


def end_round(encounter):
    """When a round closes: 1 round less of cooldown for the abilities and of
    duration for the active effects of everyone in the fight (characters, and
    enemies without a sheet or instances of a generic NPC, whose states are their own).
    Effects that reach 0 are removed (spec 5.6). An instance never touches its sheet.
    By sides (Aegis), everyone can act again and has its free actions back."""
    on_sheet = encounter.combatants.filter(character__isnull=False, hp_max__isnull=True)
    character_ids = list(on_sheet.values_list("character_id", flat=True))
    CharacterAbility.objects.filter(character_id__in=character_ids, cooldown_left__gt=0).update(cooldown_left=F("cooldown_left") - 1)
    effects = ActiveEffect.objects.filter(Q(character_id__in=character_ids) | Q(combatant__encounter=encounter))
    effects.update(remaining_turns=F("remaining_turns") - 1)
    effects.filter(remaining_turns__lte=0).delete()
    encounter.combatants.update(acted=False, free_actions_used=0)


def add_condition(effect, rounds, character=None, combatant=None, value=None):
    """Put a state on a character (or on an enemy without a sheet) for some rounds, with an intensity if it has one
    (Sangrado 3). A state it already suffers is not doubled: it lasts the longer of the two, and keeps the stronger.
    Cansancio is the exception: it adds up, its intensity being levels (1 if none is given), and at level 6 its sufferer
    dies (see exhaust). The row comes back with `killed` True if that happened."""
    owner = {"character": character} if character is not None else {"combatant": combatant}
    row = ActiveEffect.objects.filter(effect=effect, **owner).first()
    levels = fx.kind_for(effect.name, effect.gif) in fx.LEVELS
    if levels:
        value = min((row.value or 1 if row else 0) + (value or 1), fx.EXHAUSTION_DEATH)
    if row is None:
        row = ActiveEffect.objects.create(effect=effect, remaining_turns=rounds, value=value, **owner)
    else:
        fields = []
        if rounds > row.remaining_turns:
            row.remaining_turns = rounds
            fields.append("remaining_turns")
        if value and (levels or (row.value or 0) < value):
            row.value = value
            fields.append("value")
        if fields:
            row.save(update_fields=fields)
    row.killed = levels and value >= fx.EXHAUSTION_DEATH and exhaust(character, combatant)
    return row


def condition_text(name, effect, row, rounds, value=None):
    """What to tell after a state is put: «Orco: Quemado 2 durante 3 rondas.»; Cansancio, its level now, and death at 6."""
    if fx.kind_for(effect.name, effect.gif) not in fx.LEVELS:
        strength = f" {value}" if value else ""
        return f"{name}: {effect.name}{strength} durante {rounds} {'ronda' if rounds == 1 else 'rondas'}."
    if row.value >= fx.EXHAUSTION_DEATH:
        return (f"{name}: {effect.name} nivel {row.value}. ¡Muere de agotamiento!" if row.killed
                else f"{name}: {effect.name} nivel {row.value}.")
    return f"{name}: {effect.name} nivel {row.value} de {fx.EXHAUSTION_DEATH - 1}."


def exhaust(character=None, combatant=None):
    """Cansancio 6: a person dies; a generic NPC (it never dies, game rule 25) and an enemy without a sheet are out of
    the fight at 0 hit points. Whether it changed anything."""
    if character is not None:
        if character.dead:
            return False
        if character.generic:
            character.temp_hp = 0
            character.save(update_fields=["temp_hp"])
        else:
            character.dead = True
            character.save(update_fields=["dead"])
        return True
    if combatant is None or not combatant.hp:
        return False
    combatant.hp = 0
    combatant.save(update_fields=["hp"])
    return True


def magic_drained(character):
    """Whether the character suffers a state that takes its magic away (Drenado mágico): it cannot use magic."""
    rows = ActiveEffect.objects.filter(character=character).select_related("effect")
    return any(fx.kind_for(row.effect.name, row.effect.gif) == "drenado" for row in rows)


# ---- Pairs that act at once (Shayne and Aurox) ----

def acts_together(a, b):
    """Whether two characters take one activation: one of them acts with the other's template (or
    with the other itself, when it is the template)."""
    if a is None or b is None or a.pk == b.pk:
        return False
    return a.acts_with_id == (b.template_id or b.pk) or b.acts_with_id == (a.template_id or a.pk)


def activation_groups(combatants):
    """The fight's order in turns: one combatant each, or two partners side by side in the order
    (a pair of the bestiary acts at once, as if it were one)."""
    groups, i = [], 0
    while i < len(combatants):
        size = 2 if i + 1 < len(combatants) and acts_together(combatants[i].character, combatants[i + 1].character) else 1
        groups.append(combatants[i:i + size])
        i += size
    return groups


def group_names(group):
    return " y ".join(c.display_name for c in group)


def partner_for(character, campaign, inside=()):
    """Who comes into a fight with this character: its partner template, or a copy of it, from the
    campaign and not in the fight yet. None if it has no partner (or none is free)."""
    if character is None or not character.acts_with_id:
        return None
    found = Character.objects.filter(campaigns=campaign).exclude(pk__in=inside).exclude(pk=character.pk)
    if character.template_id is None:
        return found.filter(pk=character.acts_with_id).first()
    return found.filter(template_id=character.acts_with_id).order_by("pk").first()


def restore(character):
    """A generic NPC comes into every fight whole (game rule 25): all its hit points, AP and magic points, the uses of
    its abilities back and no cooldowns, no states, and nothing left of a knockdown."""
    character.temp_hp, character.temp_ap = character.hp, character.max_ap
    character.magic_points = character.magic_points_max
    character.dead, character.knocked_down_in = False, None
    character.save(update_fields=["temp_hp", "temp_ap", "magic_points", "dead", "knocked_down_in"])
    CharacterAbility.objects.filter(character=character, max_uses__isnull=False).update(uses_left=F("max_uses"))
    CharacterAbility.objects.filter(character=character).update(cooldown_left=0)
    ActiveEffect.objects.filter(character=character).delete()


# ---- Into a fight: persons themselves, generic NPCs as many times as wanted (game rule 25) ----

MAX_AT_ONCE = 20  # how many of a generic NPC the master brings into a fight at once


def instance_name(encounter, character, taken=()):
    """The name of one more of a generic NPC in a fight: «Bandido 3», after the highest number among the fighters
    already there, its instances and any other so called (a copy «Bandido 1» with a sheet of its own). An instance of
    a copy goes by its template's name. `taken`: names given in this same go, not saved yet."""
    base = character.template.name if character.template_id else character.name
    pattern = re.compile(rf"^{re.escape(base)} (\d+)$")
    names = [c.display_name for c in encounter.combatants.select_related("character")] + list(taken)
    numbers = [int(m.group(1)) for m in map(pattern.match, names) if m]
    return f"{base} {max(numbers, default=0) + 1}"[:100]


def instance(encounter, character, order, initiative=None, taken=()):
    """One of a generic NPC in this fight, whole (its sheet's maximum hit points and AP), not saved yet. It lives only
    in the fight: its sheet is not copied nor touched."""
    return Combatant(encounter=encounter, character=character, name=instance_name(encounter, character, taken),
                     hp=character.hp, hp_max=character.hp, ap=character.max_ap, order=order, initiative=initiative)


def _joining(character, encounter, inside):
    """Whether a character can come into the fight: a generic NPC always (one more instance); anyone else, if it is
    not in it yet (a person is only itself)."""
    return character.generic or character.pk not in inside


def into_fight(character, campaign, encounter, initiative=None, how_many=1, partner=None):
    """`character` comes into the fight, last in the order, with `partner` right behind it (a pair that acts at once),
    `how_many` times if it is a generic NPC (each a new instance, whole: game rule 25). A person or a player character
    comes in itself, once; an NPC joins the campaign if it was not in it (a general template). Returns the combatants
    that came in (ValueError: someone already in the fight)."""
    order = (encounter.combatants.aggregate(m=Max("order"))["m"] or 0) + 1 if encounter.combatants.exists() else 0
    inside = set(encounter.combatants.filter(character__isnull=False, hp_max__isnull=True)
                 .values_list("character_id", flat=True))
    if not _joining(character, encounter, inside):
        raise ValueError(f"{character.name} ya está en el combate.")
    group = [character] + ([partner] if partner is not None and _joining(partner, encounter, inside) else [])
    times = rules.clamp(how_many, 1, MAX_AT_ONCE) if character.generic else 1
    for one in group:
        if one.generic:
            if one.pk not in inside:  # not one already fighting on its own sheet (a copy from before instances)
                restore(one)  # its sheet is whole again too: every fight finds a generic NPC whole
        elif one.is_npc and not one.campaigns.filter(pk=campaign.pk).exists():
            one.campaigns.add(campaign)  # a person of the general bestiary is now in this campaign
    joined, taken = [], []
    for _ in range(times):
        for one in group:
            if not one.generic and (one.pk in inside or any(c.character_id == one.pk for c in joined)):
                continue  # a person comes once, even with several of its generic partner
            if one.generic:
                fighter = instance(encounter, one, order, initiative, taken)
                taken.append(fighter.name)
            else:
                fighter = Combatant(encounter=encounter, character=one, order=order, initiative=initiative)
            fighter.save()
            joined.append(fighter)
            order += 1
    return joined


def copy_into_fight(template, campaign, encounter, initiative=None, how_many=1):
    """An NPC template comes into the fight: as many instances of it as asked if it is generic, or (a person of its
    own) itself; a template that acts with another brings its partner right behind it. Nothing is copied. Returns the
    combatants that came in (ValueError: a person already in the fight)."""
    partner = template.acts_with
    if partner is None or not partner.is_npc_template or partner.pk == template.pk:
        partner = None
    return into_fight(template, campaign, encounter, initiative, how_many, partner)


# ---- What the players know of a character (game rule 24): oculto, desconocido, conocido ----

KNOWLEDGE = {
    "oculto": "Oculto: no saben cómo es ni lo que hace",
    "desconocido": "Desconocido: saben cómo es, pero no sus armas, ataques ni habilidades",
    "conocido": "Conocido: saben cómo es y todo lo que hace",
}


def knowledge_of(character):
    """What the players know of it: hidden (a silhouette and «???»), its looks only, or everything. The party's
    characters (the players', and an NPC in the party) are known, unless the master hides one."""
    if character.hidden:
        return "oculto"
    if character.known or not character.is_npc or character.in_party:
        return "conocido"
    return "desconocido"


def reader_knows(character, user, is_master):
    """What one reader knows of it: the master and its own player, everything; anyone else, what the players know."""
    if is_master or (character.player_id and character.player_id == user.pk):
        return "conocido"
    return knowledge_of(character)


def set_knowledge(character, level):
    """The master says what the players know of it. Returns what to tell ("" if nothing changed)."""
    from .silueta import silhouette_of
    if level not in KNOWLEDGE or level == knowledge_of(character):
        return ""
    if level == "desconocido" and (not character.is_npc or character.in_party):
        return ""  # the party is always known: hidden, or not
    hidden, known = level == "oculto", level == "conocido"
    fields = [name for name, value in (("hidden", hidden), ("known", known)) if getattr(character, name) != value]
    character.hidden, character.known = hidden, known
    character.save(update_fields=fields)
    if hidden:  # its silhouette, ready for when it shows up in a fight
        silhouette_of(character)
    name = character.name
    return {"oculto": f"{name} queda oculto a los jugadores: no saben cómo es ni lo que hace.",
            "desconocido": f"Los jugadores ven a {name}, pero no saben sus armas ni sus habilidades.",
            "conocido": f"Los jugadores ya conocen a {name}: sus armas, ataques y habilidades."}[level]
