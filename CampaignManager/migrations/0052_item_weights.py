"""Weights for the catalog's pieces (Item.weight, in kg), for the campaigns that count the load: the SRD's weights at
half a kilo the pound by name, and for the campaigns' own weapons and armor a guess by the words of their name. Natural
attacks and hides (a bite, claws, a bear's pelt) weigh nothing that is carried: they stay without a weight. Only the
templates get one; their copies weigh as them. Pieces that already have a weight are left as they are."""
import unicodedata
from decimal import Decimal

from django.db import migrations

BY_NAME = {
    # Weapons
    "alfanje": 1.5, "arco largo": 1, "arco corto": 1, "ballesta": 2.5, "bomba": .5, "daga": .5, "dardo": .1,
    "escopeta": 3.5, "revolver": 1.5, "rifle": 4, "escudo de vanguardia": 3, "escudo ligero": 2, "espada corta": 1,
    "espada larga": 1.5, "espadon": 3, "gran mazo": 5, "guja": 3, "hacha a dos manos": 3.5, "hachuela": 1, "kanabo": 5,
    "katana": 1.5, "kusarikama": 1.5, "lanza": 1.5, "mangual": 1, "mazo pequeno": 1, "naginata": 3, "nodachi": 2.5,
    "ropera": 1, "sable occidental": 1.5, "wakizashi": 1, "comically big ahh sword": 12, "cute plota bombs": .5,
    "powerfull spark ahh bomb": 1,
    # Gear
    "abrojos": 1, "aceite": .5, "agua bendita": .5, "aljaba": .5, "antitoxina": 0, "antorcha": .5, "ariete portatil": 17.5,
    "barril": 35, "bolas de metal": 1, "bolsa": .5, "bolsa de contencion": 7.5, "bolsa de trucos de canela": .5,
    "botella de cristal": 1, "cadena": 5, "campana": 0, "canalizador arcano": 1, "canalizador druidico": .5,
    "cantimplora": 2.5, "catalejo": .5, "cerradura": .5, "cesta": 1, "cofre": 12.5, "cordel": 0, "cubo": 1, "cuerda": 2.5,
    "disfraz": 1.5, "escalera": 12.5, "espejo": .25, "esposas": 3, "estuche para mapas o pergaminos": .5,
    "estuche para virotes de ballesta": .5, "frasco": .5, "fuego de alquimista": .5, "garfio de escalada": 2,
    "herramientas de ladron": .5, "herramientas de ebanista": 2.5, "herramientas de manitas": 5, "jarro": 2, "libro": 2.5,
    "linterna de ojo de buey": 1, "linterna sorda": 1, "lupa": 0, "lampara": .5, "manta": 1.5, "mapa": 0, "martillo": 1.5,
    "mochila": 2.5, "municion": .5, "olla de hierro": 5, "pala": 2.5, "palanqueta": 2.5, "papel": 0,
    "paquete de artista": 19.5, "paquete de diplomatico": 18, "paquete de erudito": 5.5, "paquete de explorador": 27.5,
    "paquete de explorador de mazmorras": 27.5, "paquete de ladron": 21, "paquete de sacerdote": 14.5, "perfume": 0,
    "pergamino": 0, "pergamino de conjuro": 0, "petate": 3.5, "pieza de cobre (pc)": .01, "pieza de electro (pe)": .01,
    "pieza de oro (po)": .01, "pieza de plata (pp)": .01, "pieza de platino (ppt)": .01, "pitones": .25, "pluma": 0,
    "pocion de curacion": .25, "polipasto": 2.5, "puntas de hierro": .25, "raciones": 1, "red": 1.5,
    "ropas de calidad": 3, "ropas de viaje": 2, "muda de ropas comunes": 1.5, "saco": .25, "saquito de componentes": 1,
    "silbato de supervivencia": 0, "simbolo sagrado": .5, "tienda": 10, "tinta": 0, "trampa para cazar": 12.5,
    "tunica": 2, "vara": 3.5, "vela": 0, "veneno basico": 0, "vial": 0, "yesquero": .5, "acido": .5,
    "utiles de escalada": 6, "utiles de sanador": 1.5, "cartuchos de escopeta": .5, "virote": .5, "chaqueton largo": 2,
    "cuchillo pequeno": .25, "libro de las sombras": 1.5, "diario de hayate": .5, "diario del viajero": .5,
    "capucha de parca": .5,
}

# Not carried: attacks of a body, spells and hides.
NATURAL = ("mordisco", "mordisquito", "garra", "zarpazo", "aranazo", "picotazo", "puno", "punos", "embestida", "golpe",
           "agarrar", "lanzar roca", "proyectil", "rayo", "chispazo", "tormenta", "toque", "corte a carne", "patadas",
           "hebras", "aguijon", "disparo certero", "pincho profundo", "cable latigo", "tajo cruzado", "pelaje", "piel de oso",
           "carne", "escamas de roca", "pellejo")
# A guess by the words of a weapon's or armor's name: the first that fits.
WORDS = [
    ("escudo", 3), ("gran mazo", 5), ("kanabo", 5), ("claymore", 3), ("espadon", 3), ("odachi", 2.5), ("nodachi", 2.5),
    ("hacha a dos", 3.5), ("hacha", 1), ("hachuela", 1), ("katana", 1.5), ("tachi", 1.5), ("wakizashi", 1), ("tanto", .5),
    ("dagas", 1), ("daga", .5), ("kunai", .5), ("shuriken", .25), ("cuchillo", .5), ("navaja", .25), ("ropera", 1),
    ("sable", 1.5), ("espadas", 3), ("espada", 1.5), ("hojas", 3), ("hoja", 1.5), ("lanza", 1.5), ("yari", 1.5),
    ("naginata", 3), ("guja", 3), ("arco", 1), ("yumi", 1), ("ballesta", 2.5), ("cerbatana", .5), ("bumeran", .5),
    ("revolveres", 3), ("revolver", 1.5), ("pistola", 1.5), ("gun", 1.5), ("rifle", 4), ("escopeta", 3.5), ("canon", 8),
    ("martillo", 2.5), ("mazo", 2.5), ("maza", 2), ("mangual", 1), ("porra", 1), ("garrote", 1), ("baston", 2),
    ("baculo", 2), ("vara", 2), ("guantelete", 1), ("kusari", 1.5), ("latigo", 1.5), ("gunbai", 1.5), ("bomba", .5),
    ("bombs", .5), ("anillo", 0), ("gemalida", 1.5), ("gema", 0), ("bate", 1), ("dragon", 1.5), ("escarcha", 1.5),
    ("huesos", 1.5), ("legado", 1.5), ("trazadora", 1.5), ("hendidor", 1.5), ("hierro", 1.5), ("espina", 1.5),
    ("onikiri", 3),
    # Armor
    ("placas", 32.5), ("pesada", 32.5), ("titan", 35), ("o-yoroi", 25), ("yoroi", 25), ("do-maru", 15), ("cota", 27.5),
    ("coraza", 10), ("media", 10), ("ligera", 5), ("cuero", 5), ("armadura", 15), ("chaleco", 3), ("chaqueta", 3),
    ("capa", 1.5), ("abrigo", 3), ("habito", 10), ("traje", 2), ("vendas", 2),
]


def plain(text):
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c)).replace("ō", "o").strip()


def guess(item):
    name = plain(item.name.split(" · ")[0])
    if name in BY_NAME:
        return BY_NAME[name]
    if not (hasattr(item, "weapon") or hasattr(item, "armor")):
        return None
    if any(word in name for word in NATURAL):
        return None
    return next((weight for word, weight in WORDS if word in name), None)


def weigh(apps, schema_editor):
    Item = apps.get_model("CampaignManager", "Item")
    for item in Item.objects.filter(template__isnull=True, weight__isnull=True):
        weight = guess(item)
        if weight is not None:
            item.weight = Decimal(str(weight))
            item.save(update_fields=["weight"])


class Migration(migrations.Migration):
    dependencies = [("CampaignManager", "0051_ambience_counters_and_chronicles")]
    operations = [migrations.RunPython(weigh, migrations.RunPython.noop)]
