"""Find the pages of the world that are the same page twice in a campaign, and keep one: the bigger one keeps all the
lore of the smaller, which goes.

    python manage.py fusionar_paginas                 # only says what it would do
    python manage.py fusionar_paginas --aplicar       # does it
    python manage.py fusionar_paginas --campana 4     # only in one campaign (by id or by name)

Two pages are the same when their titles are, without capitals, accents or spaces at the ends. Which one goes (the
«smaller» of the pair): the one with less text (summary, body and secret); with as much, the one in fewer groups (fewer
pages above it); then the one with fewer pages inside it; and last, the newer one. The one that stays gets:
- the summary, body and secret of the other, after its own (a text it already holds is not repeated);
- its picture and its map point, if it has none; revealed, if either was;
- every page inside the other, its sheets, the members of its faction, and the adventures, cards, scenes and rumours
  that pointed to it. Links [[Title]] go by the title, which both share, so they keep working.
"""
import unicodedata

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from CampaignManager.models import Campaign, Page

TEXTS = ("summary", "body", "secret")


def title_key(title):
    text = unicodedata.normalize("NFKD", (title or "").strip().lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def depth(page):
    """How many groups (pages) it is inside."""
    count, seen, node = 0, set(), page.parent
    while node is not None and node.pk not in seen:
        seen.add(node.pk)
        count, node = count + 1, node.parent
    return count


def size(page):
    return sum(len((getattr(page, name) or "").strip()) for name in TEXTS)


def smaller_first(pages):
    """The pages of a duplicate, the one that goes first: less text, in fewer groups, fewer pages inside, newer."""
    return sorted(pages, key=lambda p: (size(p), depth(p), p.children.count(), -p.pk))


def merge_text(keep, extra):
    keep, extra = (keep or "").strip(), (extra or "").strip()
    if not extra or extra in keep:
        return keep
    return f"{keep}\n\n{extra}" if keep else extra


def merge(keep, gone):
    """Everything of `gone` into `keep`; then `gone` is deleted. Returns what changed, in words."""
    said = []
    for name in TEXTS:
        merged = merge_text(getattr(keep, name), getattr(gone, name))
        if merged != (getattr(keep, name) or "").strip():
            setattr(keep, name, merged)
            said.append(name)
    if not keep.image and gone.image:
        keep.image = gone.image
        said.append("imagen")
    keep.revealed = keep.revealed or gone.revealed
    location = gone.location if not keep.location_id and gone.location_id else None
    # Its pages inside: into the one that stays (never the one that stays into itself).
    if keep.parent_id == gone.pk:
        keep.parent = gone.parent
    moved = gone.children.exclude(pk=keep.pk).update(parent=keep)
    if moved:
        said.append(f"{moved} páginas dentro")
    keep.sheets.add(*gone.sheets.all())
    gone.members.update(faction=keep)
    gone.quests_given.update(giver=keep)
    gone.board_cards.update(page=keep)
    gone.scenes.update(location=keep)
    gone.rumours_told.update(source_page=keep)
    gone.rumours_heard.update(place=keep)
    gone.delete()
    if location is not None:  # a one-to-one: free once the other page is gone
        keep.location = location
        said.append("punto del mapa")
    keep.save()
    return said


class Command(BaseCommand):
    help = ("Busca páginas del mundo repetidas (mismo título en una campaña) y deja una: la mayor se queda con todo el "
            "lore de la menor, que se borra. Sin --aplicar solo dice lo que haría.")

    def add_arguments(self, parser):
        parser.add_argument("--campana", help="Id o nombre de la campaña (por defecto, todas)")
        parser.add_argument("--aplicar", action="store_true", help="Fusiona de verdad (sin esto, solo lo cuenta)")

    def handle(self, *args, **options):
        campaigns = Campaign.objects.all()
        key = options.get("campana")
        if key:
            campaigns = campaigns.filter(pk=int(key)) if str(key).isdigit() else campaigns.filter(name=key)
            if not campaigns.exists():
                raise CommandError(f"No existe la campaña «{key}».")
        found = 0
        with transaction.atomic():
            for campaign in campaigns:
                groups = {}
                for page in Page.objects.filter(campaign=campaign).select_related("parent", "location"):
                    groups.setdefault(title_key(page.title), []).append(page)
                for pages in groups.values():
                    if len(pages) < 2:
                        continue
                    ordered = smaller_first(pages)
                    keep = ordered[-1]
                    for gone in ordered[:-1]:
                        found += 1
                        line = (f"{campaign.name}: «{gone.title}» (#{gone.pk}, {size(gone)} letras) → «{keep.title}» "
                                f"(#{keep.pk}, {size(keep)} letras)")
                        if options["aplicar"]:
                            said = merge(keep, gone)
                            line += f": fusionada{' (' + ', '.join(said) + ')' if said else ''}."
                        self.stdout.write(line)
        if not found:
            self.stdout.write("No hay páginas repetidas.")
        elif not options["aplicar"]:
            self.stdout.write(f"{found} {'página repetida' if found == 1 else 'páginas repetidas'}. Usa --aplicar para fusionarlas.")
