"""Reglas: the SRD catalog pages (from E3).

Every page needs a logged-in user. Campaigns and characters only show what the
reader may see: their own campaigns and `visible_characters()`.
"""
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from .models import Character, CharacterClass, Inventory, Notification, Item, Race, Spell, Subclass, Subrace, Weapon
from .permissions import shown_pieces, user_campaigns, visible_characters


@login_required
def index(request):
    return render(request, "index.html")


def without_bespoke(user, queryset, own_field=None):
    """What was written by hand for one character (a race, lineage, class or subclass «Otra…», an item) is not shown to
    players: it would give away an NPC. Masters see it all; a player, also what their own characters have
    (`own_field`: the Character field that points to it), so the links of their sheet still lead somewhere."""
    if user.dm_campaigns.exists():
        return queryset
    shown = Q(bespoke=False)
    if own_field:
        shown |= Q(pk__in=Character.objects.filter(player=user).values(own_field))
    return queryset.filter(shown)


# Notices (notifications.py): opening one marks it read and goes where it points; or all of them read at once.

@login_required
def notification_open(request, pk):
    notice = get_object_or_404(Notification, pk=pk, recipient=request.user)
    if not notice.read:
        notice.read = True
        notice.save(update_fields=["read"])
    safe = notice.url and url_has_allowed_host_and_scheme(notice.url, allowed_hosts={request.get_host()})
    return redirect(notice.url if safe else "start")


@login_required
@require_POST
def notifications_read(request):
    Notification.objects.filter(recipient=request.user, read=False).update(read=True)
    back = request.POST.get("next", "")
    return redirect(back if url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}) else "start")


class HideBespokeMixin:
    """The catalog lists and pages without what was made by hand for one character (without_bespoke)."""
    own_field = None

    def get_queryset(self):
        return without_bespoke(self.request.user, super().get_queryset(), self.own_field)


class CampaignPiecesMixin:
    """A piece a master made in a campaign (game rule 27) is only for those who play or direct that campaign."""

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset.filter(Q(campaign__isnull=True) | Q(campaign__in=user_campaigns(self.request.user)))


class CatalogDetailView(LoginRequiredMixin, DetailView):
    """Detail page that lists the characters linked to the object, filtered to the visible ones."""
    character_filter = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.character_filter:
            context["characters"] = visible_characters(self.request.user).filter(
                **{self.character_filter: self.object}).order_by("name")
        return context


# Campaigns

class CampaignListView(LoginRequiredMixin, ListView):
    context_object_name = "campaigns"
    template_name = "campaign_list.html"

    def get_queryset(self):
        return user_campaigns(self.request.user).order_by("name")


class CampaignDetailView(CatalogDetailView):
    context_object_name = "campaign"
    template_name = "campaign_detail.html"
    character_filter = "campaigns"

    def get_queryset(self):
        return user_campaigns(self.request.user).prefetch_related("masters", "players")


# Characters

class CharacterListView(LoginRequiredMixin, ListView):
    context_object_name = "characters"
    template_name = "character_list.html"

    def get_queryset(self):
        return visible_characters(self.request.user).select_related(
            "race", "subrace", "char_class", "subclass", "player").order_by("name")


class CharacterDetailView(LoginRequiredMixin, DetailView):
    context_object_name = "character"
    template_name = "character_detail.html"

    def get_queryset(self):
        return visible_characters(self.request.user).select_related("race", "subrace", "char_class", "subclass", "player", "template")

    def get_context_data(self, **kwargs):
        # The weapons the character carries, with to hit and damage worked out for them.
        context = super().get_context_data(**kwargs)
        character = self.object
        visible = visible_characters(self.request.user)
        context["weapons"] = [
            {
                "weapon": weapon,
                "to_hit": f"{weapon.to_hit_bonus(character):+d}",
                "attacks": [(attack, attack.damage_text(character)) for attack in weapon.attacks.prefetch_related("dice")],
            }
            for weapon in Weapon.objects.filter(item__inventory__character=character).select_related("item")
        ]
        context["campaigns"] = character.campaigns.filter(pk__in=user_campaigns(self.request.user))
        context["copies"] = visible.filter(template=character).order_by("name") if character.is_npc_template else []
        context["template_visible"] = bool(character.template_id) and visible.filter(pk=character.template_id).exists()
        return context


# Races

class RaceListView(LoginRequiredMixin, HideBespokeMixin, ListView):
    queryset = Race.objects.order_by("name")
    own_field = "race"
    context_object_name = "races"
    template_name = "race_list.html"


class RaceDetailView(HideBespokeMixin, CatalogDetailView):
    model = Race
    context_object_name = "race"
    template_name = "race_detail.html"
    character_filter = "race"
    own_field = "race"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["subraces"] = without_bespoke(self.request.user, self.object.subraces.order_by("name"), "subrace")
        return context


# Subraces

class SubraceListView(LoginRequiredMixin, HideBespokeMixin, ListView):
    queryset = Subrace.objects.select_related("race").order_by("race__name", "name")
    own_field = "subrace"
    context_object_name = "subraces"
    template_name = "subrace_list.html"


class SubraceDetailView(HideBespokeMixin, CatalogDetailView):
    model = Subrace
    own_field = "subrace"
    context_object_name = "subrace"
    template_name = "subrace_detail.html"
    character_filter = "subrace"


# Character classes

class CharacterClassListView(LoginRequiredMixin, HideBespokeMixin, ListView):
    queryset = CharacterClass.objects.order_by("name")
    own_field = "char_class"
    context_object_name = "character_classes"
    template_name = "character_class_list.html"


class CharacterClassDetailView(HideBespokeMixin, CatalogDetailView):
    model = CharacterClass
    context_object_name = "character_class"
    template_name = "character_class_detail.html"
    character_filter = "char_class"
    own_field = "char_class"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["subclasses"] = without_bespoke(self.request.user, self.object.subclasses.order_by("name"), "subclass")
        return context


# Subclasses

class SubclassListView(LoginRequiredMixin, HideBespokeMixin, ListView):
    queryset = Subclass.objects.select_related("char_class").order_by("char_class__name", "name")
    own_field = "subclass"
    context_object_name = "subclasses"
    template_name = "subclass_list.html"


class SubclassDetailView(HideBespokeMixin, CatalogDetailView):
    model = Subclass
    own_field = "subclass"
    context_object_name = "subclass"
    template_name = "subclass_detail.html"
    character_filter = "subclass"


# Spells

class SpellListView(LoginRequiredMixin, CampaignPiecesMixin, ListView):
    queryset = Spell.objects.order_by("level", "name")
    context_object_name = "spells"
    template_name = "spell_list.html"


class SpellDetailView(CampaignPiecesMixin, CatalogDetailView):
    model = Spell
    context_object_name = "spell"
    template_name = "spell_detail.html"
    character_filter = "spells"


# Items: the catalog lists the templates. A copy (a character's own weapon or
# armor) can be opened only when one of the visible characters carries it.

class ItemListView(LoginRequiredMixin, CampaignPiecesMixin, HideBespokeMixin, ListView):
    queryset = Item.objects.filter(template__isnull=True).select_related("weapon", "armor").order_by("name")
    context_object_name = "items"
    template_name = "item_list.html"

    def get_queryset(self):
        # A hidden piece only for the masters of its campaign (game rule 28).
        return super().get_queryset().filter(shown_pieces(self.request.user))


class ItemDetailView(LoginRequiredMixin, DetailView):
    model = Item
    context_object_name = "item"
    template_name = "item_detail.html"

    def get_object(self, queryset=None):
        item = super().get_object(queryset)
        if item.template_id and not Inventory.objects.filter(item=item, character__in=visible_characters(self.request.user)).exists():
            raise Http404("Ese objeto no es de ninguno de tus personajes.")
        # A master's own piece: only its copies carried by the reader's characters can be opened.
        if item.template_id is None and item.bespoke and not self.request.user.dm_campaigns.exists():
            raise Http404("Ese objeto no está en el catálogo.")
        # A campaign's own piece (game rule 27), only for that campaign.
        if item.template_id is None and item.campaign_id and not user_campaigns(self.request.user).filter(
                pk=item.campaign_id).exists():
            raise Http404("Ese objeto es de otra campaña.")
        # A hidden piece (game rule 28), only for the masters of its campaign.
        if item.template_id is None and item.hidden and not Item.objects.filter(
                shown_pieces(self.request.user), pk=item.pk).exists():
            raise Http404("Ese objeto no está en el catálogo.")
        return item

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        visible = visible_characters(self.request.user)
        carried = Inventory.objects.filter(character__in=visible).select_related("character")
        context["carriers"] = carried.filter(item=self.object)
        context["copies"] = (
            self.object.copies.filter(inventory__character__in=visible).distinct()
            .prefetch_related(Prefetch("inventory_set", queryset=carried, to_attr="visible_rows"))
        ) if not self.object.template_id else []
        return context

