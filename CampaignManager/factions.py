"""Factions in «Personajes» and «Turnos» (game rule 29).

An NPC's faction is a page of the world of the category «Facción» (Character.faction). The lists of NPCs and NPC
templates go by faction, each faction with someone in it by title; without one (or with another campaign's), a friendly
person goes to «Conocidos» and anyone else, a generic NPC or an enemy, to «Sin facción».
"""
from django.utils.translation import gettext_noop

from .models import Page

KNOWN, NO_FACTION = "conocidos", "sin-faccion"
GROUP_TITLES = {KNOWN: gettext_noop("Conocidos"), NO_FACTION: gettext_noop("Sin facción")}


def campaign_factions(campaign):
    """The campaign's factions, {pk: Page}, by title."""
    return {page.pk: page for page in Page.objects.filter(campaign=campaign, category=Page.Category.FACCION).order_by("title")}


def faction_group(character, factions):
    if character.faction_id in factions:
        return f"faccion-{character.faction_id}"
    return KNOWN if character.friendly and character.unique_person else NO_FACTION


def by_faction(rows, factions, character_of=lambda row: row):
    """The rows in groups: each faction with someone in it, by title; then «Conocidos» and «Sin facción»."""
    grouped = {}
    for row in rows:
        grouped.setdefault(faction_group(character_of(row), factions), []).append(row)
    groups = [{"key": f"faccion-{pk}", "title": page.title, "page": page, "rows": grouped[f"faccion-{pk}"]}
              for pk, page in factions.items() if f"faccion-{pk}" in grouped]
    groups += [{"key": key, "title": GROUP_TITLES[key], "page": None, "rows": grouped[key]}
               for key in (KNOWN, NO_FACTION) if key in grouped]
    return groups
