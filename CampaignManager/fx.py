"""The GIFs over a fighter's picture (game rule 31): one per kind of state, and the master's «Pifia» and «Crítico».

Each is one or two animated GIFs of static/fx/, made by «python manage.py gifs_estados». A GIF has no soft
transparency, so each layer is drawn over black or over white and blended with the picture in the browser: over
black with `screen` (what glows: fire, ice, sparks, stars) and over white with `multiply` (what stains: blood,
poison, ropes, stone). The picture's own changes (it trembles, it greys, it fades) stay in mesa.css (.fx-*).

A state's GIF: the one its `Effect.gif` names, or else the one its name asks for («Quemado», «Sangrando»…); a master's
own state (Effect.campaign) chooses any of the library.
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
}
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
    ("petrific", "petrificado"),
]


def kind_for(name, gif=""):
    """The library's key for a state: its own GIF, or the one its name asks for ("" when none fits: Cansancio)."""
    if gif in LIBRARY:
        return gif
    low = (name or "").lower()
    return next((kind for word, kind in NAME_WORDS if word in low), "")


def layers(key):
    """The layers of a state or of a flash, for the template: [{"src", "blend"}], bottom first."""
    found = LIBRARY[key][1] if key in LIBRARY else FLASHES.get(key, [])
    return [{"src": static(f"fx/{name}.gif"), "blend": blend} for name, blend in found]


def choices():
    """The library for the master's picker of their own states: [(key, label, layers)]."""
    return [(key, label, layers(key)) for key, (label, _) in LIBRARY.items()]


def all_files():
    """Every GIF the library needs: (file, blend), once each."""
    seen = {}
    for _, parts in LIBRARY.values():
        seen.update(dict(parts))
    for parts in FLASHES.values():
        seen.update(dict(parts))
    return list(seen.items())
