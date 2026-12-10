"""Counters of a campaign: the master's own tracks on every sheet (Cordura, Estrés, Oxígeno for one dive…) or one for
the whole party (a threat clock), each drawn in its own way; and two optional rules that also count: hunger (days
without food) and the weight each character carries.

A counter belongs to the campaign, not to the sheet: a character brought from another campaign keeps its own numbers
and gets this campaign's counters, at their starting value, without touching the other campaign's.
"""
import math
import re
from decimal import Decimal

from django.utils.translation import gettext_noop

# ---- The ways a counter is drawn (Counter.Kind), for the picker: what each is good for ----

KIND_HELP = {
    "numero": gettext_noop("Un número y su máximo: 7 / 10. Para lo que sube y baja mucho."),
    "puntos": gettext_noop("Puntos que se llenan: ●●●○○. Hasta 20; se pulsa un punto para ponerlo ahí."),
    "barra": gettext_noop("Una barra que se vacía o se llena, como la vida."),
    "deslizador": gettext_noop("Un deslizador que se arrastra: rápido de cambiar en mesa."),
    "circular": gettext_noop("Un círculo que se llena, con el número en medio."),
    "reloj": gettext_noop("Un reloj por partes (de 2 a 12): cada parte que se llena acerca algo. Ideal para amenazas."),
    "escala": gettext_noop("Pasos con nombre (Calmado → Inquieto → Aterrado): cada umbral, el nombre de un paso."),
}
MAX_PIPS = 20        # «puntos»: no more than these, or it stops being readable
MAX_SEGMENTS = 12    # «reloj»
MAX_STEPS = 12       # «escala»
LIMIT = 9999         # any counter: from −LIMIT to LIMIT

# ---- Ready-made counters: one click makes one, to change as wanted ----

PRESETS = [
    {"key": "cordura", "name": gettext_noop("Cordura"), "icon": "🧠", "kind": "barra", "scope": "grupo",
     "minimum": 0, "maximum": 10, "start": 10, "color": "#6B46C1",
     "description": gettext_noop("Baja con los horrores que se ven. Se recupera descansando en un lugar seguro."),
     "levels": "≤5: Inquieto: desventaja en pruebas de Sabiduría.\n≤2: Al borde: el máster puede pedir una tirada de locura.\n"
               "0: Quebrado: pierde el control hasta que descanse."},
    {"key": "estres", "name": gettext_noop("Estrés"), "icon": "😰", "kind": "puntos", "scope": "grupo",
     "minimum": 0, "maximum": 6, "start": 0, "color": "#9E2A2B",
     "description": gettext_noop("Sube al forzar la suerte o al sufrir. Al llenarse, un trauma."),
     "levels": "≥4: Tenso: −1 a las pruebas de concentración.\n6: Trauma: el jugador elige uno con el máster y se vacía."},
    {"key": "corrupcion", "name": gettext_noop("Corrupción"), "icon": "🩸", "kind": "circular", "scope": "grupo",
     "minimum": 0, "maximum": 10, "start": 0, "color": "#4A5568",
     "description": gettext_noop("Lo que deja usar magia prohibida o pactar con lo que no se debe."),
     "levels": "≥5: Marcado: algo en su cuerpo lo delata.\n10: Perdido: el personaje pasa al máster."},
    {"key": "moral", "name": gettext_noop("Moral"), "icon": "🛡️", "kind": "deslizador", "scope": "grupo",
     "minimum": 0, "maximum": 10, "start": 5, "color": "#2F855A",
     "description": gettext_noop("El ánimo de cada uno: sube con las victorias y baja con las pérdidas."),
     "levels": "≥8: Exaltado: ventaja en la primera tirada de iniciativa.\n≤2: Desmoralizado: desventaja en salvaciones contra miedo."},
    {"key": "oxigeno", "name": gettext_noop("Oxígeno"), "icon": "🫧", "kind": "puntos", "scope": "grupo",
     "minimum": 0, "maximum": 6, "start": 6, "color": "#2B6CB0",
     "description": gettext_noop("Para un evento bajo el agua o en humo: un punto menos por ronda sin aire."),
     "levels": "≤2: Sin aliento: desventaja en ataques.\n0: Se ahoga: cae a 0 de vida al final de su siguiente turno."},
    {"key": "amenaza", "name": gettext_noop("Reloj de amenaza"), "icon": "⏳", "kind": "reloj", "scope": "compartido",
     "minimum": 0, "maximum": 6, "start": 0, "color": "#B7791F",
     "description": gettext_noop("Uno para todo el grupo: cada fallo, ruido o hora perdida llena una parte. Lleno, pasa."),
     "levels": "≥3: Algo se mueve: patrullas alerta.\n6: Ocurre: llegan los refuerzos, se cierra la puerta…"},
    {"key": "alerta", "name": gettext_noop("Alerta de la guardia"), "icon": "🚨", "kind": "escala", "scope": "compartido",
     "minimum": 0, "maximum": 4, "start": 0, "color": "#9E2A2B",
     "description": gettext_noop("Para un golpe o una infiltración: cuánto sospechan."),
     "levels": "0: Tranquila\n1: Recelosa: dobles rondas.\n2: Buscando: Percepción con ventaja.\n3: Alarma: cierran las salidas.\n"
               "4: Cierre total: todos los guardias acuden."},
    {"key": "suerte", "name": gettext_noop("Suerte"), "icon": "🍀", "kind": "puntos", "scope": "grupo",
     "minimum": 0, "maximum": 3, "start": 3, "color": "#2F855A",
     "description": gettext_noop("Un punto repite una tirada propia. Vuelven todos con un descanso largo."), "levels": "",
     "players_edit": True},
    {"key": "sed", "name": gettext_noop("Sed"), "icon": "💧", "kind": "escala", "scope": "grupo",
     "minimum": 0, "maximum": 3, "start": 0, "color": "#1D6158",
     "description": gettext_noop("Para el desierto: un paso más por cada día sin agua suficiente."),
     "levels": "0: Bebido\n1: Con sed: desventaja en pruebas de Constitución.\n2: Sediento: 1 nivel de Cansancio.\n"
               "3: Deshidratado: 1 nivel de Cansancio más cada día.", "in_combat": False},
    {"key": "reputacion", "name": gettext_noop("Reputación"), "icon": "⭐", "kind": "numero", "scope": "grupo",
     "minimum": -10, "maximum": 10, "start": 0, "color": "#BC6C25",
     "description": gettext_noop("Lo que se dice de cada uno en la ciudad."),
     "levels": "≤-5: Buscado: la guardia le detiene si le ve.\n≥5: Conocido: puertas abiertas y descuentos.",
     "in_combat": False},
    {"key": "favor", "name": gettext_noop("Favor de los dioses"), "icon": "✨", "kind": "circular", "scope": "grupo",
     "minimum": 0, "maximum": 5, "start": 0, "color": "#B83280",
     "description": gettext_noop("Se gana con ofrendas y hazañas; 5 de favor, un milagro."), "levels": "5: Milagro: pídelo al máster.",
     "in_combat": False},
    {"key": "veneno", "name": gettext_noop("Veneno lento"), "icon": "☠️", "kind": "reloj", "scope": "elegidos",
     "minimum": 0, "maximum": 8, "start": 0, "color": "#2F855A",
     "description": gettext_noop("Solo para los envenenados: una parte por hora sin antídoto."),
     "levels": "≥4: Fiebre: desventaja en todo.\n8: Muere si no le curan."},
]
PRESET_BY_KEY = {p["key"]: p for p in PRESETS}

# ---- Thresholds: «≤3: texto», «≥8: texto», «5: texto», «3-5: texto», one per line ----

LEVEL_LINE = re.compile(r"^\s*(≤|<=|≥|>=|=)?\s*(-?\d+)(?:\s*(?:–|—|\.\.|-)\s*(-?\d+))?\s*[:：]\s*(.+?)\s*$")


def parse_levels(text):
    """[(op, a, b, text)]: op "≤", "≥" or "=" (b: the end of a range, for "=")."""
    out = []
    for line in (text or "").splitlines():
        found = LEVEL_LINE.match(line)
        if not found:
            continue
        op, a, b, words = found.groups()
        op = {"<=": "≤", ">=": "≥", None: "="}.get(op, op)
        a = int(a)
        out.append((op, a, int(b) if b is not None else a, words))
    return out


def _meets(op, a, b, value):
    return value <= a if op == "≤" else value >= a if op == "≥" else a <= value <= b


def notes_for(levels, value):
    """The texts of the thresholds `value` is at."""
    return [words for op, a, b, words in parse_levels(levels) if _meets(op, a, b, value)]


def step_names(counter):
    """«escala»: the name of each step from minimum to maximum (its exact threshold's text up to «:» or «.»)."""
    exact = {a: words for op, a, b, words in parse_levels(counter.levels) if op == "=" and a == b}
    names = []
    for n in range(counter.minimum, counter.maximum + 1):
        words = exact.get(n, "")
        names.append(re.split(r"[:.—]", words, 1)[0].strip() if words else str(n))
    return names


# ---- Drawing: what the template needs for each kind ----

def _wedge(i, n, r=1.0):
    """The SVG path of a clock's part i of n (centre 0,0, radius r, starting at the top)."""
    if n == 1:
        return f"M0,{-r} A{r},{r} 0 1,1 0,{r} A{r},{r} 0 1,1 0,{-r} Z"
    a0, a1 = 2 * math.pi * i / n - math.pi / 2, 2 * math.pi * (i + 1) / n - math.pi / 2
    x0, y0, x1, y1 = r * math.cos(a0), r * math.sin(a0), r * math.cos(a1), r * math.sin(a1)
    large = 1 if a1 - a0 > math.pi else 0
    return f"M0,0 L{x0:.4f},{y0:.4f} A{r},{r} 0 {large},1 {x1:.4f},{y1:.4f} Z"


def widget(counter, value):
    """Everything to draw a counter at `value`: {counter, value, min, max, pct, text (for screen readers and as a
    caption), notes (the thresholds it is at), pips / segments / steps by its kind}."""
    lo, hi = counter.minimum, counter.maximum
    value = max(lo, min(hi, value))
    span = max(1, hi - lo)
    pct = round(100 * (value - lo) / span)
    out = {"counter": counter, "kind": counter.kind, "value": value, "min": lo, "max": hi, "pct": pct,
           "notes": notes_for(counter.levels, value), "can_less": value > lo, "can_more": value < hi,
           # A long range (0 to 100) also gets a box to write the number in, not only − and +.
           "big": hi - lo > 12 and counter.kind not in ("puntos", "reloj", "escala")}
    if counter.kind == "puntos":
        out["pips"] = [{"n": n, "on": n <= value} for n in range(lo + 1, hi + 1)]
    elif counter.kind == "reloj":
        parts = max(1, hi - lo)
        out["segments"] = [{"n": lo + i + 1, "d": _wedge(i, parts), "on": lo + i < value} for i in range(parts)]
    elif counter.kind == "escala":
        names = step_names(counter)
        out["steps"] = [{"n": lo + i, "name": name, "on": lo + i == value, "past": lo + i < value} for i, name in enumerate(names)]
        out["step_name"] = names[value - lo]
    if counter.kind == "escala":
        out["text"] = f"{counter.name}: {out['step_name']} ({value - lo + 1} de {hi - lo + 1})"
    elif lo == 0:
        out["text"] = f"{counter.name}: {value} de {hi}"
    else:
        out["text"] = f"{counter.name}: {value} (de {lo} a {hi})"
    return out


def describe(counter, value):
    """A value in words: the name of its step on a scale («Asustado»), else the number."""
    if counter.kind == "escala":
        names = step_names(counter)
        i = value - counter.minimum
        if 0 <= i < len(names):
            return names[i]
    return str(value)


def with_actions(w, sheet=False):
    """The values the buttons of a drawn counter send: on a sheet, its sheet actions («contador_mas:<id>»); elsewhere,
    those of views_table.counter_value («mas»). `pick` goes before the value a pip or a step sets."""
    if sheet:
        pk = w["counter"].pk
        w.update(act_less=f"contador_menos:{pk}", act_more=f"contador_mas:{pk}", act_pick=f"contador_poner:{pk}:",
                 act_set=f"contador_poner:{pk}")
    else:
        w.update(act_less="menos", act_more="mas", act_pick="poner:", act_set="poner")
    return w


# ---- Who has which, and who sees and changes it ----

def is_party_member(character):
    return not character.is_npc or bool(character.in_party)


def applies_to(counter, character):
    """Whether `counter` goes on `character`'s sheet (load `chosen` with prefetch_related where many are asked)."""
    if counter.scope == "compartido":
        return False
    if counter.scope == "todos":
        return True
    if counter.scope == "elegidos":
        return any(c.pk == character.pk for c in counter.chosen.all())
    return is_party_member(character)


def can_see(counter, is_master):
    return is_master or counter.players_see


def can_change(counter, user, is_master, character=None):
    """The master always; a player, if the counter lets players change it, on their own character (a shared one: any
    player of the campaign)."""
    if is_master:
        return True
    if not counter.players_edit:
        return False
    return character is None or character.player_id == user.pk


def values_of(counter):
    """{character_id (None: the shared one): CounterValue}."""
    return {v.character_id: v for v in counter.values.all()}


def sheet_counters(campaign, character, user, is_master):
    """The campaign's active counters on this sheet that the reader may see, drawn: [{…widget, can_change}].
    The hunger counter is not here: it has its own box (hunger_box)."""
    from .models import Counter, CounterValue
    if not character.campaigns.filter(pk=campaign.pk).exists():
        return []  # an NPC template the master opens from here: not one of the campaign's sheets
    counters = (Counter.objects.filter(campaign=campaign, active=True, system="").exclude(scope="compartido")
                .prefetch_related("chosen").order_by("order", "pk"))
    stored = {v.counter_id: v.value for v in CounterValue.objects.filter(character=character, counter__campaign=campaign)}
    out = []
    for counter in counters:
        if not applies_to(counter, character) or not can_see(counter, is_master):
            continue
        out.append(with_actions({**widget(counter, stored.get(counter.pk, counter.start)),
                                 "can_change": can_change(counter, user, is_master, character)}, sheet=True))
    return out


def combat_counters(campaign, characters, is_master, user=None):
    """{character_id: [widget]}: the counters that go on the fight's cards (in_combat), for these characters. With
    `user`, each one says whether they may change it there (`can_change`) and what its buttons send (counter_value)."""
    from .models import Counter, CounterValue
    shown = [c for c in Counter.objects.filter(campaign=campaign, active=True, in_combat=True, system="")
             .exclude(scope="compartido").prefetch_related("chosen").order_by("order", "pk") if can_see(c, is_master)]
    if not shown:
        return {}
    ids = {c.pk for c in characters}
    stored = {(v.counter_id, v.character_id): v.value
              for v in CounterValue.objects.filter(counter__in=shown, character_id__in=ids)}
    out = {}
    for character in characters:
        for counter in shown:
            if applies_to(counter, character):
                w = with_actions(widget(counter, stored.get((counter.pk, character.pk), counter.start)))
                w["can_change"] = user is not None and can_change(counter, user, is_master, character)
                out.setdefault(character.pk, []).append(w)
    return out


def shared_counters(campaign, user, is_master, only_active=True):
    """The campaign's counters for the whole party (a threat clock), drawn."""
    from .models import Counter
    counters = Counter.objects.filter(campaign=campaign, scope="compartido", system="").prefetch_related("values")
    if only_active:
        counters = counters.filter(active=True)
    out = []
    for counter in counters.order_by("order", "pk"):
        if not can_see(counter, is_master):
            continue
        stored = values_of(counter).get(None)
        out.append(with_actions({**widget(counter, stored.value if stored else counter.start),
                                 "can_change": can_change(counter, user, is_master)}))
    return out


def set_value(counter, character, value):
    """Store `value` (kept between the counter's minimum and maximum) for `character` (None: the shared one).
    Returns (before, after)."""
    from .models import CounterValue
    value = max(counter.minimum, min(counter.maximum, value))
    row = CounterValue.objects.filter(counter=counter, character=character).first()
    before = row.value if row else counter.start
    if row is None:
        CounterValue.objects.create(counter=counter, character=character, value=value)
    elif row.value != value:
        row.value = value
        row.save(update_fields=["value"])
    return before, value


def value_for(counter, character):
    from .models import CounterValue
    row = CounterValue.objects.filter(counter=counter, character=character).first()
    return row.value if row else counter.start


def holders(counter, campaign):
    """The sheets a counter goes on (not for a shared one), party first, then by name."""
    from .models import Character
    if counter.scope == "compartido":
        return []
    if counter.scope == "elegidos":
        characters = counter.chosen.filter(campaigns=campaign)
    elif counter.scope == "todos":
        characters = Character.objects.filter(campaigns=campaign)
    else:
        characters = campaign.party
    return sorted(characters.distinct(), key=lambda c: (not is_party_member(c), c.is_npc, c.name.lower()))


# ---- Hunger (optional rule, Campaign.track_hunger): SRD 5.2.1, «Malnutrition» ----
# A day without eating counts; eating resets the count. At the end of the 5th day in a row without food, 1 level of
# Cansancio, and one more at the end of each day after it. Eating less than a ration: CON CD 10 or 1 level (by hand).

HUNGER_DAYS = 5
RATION_WORDS = ("ración", "raciones", "racion")


def hunger_counter(campaign, create=False):
    """The campaign's hunger counter (Counter.system "hambre"): days without food, for each one of the party."""
    from .models import Counter
    counter = Counter.objects.filter(campaign=campaign, system=Counter.SYSTEM_HUNGER).first()
    if counter is None and create:
        counter = Counter.objects.create(
            campaign=campaign, system=Counter.SYSTEM_HUNGER, name="Hambre", icon="🍖", kind="puntos", scope="grupo",
            minimum=0, maximum=30, start=0, color="#B7791F", players_see=True, players_edit=True, in_combat=False,
            description="Días seguidos sin comer.")
    return counter


def rations_row(character):
    """Its rations in the inventory (the catalog's «Raciones»), or None."""
    for row in character.inventory_set.select_related("item"):
        if row.item.name.strip().lower().startswith(RATION_WORDS) and row.quantity > 0:
            return row
    return None


def hunger_box(campaign, character, user, is_master):
    """What the sheet shows of its hunger, when the campaign counts it: days without eating, whether it has eaten
    today, its rations, and what comes."""
    if not campaign.track_hunger or not is_party_member(character):
        return None
    from .models import CounterValue
    counter = hunger_counter(campaign)
    row = CounterValue.objects.filter(counter=counter, character=character).first() if counter else None
    days, ate = (row.value, row.marked) if row else (0, False)
    rations = rations_row(character)
    return {
        "days": days, "ate": ate, "rations": rations.quantity if rations else 0,
        "limit": HUNGER_DAYS, "exhausted": max(0, days - HUNGER_DAYS + 1),
        "pips": [{"n": n, "on": n <= days, "danger": n >= HUNGER_DAYS} for n in range(1, max(HUNGER_DAYS, days) + 1)],
        "left": max(0, HUNGER_DAYS - days),
        "can_change": is_master or character.player_id == user.pk,
    }


def eat(character, campaign, ration=True):
    """It has eaten today: tomorrow it does not count a day without food. With `ration`, one of its rations goes
    (an error if it has none). Returns the message."""
    from .models import CounterValue
    counter = hunger_counter(campaign, create=True)
    if ration:
        row = rations_row(character)
        if row is None:
            raise ValueError(f"{character.name} no tiene raciones.")
        if row.quantity > 1:
            row.quantity -= 1
            row.save(update_fields=["quantity"])
        else:
            row.delete()
    value, _ = CounterValue.objects.get_or_create(counter=counter, character=character, defaults={"value": 0})
    value.marked = True
    value.save(update_fields=["marked"])
    return f"{character.name} ha comido" + (" una ración." if ration else ".")


def pass_day(campaign):
    """The end of a day for the party: who ate starts again from 0; who did not, one day more, and from the 5th a
    level of Cansancio (services.add_condition). Returns the lines to tell."""
    from . import fx
    from .models import CounterValue, Effect
    from .services import add_condition
    counter = hunger_counter(campaign, create=True)
    exhaustion = next((e for e in Effect.objects.conditions(campaign) if fx.kind_for(e.name, e.gif) == "cansancio"), None)
    lines = []
    for character in campaign.party.filter(dead=False).order_by("name"):
        row, _ = CounterValue.objects.get_or_create(counter=counter, character=character, defaults={"value": 0})
        if row.marked:
            row.value, row.marked = 0, False
            row.save(update_fields=["value", "marked"])
            continue
        row.value += 1
        row.save(update_fields=["value"])
        line = f"{character.name}: {row.value} {'día' if row.value == 1 else 'días'} sin comer"
        if row.value >= HUNGER_DAYS and exhaustion is not None:
            state = add_condition(exhaustion, 9999, character=character)
            line += f", {exhaustion.name} {state.value}"
            if state.killed:
                line += " (¡muere!)"
        lines.append(line + ".")
    return lines


# ---- Weight and load (optional rule, Campaign.track_weight): kg, the SRD's lb at half a kilo ----
# Up to STR × 2.5 kg, nothing; up to × 5, «Cargado» (−3 m of speed); up to × 7.5 (its carrying capacity),
# «Muy cargado» (−6 m, and disadvantage on checks, attacks and saves of STR, DEX and CON); past it, it cannot move.

LOAD_STEPS = [
    (Decimal("2.5"), gettext_noop("Sin carga"), 0, ""),
    (Decimal("5"), gettext_noop("Cargado"), 3, gettext_noop("−3 m de velocidad.")),
    (Decimal("7.5"), gettext_noop("Muy cargado"), 6,
     gettext_noop("−6 m de velocidad y desventaja en pruebas, ataques y salvaciones de FUE, DES y CON.")),
]
OVERLOADED = (gettext_noop("Sobrecargado"), gettext_noop("No puede moverse: suelta algo o que alguien le ayude."))


def item_weight(item):
    """Its own weight in kg, or its template's; None when nobody has weighed it."""
    if item.weight is not None:
        return item.weight
    template = item.template if item.template_id else None
    return template.weight if template is not None else None


def load_of(character):
    """What it carries and how that slows it: {kg, capacity, pct, marks (where each step ends, in %), level, name,
    effect, speed, unweighed (names of things without a weight)}."""
    rows = character.inventory_set.select_related("item__template")
    kg, unweighed, things = Decimal("0"), [], 0
    for row in rows:
        weight = item_weight(row.item)
        things += row.quantity
        if weight is None:
            unweighed.append(row.item.name)
            continue
        kg += weight * row.quantity
    strength = Decimal(max(1, character.strength))
    capacity = strength * LOAD_STEPS[-1][0]
    name, effect, penalty = OVERLOADED[0], OVERLOADED[1], None
    level = len(LOAD_STEPS)
    for i, (factor, step_name, step_penalty, step_effect) in enumerate(LOAD_STEPS):
        if kg <= strength * factor:
            name, effect, penalty, level = step_name, step_effect, step_penalty, i
            break
    speed = character.speed
    return {
        "kg": kg.quantize(Decimal("0.1")), "capacity": capacity.quantize(Decimal("0.1")), "things": things,
        "pct": min(100, round(100 * kg / capacity)) if capacity else 100,
        "marks": [round(100 * factor / LOAD_STEPS[-1][0]) for factor, *_ in LOAD_STEPS[:-1]],
        "level": level, "name": name, "effect": effect,
        "speed": None if penalty is None else max(0, speed - penalty), "penalty": penalty,
        "unweighed": unweighed,
    }
