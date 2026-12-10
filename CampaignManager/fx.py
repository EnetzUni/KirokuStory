"""The GIFs over a fighter's picture (game rule 31): one per kind of state, and the master's «Pifia» and «Crítico».

Each is one or two animated GIFs of static/fx/, made by «python manage.py gifs_estados». A GIF has no soft
transparency, so each layer is drawn over black or over white and blended with the picture in the browser: over
black with `screen` (what glows: fire, ice, sparks, stars) and over white with `multiply` (what stains: blood,
poison, ropes, stone). The picture's own changes (it trembles, it greys, it fades) stay in mesa.css (.fx-*).

A state's GIF: the one its `Effect.gif` names, or else the one its name asks for («Quemado», «Sangrando»…); a master's
own state (Effect.campaign) chooses any of the library.

Cansancio has levels (its ActiveEffect.value): one GIF for each, with a sweat drop for each level (1 to 5; at 6 the
character dies, see services.add_condition).
"""
from django.templatetags.static import static
from django.utils.translation import gettext_noop

# key: (what it looks like, for the master's picker; its layers: (file in static/fx/, blend), bottom first)
LIBRARY = {
    "sangrado": (gettext_noop("Sangre que gotea"), [("sangrado", "multiply")]),
    "quemado": (gettext_noop("Llamas"), [("quemado", "screen")]),
    "helado": (gettext_noop("Hielo y nieve"), [("helado-tinte", "multiply"), ("helado", "screen")]),
    "envenenado": (gettext_noop("Veneno morado"), [("veneno-tinte", "multiply"), ("veneno", "screen")]),
    "paralizado": (gettext_noop("Convulsiones"), [("paralizado", "screen")]),
    "aturdido": (gettext_noop("Aureola de estrellas"), [("aturdido", "screen")]),
    "confundido": (gettext_noop("Estrellas e interrogaciones"), [("confundido", "screen")]),
    "electrificado": (gettext_noop("Rayos"), [("electrificado", "screen")]),
    "cegado": (gettext_noop("Venda en los ojos"), [("cegado", "multiply")]),
    "aterrado": (gettext_noop("Sombras de miedo"), [("aterrado", "multiply")]),
    "atado": (gettext_noop("Cuerdas"), [("atado", "multiply")]),
    "suspendido": (gettext_noop("Hilos que lo alzan"), [("suspendido", "screen")]),
    "hechizado": (gettext_noop("Corazones"), [("hechizado", "screen")]),
    "dormido": (gettext_noop("Zetas de sueño"), [("dormido", "screen")]),
    "invisible": (gettext_noop("Espejismo"), [("invisible", "screen")]),
    "petrificado": (gettext_noop("Piedra agrietada"), [("petrificado", "multiply")]),
    "ralentizado": (gettext_noop("Relojes de arena y tiempo espeso"), [("ralentizado", "screen")]),
    "drenado": (gettext_noop("Magia que se escapa"), [("drenado", "screen")]),
    "cansancio": (gettext_noop("Gotas de sudor (una por nivel)"), [("cansancio", "screen")]),
}
# States with levels: their layer `name` is drawn once for each, as `name-1` … `name-5`.
LEVELS = {"cansancio": 5}
# Cansancio kills at this level (game rule: «Morirás si tu nivel de cansancio es 6»).
EXHAUSTION_DEATH = 6
# Not states: the master's two buttons on a card.
FLASHES = {"pifia": [("sudor", "screen")], "critico": [("critico", "screen")]}

# The GIF a state asks for by the words of its name: the catalog's and the master's («Quemado», «Sangrando»…).
NAME_WORDS = [
    ("sangr", "sangrado"), ("quem", "quemado"), ("ardiend", "quemado"), ("fuego", "quemado"), ("llama", "quemado"),
    ("congel", "helado"), ("helad", "helado"), ("hielo", "helado"), ("escarcha", "helado"),
    ("envenen", "envenenado"), ("veneno", "envenenado"), ("tóxic", "envenenado"), ("toxic", "envenenado"),
    ("electr", "electrificado"), ("rayo", "electrificado"), ("confund", "confundido"), ("aturd", "aturdido"),
    ("paraliz", "paralizado"), ("cegad", "cegado"), ("ciego", "cegado"), ("aterr", "aterrado"), ("asust", "aterrado"),
    ("atad", "atado"), ("apresad", "atado"), ("agarrad", "atado"), ("suspend", "suspendido"), ("hechiz", "hechizado"),
    ("encant", "hechizado"), ("inconscien", "dormido"), ("dormid", "dormido"), ("invisib", "invisible"),
    ("petrific", "petrificado"), ("ralentiz", "ralentizado"), ("lentitud", "ralentizado"), ("drenad", "drenado"),
    ("drenaje", "drenado"), ("cansa", "cansancio"), ("agotad", "cansancio"), ("agotamiento", "cansancio"),
]


# The little picture of a state on a fight card and in its list to put one on (combat_card.html): by the words of its
# name first (Agarrado and Atado share a GIF, not a picture), then by its GIF. A state with neither shows its initial.
ICON_WORDS = [
    ("agarr", "✊"), ("apresad", "⛓️"), ("atad", "🪢"), ("asust", "😨"), ("aterr", "😱"), ("derrib", "⤵️"),
    ("ensordec", "🙉"), ("incapacit", "🚫"), ("inconscien", "💤"), ("congel", "🧊"),
]
ICONS = {
    "sangrado": "🩸", "quemado": "🔥", "helado": "❄️", "envenenado": "☠️", "paralizado": "⏸️", "aturdido": "💫",
    "confundido": "🌀", "electrificado": "⚡", "cegado": "🙈", "aterrado": "😱", "atado": "🪢", "suspendido": "🧵",
    "hechizado": "💘", "dormido": "💤", "invisible": "👻", "petrificado": "🗿", "ralentizado": "🐌", "drenado": "🪫",
    "cansancio": "😓",
}


def icon_for(name, kind=""):
    """The picture of a state («🔥» for Quemado), or "" when nothing fits (Ensordecido has its own; a master's state
    without a GIF, none)."""
    low = (name or "").lower()
    return next((icon for word, icon in ICON_WORDS if word in low), ICONS.get(kind, ""))


def kind_for(name, gif=""):
    """The library's key for a state: its own GIF, or the one its name asks for ("" when none fits: Ensordecido)."""
    if gif in LIBRARY:
        return gif
    low = (name or "").lower()
    return next((kind for word, kind in NAME_WORDS if word in low), "")


def level_of(key, value):
    """The GIF level of a state with levels (Cansancio 3: 3 drops), from 1 to its last; None for any other state."""
    top = LEVELS.get(key)
    return None if top is None else min(max(value or 1, 1), top)


def layers(key, value=None):
    """The layers of a state or of a flash, for the template: [{"src", "blend"}], bottom first. `value`: the state's
    level, for one that has levels (Cansancio)."""
    found = LIBRARY[key][1] if key in LIBRARY else FLASHES.get(key, [])
    level = level_of(key, value)
    suffix = f"-{level}" if level else ""
    return [{"src": static(f"fx/{name}{suffix}.gif"), "blend": blend} for name, blend in found]


def choices():
    """The library for the master's picker of their own states: [(key, label, layers)]."""
    return [(key, label, layers(key)) for key, (label, _) in LIBRARY.items()]


def all_files():
    """Every GIF the library needs: (file, blend), once each."""
    seen = {}
    for key, (_, parts) in LIBRARY.items():
        if key in LEVELS:
            parts = [(f"{name}-{n}", blend) for name, blend in parts for n in range(1, LEVELS[key] + 1)]
        seen.update(dict(parts))
    for parts in FLASHES.values():
        seen.update(dict(parts))
    return list(seen.items())
