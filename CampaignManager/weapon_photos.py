"""Photos of the house weapons: the pictures of the master's «Imágenes de armas», in data/armas_imagenes/.

The rest of the catalog has icons of game-icons.net (catalog_images.py); the house weapons have these photos instead.
`give_weapon_photos()` uploads each one to the image store as it is (once: the same bytes are never uploaded again) and
gives it to:

- the house weapon of that name (PHOTOS: «Katana», «Sable occidental»…);
- its variants (equipment.split_weapon_variants) and the master's pieces named after it, of its same category: «Katana de
  general», «Arco largo · Ironfist», «Lanza de caballería»; not a «Lanza arcana», a spell that flies 40 m;
- the names in ALIASES («Odachi» is a nodachi, «Yari» a spear…).

Only where the picture is still a game-icons.net icon or none: a picture a master chose stays. Copies that show the icon
get the photo too. The unique weapons get theirs from `cargar_armas_unicas` (their own, or their base weapon's).

    python manage.py fotos_armas
"""
from pathlib import Path

from django.db import transaction

from . import rules
from .catalog_images import name_key

FOLDER = Path(__file__).resolve().parent / "data" / "armas_imagenes"
ICON_PREFIX = "https://game-icons.net/"

# The house weapon → its file in data/armas_imagenes (without «.jpg»).
PHOTOS = {
    "Nodachi": "nodachi", "Katana": "katana", "Wakizashi": "wakizashi", "Kusarikama": "kusarikama", "Kanabo": "kanabo",
    "Espadón": "espadon", "Espada larga": "espada_larga", "Espada corta": "espada_corta", "Daga": "daga",
    "Sable europeo": "sable_europeo", "Sable occidental": "sable_europeo", "Ropera": "ropera", "Lanza": "lanza",
    "Guja": "guja", "Gran mazo": "gran_mazo", "Mazo pequeño": "mazo_pequeno", "Mangual": "mangual",
    "Hacha a dos manos": "hacha_a_dos_manos", "Hachuela": "hachuela", "Escudo ligero": "escudo_ligero",
    "Escudo de vanguardia": "escudo_de_vanguardia", "Comically big ahh sword": "comically_big_ahh_sword",
    "Arco largo": "arco_largo", "Arco corto": "arco_corto", "Ballesta": "ballesta", "Revólver": "revolver",
    "Escopeta": "escopeta", "Rifle": "rifle", "Cute plota bombs": "cute_plota_bombs", "Bomba": "bomba",
    "Powerfull Spark ahh bomb": "powerfull_spark_ahh_bomb",
}
# The unique weapons' own pictures (the rest show their base weapon's): cargar_armas_unicas names them by file.
UNIQUE_PHOTOS = ["espada_del_infinito", "hoja_vil", "hoja_de_dragoor", "tsubame_no_nodachi", "gemalida"]
# Other names of a house weapon, in the bestiary and the masters' pieces.
ALIASES = {
    "Odachi": "Nodachi", "Claymore": "Espadón", "Yari": "Lanza", "Yumi": "Arco largo", "Yumi corto": "Arco corto",
    "Dos wakizashi": "Wakizashi", "Dos hachuelas": "Hachuela", "Dos revólveres": "Revólver", "Dagas gemelas": "Daga",
    "Golpe de escudo ligero": "Escudo ligero", "Golpe de escudo de vanguardia": "Escudo de vanguardia",
    "Powerful Spark bomb": "Powerfull Spark ahh bomb",
}
_BASES = {name_key(name): name for name in PHOTOS} | {name_key(alias): base for alias, base in ALIASES.items()}


def photo_path(stem):
    return FOLDER / f"{stem}.jpg"


def base_for(name, category=""):
    """The house weapon whose photo a weapon of this name shows: by its exact name (or an alias), or by the start of its
    name if it is of the same category as that weapon (the longest match wins). None if none."""
    key = name_key(name)
    if key in _BASES:
        return _BASES[key]
    best, best_len = None, 0
    for known, base in _BASES.items():
        if (key.startswith(known + " ") and len(known) > best_len
                and (not category or rules.weapon_category_for(base) == category)):
            best, best_len = base, len(known)
    return best


class Uploader:
    """Uploads each photo the first time it is needed and remembers its URL."""

    def __init__(self):
        self.urls = {}

    def url(self, stem):
        if stem not in self.urls:
            from almacen.servicios import guardar_archivo
            path = photo_path(stem)
            self.urls[stem] = guardar_archivo(path).url if path.is_file() else ""
        return self.urls[stem]


def is_automatic(url):
    """No picture, or the catalog's icon: not one a master chose."""
    return not url or url.startswith(ICON_PREFIX)


@transaction.atomic
def give_weapon_photos(uploader=None):
    """Gives the photos to the house weapons, their variants and their aliases (see the module's text). Returns
    (templates, copies) that got one."""
    from .models import Item, Weapon
    uploader = uploader or Uploader()
    templates = copies = 0
    weapons = Weapon.objects.filter(item__template__isnull=True).select_related("item")
    for weapon in weapons:
        item = weapon.item
        if not is_automatic(item.image):
            continue
        base = base_for(item.name, weapon.category)
        url = uploader.url(PHOTOS[base]) if base else ""
        if not url:
            continue
        item.image = url
        item.save(update_fields=["image"])
        templates += 1
        copies += Item.objects.filter(template=item, image__startswith=ICON_PREFIX).update(image=url)
    return templates, copies
