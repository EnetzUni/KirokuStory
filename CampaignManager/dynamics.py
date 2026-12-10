"""A unique skill (game rule 17), or any ability told as a boss's gimmick, by its parts, to be shown as a card
(partials/unique_skill_card.html), written from a form by its parts (forms.UniqueSkillForm) and drawn from a bank of
gimmicks (data/gimmicks.json, the «Banco de gimmicks»).

The text stays one field; this reads its shape. A boss's or named enemy's skill is its dynamic, its gimmick: the thing
that makes its fight unlike any other, and that the table can run by hand, without the web. It is written so:

    Rompe una regla: eliges a quién atacas.
    Lo que le das al rey se lo das a su ejército.
    · Mientras tenga soldados a 10 m o menos, el daño que recibe se reparte…
    · Herida del rey: si un soldado cae por un golpe dirigido al rey, …
    1 vez por fase.
    · En mesa: una ficha junto a cada soldado a 10 m; el daño se divide entre las fichas + 1.
    · Contra: separarlo de su ejército. …

The first line is the rule of the game it breaks (shown crossed out). Lines without a bullet are its summary (before
the steps) or its small print (after them: uses, recharge). Each «· » or «- » line is one step of how it works (what
comes before a short «label:» is its label). «En mesa:» is how to run it by hand (tokens, a die as a counter, a card);
«Contra:», how the party beats it. A skill written in one paragraph, as most of the party's are, is all summary. Chips
say at a glance how it is used: passive, reaction, uses, recharge, duration.
"""
import json
import re
from functools import lru_cache
from pathlib import Path

RULE = re.compile(r"^rompe una regla\s*:\s*(.+)$", re.IGNORECASE)
COUNTER = re.compile(r"^contra\s*:\s*(.+)$", re.IGNORECASE)
TABLE = re.compile(r"^en (?:la )?mesa\s*:\s*(.+)$", re.IGNORECASE)
BULLET = re.compile(r"^[·•\-–*]\s+")
# «Torso: 800 PV», «Humo de los bajos: nube…», «Viento («rápido como el viento»): …»: a short label before a colon.
LABEL = re.compile(r"^([^:.]{2,40}?)\s*:\s+(.+)$")

# How it is used. Each one at most once, in this order. The action opens a line (or follows «Activación:») and ends
# in a comma or a stop: «Reacción, 2 por ronda», «1 acción. Hace…», not «Orden real: …».
_ACTION = re.compile(r"(?:^|\n|activación:\s*)[·\-\s]*(reacción|orden|acción adicional|\d+ acci(?:ón|ones))(?=[,.;])",
                     re.IGNORECASE)
_USES = re.compile(r"\b(\d+ (?:usos?|vez|veces)|\d+ por (?:ronda|combate|fase(?: enemiga)?|activación|PJ y combate))\b",
                   re.IGNORECASE)
_RECHARGE = re.compile(r"se recarga con un descanso (largo|corto)", re.IGNORECASE)
_LASTS = re.compile(r"\bdura (\d+ rondas?)\b", re.IGNORECASE)
# «… Pasiva.», «Pasiva, durante todo el combate»: a sentence of its own (not «si es pasiva, se apaga»).
_PASSIVE = re.compile(r"(?:^|[.;\n]\s*)Pasiva\b")

def _chips(text):
    chips = []
    if _PASSIVE.search(text):
        chips.append("Pasiva")
    action = _ACTION.search(text)
    if action:
        chips.append(action[1][0].upper() + action[1][1:].lower())
    uses = _USES.search(text)
    if uses:
        chips.append(uses[1])
    lasts = _LASTS.search(text)
    if lasts:
        chips.append(f"Dura {lasts[1]}")
    recharge = _RECHARGE.search(text)
    if recharge:
        chips.append(f"Descanso {recharge[1].lower()}")
    return chips


def _capital(text):
    """«separarlo de su ejército» → «Separarlo de su ejército»: it stands alone on the card."""
    return text[:1].upper() + text[1:]


def _split(text):
    """The raw parts of a text, as written (for the card, and back into the form's fields)."""
    rule = counter = table = ""
    summary, steps, notes = [], [], []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        bullet = BULLET.match(line)
        if bullet:
            line = line[bullet.end():].strip()
        found_rule, found_counter, found_table = RULE.match(line), COUNTER.match(line), TABLE.match(line)
        if found_rule and not rule:
            rule = found_rule[1].strip().rstrip(".")
        elif found_counter and not counter:
            counter = found_counter[1].strip()
        elif found_table and not table:
            table = found_table[1].strip()
        elif bullet:
            labelled = LABEL.match(line)
            steps.append({"label": labelled[1], "text": labelled[2]} if labelled else {"label": "", "text": line})
        elif steps:
            notes.append(line)
        else:
            summary.append(line)
    return rule, summary, steps, notes, table, counter


def skill_parts(text):
    """The parts of a skill's text: {rule, summary, steps [{label, text}], notes, table, counter, chips, shaped}.
    `shaped` says it is told as a dynamic (it breaks a rule, or says how to run it or how to beat it)."""
    rule, summary, steps, notes, table, counter = _split(text)
    return {"rule": _capital(rule), "summary": summary, "steps": steps, "notes": notes, "table": _capital(table),
            "counter": _capital(counter), "chips": _chips(text or ""), "shaped": bool(rule or counter or table)}


def is_dynamic(text):
    return skill_parts(text)["shaped"]


def _lines(value):
    return [line.strip() for line in (value or "").splitlines() if line.strip()]


def compose(rule="", summary="", steps="", notes="", table="", counter=""):
    """One text from the form's parts (each a string; `steps` one per line): the shape skill_parts reads."""
    rule = (rule or "").strip().rstrip(".")
    if rule.lower().startswith("rompe una regla"):
        rule = rule.split(":", 1)[-1].strip()
    out = [f"Rompe una regla: {rule}."] if rule else []
    out += _lines(summary)
    out += [f"· {BULLET.sub('', line)}" for line in _lines(steps)]
    out += _lines(notes)
    for prefix, pattern, value in (("En mesa", TABLE, table), ("Contra", COUNTER, counter)):
        value = " ".join(_lines(value))
        found = pattern.match(value)
        if found:  # written with its own «Contra:» in front
            value = found[1]
        if value:
            out.append(f"· {prefix}: {value}")
    return "\n".join(out)


def skill_fields(text):
    """A text back into the form's parts, to edit it: {rule, description, steps, notes, table, counter}."""
    rule, summary, steps, notes, table, counter = _split(text)
    return {"rule": rule, "description": "\n".join(summary),
            "steps": "\n".join(f"{s['label']}: {s['text']}" if s["label"] else s["text"] for s in steps),
            "notes": "\n".join(notes), "table": table, "counter": counter}


# ---- The bank of gimmicks (data/gimmicks.json): ideas to start from, by kind ----

BANK_FILE = Path(__file__).resolve().parent / "data" / "gimmicks.json"


@lru_cache(maxsize=1)
def bank():
    """[{key, name, kind, rule, summary, steps [..], table, counter, text}] in the file's order."""
    data = json.loads(BANK_FILE.read_text(encoding="utf-8"))
    entries = []
    for entry in data["gimmicks"]:
        entry = dict(entry)
        entry["text"] = compose(entry.get("rule", ""), entry.get("summary", ""), "\n".join(entry.get("steps", [])),
                                entry.get("notes", ""), entry.get("table", ""), entry.get("counter", ""))
        entries.append(entry)
    return entries


def bank_kinds():
    """The bank by kind, in the order the kinds first appear: [(kind, [entries])]."""
    kinds = {}
    for entry in bank():
        kinds.setdefault(entry["kind"], []).append(entry)
    return list(kinds.items())


def bank_for_form():
    """What the form's picker needs to fill its fields (mesa.js, [data-banco-gimmicks])."""
    return [{"key": e["key"], "kind": e["kind"], "name": e["name"], "rule": e.get("rule", ""),
             "description": e.get("summary", ""), "steps": "\n".join(e.get("steps", [])), "notes": e.get("notes", ""),
             "table": e.get("table", ""), "counter": e.get("counter", "")} for e in bank()]


def is_named_enemy(character):
    """A boss or named enemy: an NPC neither in the party nor friendly to it. Its
    unique skill is a dynamic, and the master is told what it still lacks to make its fight unique."""
    return character.is_npc and not character.in_party and not character.friendly
