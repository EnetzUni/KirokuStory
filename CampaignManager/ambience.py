"""The table's ambience: the campaign's backdrop, blurred behind every page, and the weather at the table with its
effects on the game, as a reminder at the top of every page.

The master sets both from «Ajustes de la mesa» (views_table.py) to set the scene the party is in. The backdrops are
pictures of our own (static/fondos/*.svg: landscapes, cultures, places and cities drawn in a few shapes; blurred, they
read as the colour and light of the place), or any picture the master uploads. The weathers say what the rules make of
them (SRD 5.2.1, «Environmental Effects»; what is ours is marked as a suggestion), and how the page draws them.
"""
from django.templatetags.static import static
from django.utils.translation import gettext_noop

# ---- Backdrops ----

GROUPS = [
    ("bioma", gettext_noop("Biomas")),
    ("cultura", gettext_noop("Culturas")),
    ("lugar", gettext_noop("Lugares")),
    ("ciudad", gettext_noop("Ciudades")),
]

BACKDROPS = [
    # Biomas
    ("bosque", "bioma", gettext_noop("Bosque")),
    ("selva", "bioma", gettext_noop("Selva")),
    ("pradera", "bioma", gettext_noop("Pradera")),
    ("montana", "bioma", gettext_noop("Montaña")),
    ("desierto", "bioma", gettext_noop("Desierto")),
    ("tundra", "bioma", gettext_noop("Tundra nevada")),
    ("pantano", "bioma", gettext_noop("Pantano")),
    ("costa", "bioma", gettext_noop("Costa y mar")),
    ("volcan", "bioma", gettext_noop("Volcán")),
    ("cueva", "bioma", gettext_noop("Cueva")),
    ("noche", "bioma", gettext_noop("Noche estrellada")),
    # Culturas
    ("japon", "cultura", gettext_noop("Japón feudal")),
    ("nordica", "cultura", gettext_noop("Tierras nórdicas")),
    ("sultanato", "cultura", gettext_noop("Sultanato del desierto")),
    ("elfica", "cultura", gettext_noop("Bosque élfico")),
    ("enana", "cultura", gettext_noop("Salones enanos")),
    ("imperial", "cultura", gettext_noop("Imperio de mármol")),
    # Lugares
    ("taberna", "lugar", gettext_noop("Taberna")),
    ("mazmorra", "lugar", gettext_noop("Mazmorra")),
    ("templo", "lugar", gettext_noop("Templo")),
    ("biblioteca", "lugar", gettext_noop("Biblioteca")),
    ("trono", "lugar", gettext_noop("Sala del trono")),
    ("batalla", "lugar", gettext_noop("Campo de batalla")),
    ("ruinas", "lugar", gettext_noop("Ruinas")),
    ("cementerio", "lugar", gettext_noop("Cementerio")),
    # Ciudades
    ("puerto", "ciudad", gettext_noop("Ciudad portuaria")),
    ("capital", "ciudad", gettext_noop("Capital amurallada")),
    ("aldea", "ciudad", gettext_noop("Aldea")),
    ("callejones", "ciudad", gettext_noop("Callejones de noche")),
]
BACKDROP_KEYS = {key for key, _, _ in BACKDROPS}

# How much of the backdrop shows through the page's own colour, 1 (a hint) to 3 (plain to see): the share of the page's
# colour over it (the rest is the picture). Never so little that the text on the page loses its contrast.
STRENGTHS = [(1, gettext_noop("Suave")), (2, gettext_noop("Media")), (3, gettext_noop("Intensa"))]


def backdrop_file(key):
    return static(f"fondos/{key}.svg")


def backdrop_groups():
    """[(group label, [{key, name, url}])] for the picker."""
    by_group = {group: [] for group, _ in GROUPS}
    for key, group, name in BACKDROPS:
        by_group[group].append({"key": key, "name": name, "url": backdrop_file(key)})
    return [(label, by_group[group]) for group, label in GROUPS]


def backdrop_of(campaign):
    """The picture behind the campaign's pages: the master's own, or a preset's; "" for none."""
    if campaign is None:
        return ""
    if campaign.backdrop_image:
        url = campaign.backdrop_image.split("#", 1)[0]  # its framing is for portraits, not for a backdrop
        # It goes into a CSS url(''): no character of it may end that string.
        return url.translate({ord(c): f"%{ord(c):02X}" for c in "'\"()\\ "})
    if campaign.backdrop in BACKDROP_KEYS:
        return backdrop_file(campaign.backdrop)
    return ""


def backdrop_name(campaign):
    if campaign.backdrop_image:
        return gettext_noop("Imagen propia")
    return next((name for key, _, name in BACKDROPS if key == campaign.backdrop), "")


# ---- Weather ----
# Each: key, name, icon, `fx` (how the page draws it: static/css/mesa.css «.clima-*»; "" none) and its effects on the
# game. The SRD's ones as the SRD says; «(sugerencia)» marks one of ours, for the master to take or leave.

WEATHERS = [
    {"key": "despejado", "name": gettext_noop("Despejado"), "icon": "☀️", "fx": "",
     "effects": [gettext_noop("Sin efectos en el juego: buen día para viajar.")]},
    {"key": "nublado", "name": gettext_noop("Nublado"), "icon": "☁️", "fx": "nublado",
     "effects": [gettext_noop("De noche, sin luna ni estrellas: oscuridad fuera de la luz que llevéis.")]},
    {"key": "niebla", "name": gettext_noop("Niebla"), "icon": "🌫️", "fx": "niebla",
     "effects": [gettext_noop("Zona ligeramente oscurecida: desventaja en Percepción que dependa de la vista."),
                 gettext_noop("Niebla espesa: muy oscurecida más allá de 9 m (como cegado para ver lo que hay allí)."),
                 gettext_noop("Un viento fuerte la disipa.")]},
    {"key": "lluvia", "name": gettext_noop("Lluvia"), "icon": "🌧️", "fx": "lluvia",
     "effects": [gettext_noop("Ligeramente oscurecido: desventaja en Percepción que dependa de la vista."),
                 gettext_noop("Lluvia fuerte: desventaja también en Percepción que dependa del oído."),
                 gettext_noop("Apaga las llamas al aire libre: antorchas, hogueras sin cubrir."),
                 gettext_noop("Barro: el suelo blando es terreno difícil (sugerencia).")]},
    {"key": "tormenta", "name": gettext_noop("Tormenta"), "icon": "⛈️", "fx": "tormenta",
     "effects": [gettext_noop("Lluvia fuerte: desventaja en Percepción que dependa de la vista o del oído; apaga las llamas al aire libre."),
                 gettext_noop("Viento fuerte: desventaja en ataques con armas a distancia."),
                 gettext_noop("Truenos: tapan los ruidos; ventaja en Sigilo para no ser oído (sugerencia)."),
                 gettext_noop("Rayos: al empezar cada ronda, 1d20; con 20 cae uno en lo más alto o en quien lleve metal en alto: "
                              "DES CD 13, 4d10 de rayo, mitad si supera (sugerencia).")]},
    {"key": "viento", "name": gettext_noop("Viento fuerte"), "icon": "💨", "fx": "viento",
     "effects": [gettext_noop("Desventaja en ataques con armas a distancia."),
                 gettext_noop("Apaga las llamas al aire libre y disipa la niebla."),
                 gettext_noop("Quien vuela sin magia aterriza al final de su turno o cae.")]},
    {"key": "nieve", "name": gettext_noop("Nieve"), "icon": "❄️", "fx": "nieve",
     "effects": [gettext_noop("Ligeramente oscurecido: desventaja en Percepción que dependa de la vista."),
                 gettext_noop("Nieve profunda: terreno difícil."),
                 gettext_noop("Hielo resbaladizo: terreno difícil; al pisarlo por primera vez en un turno, "
                              "DES (Acrobacias) CD 10 o cae derribado.")]},
    {"key": "ventisca", "name": gettext_noop("Ventisca"), "icon": "🌨️", "fx": "ventisca",
     "effects": [gettext_noop("Muy oscurecido más allá de 9 m."),
                 gettext_noop("Frío extremo: CON CD 10 al final de cada hora o 1 nivel de Cansancio; "
                              "sin tirada con ropa de abrigo o resistencia al frío."),
                 gettext_noop("Viento fuerte: desventaja con armas a distancia; apaga las llamas."),
                 gettext_noop("Nieve profunda: terreno difícil.")]},
    {"key": "granizo", "name": gettext_noop("Granizo"), "icon": "🧊", "fx": "granizo",
     "effects": [gettext_noop("Desventaja en Percepción que dependa del oído."),
                 gettext_noop("A la intemperie, 1d4 de daño contundente cada minuto (sugerencia)."),
                 gettext_noop("Bajo techo o escudo en alto: a salvo.")]},
    {"key": "calor", "name": gettext_noop("Calor extremo"), "icon": "🔥", "fx": "calor",
     "effects": [gettext_noop("Sin agua potable: CON CD 5 al final de cada hora (+1 por cada hora más) o 1 nivel de Cansancio."),
                 gettext_noop("Desventaja en esa salvación con armadura media o pesada o con ropa de abrigo."),
                 gettext_noop("Resistencia o inmunidad al fuego: sin tirada.")]},
    {"key": "frio", "name": gettext_noop("Frío extremo"), "icon": "🥶", "fx": "frio",
     "effects": [gettext_noop("CON CD 10 al final de cada hora o 1 nivel de Cansancio."),
                 gettext_noop("Con ropa de abrigo, o resistencia o inmunidad al frío: sin tirada."),
                 gettext_noop("Agua helada: CON CD 10 cada minuto dentro o 1 nivel de Cansancio.")]},
    {"key": "arena", "name": gettext_noop("Tormenta de arena"), "icon": "🏜️", "fx": "arena",
     "effects": [gettext_noop("Muy oscurecido más allá de 3 m (sugerencia)."),
                 gettext_noop("Viento fuerte: desventaja con armas a distancia; apaga las llamas."),
                 gettext_noop("Sin cubrirse la cara, al final de cada hora: CON CD 10 o cegado hasta limpiarse los ojos (sugerencia).")]},
    {"key": "ceniza", "name": gettext_noop("Lluvia de ceniza"), "icon": "🌋", "fx": "ceniza",
     "effects": [gettext_noop("Ligeramente oscurecido: desventaja en Percepción que dependa de la vista."),
                 gettext_noop("Aire espeso: CON CD 12 al final de cada hora sin taparse la boca o 1 nivel de Cansancio (sugerencia).")]},
    {"key": "noche", "name": gettext_noop("Noche cerrada"), "icon": "🌑", "fx": "noche",
     "effects": [gettext_noop("Oscuridad fuera de la luz que llevéis: sin visión en la oscuridad, como cegado para ver lo que hay allí."),
                 gettext_noop("Con luna: luz tenue, ligeramente oscurecido (desventaja en Percepción que dependa de la vista).")]},
]
WEATHER_BY_KEY = {w["key"]: w for w in WEATHERS}


def weather_of(campaign):
    """The weather at the table when the master has the reminder on, with the master's note; None otherwise."""
    if campaign is None or not campaign.weather_aid:
        return None
    weather = WEATHER_BY_KEY.get(campaign.weather) or WEATHER_BY_KEY["despejado"]
    return {**weather, "note": campaign.weather_note, "draw": campaign.weather_fx and weather["fx"]}


# ---- The strip at the top of every page of the campaign ----

def strip(campaign, user, is_master):
    """What the strip under the header shows: the weather (when its reminder is on), the party's own counters (a
    threat clock) and, for the master, the quick switches of the table. None when there is nothing to show."""
    from . import counters
    weather = weather_of(campaign)
    shared = counters.shared_counters(campaign, user, is_master)
    if not (weather or shared or is_master):
        return None
    return {"weather": weather, "shared": shared, "weathers": WEATHERS if is_master else [],
            "hunger": campaign.track_hunger, "weight": campaign.track_weight, "aid": campaign.weather_aid}
