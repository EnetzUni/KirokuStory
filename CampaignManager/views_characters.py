"""Personajes: the party, NPCs and templates, the character sheet and the creator."""
import base64
import hashlib
import json
import re
import secrets

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, F, Prefetch, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.utils.text import Truncator
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView
from django.utils.translation import gettext_noop

from almacen.fields import ImagenURLFormField

from . import bespoke, counters, notifications, rules, silueta
from .ajax import is_ajax, respond
from .catalog_images import name_key
from .dynamics import bank, bank_kinds, is_dynamic, is_named_enemy, skill_fields, skill_parts
from .factions import by_faction, campaign_factions
from .forms import (
    BespokeArmorFields, BespokeWeaponFields, CharacterMasterForm, ClassStepForm, EquipmentStepForm, EquippedArmorForm,
    IdentityStepForm, LevelUpForm, OTHER, RaceStepForm, ScoresStepForm, UniqueSkillForm, UniqueSkillStepForm,
)
from .models import (
    Ability, ActiveEffect, Armor, ArmorDamage, ArmorType, Character, CharacterAbility, CharacterClass, CharacterImage,
    ClassAbility, ClassAddon, Counter,
    Effect, Inventory,
    Item, Page, Race, RaceAbility, Spell, Subclass, SubclassAbility, Subrace, SubraceAbility, UniqueSkill, User, Weapon,
    armor_max_ap, unique_ability_conflicts,
)
from .silueta import silhouette_of
from .permissions import (
    CampaignMemberMixin, campaign_member, can_change_piece, can_edit_character, character_in_campaign,
    character_in_use_elsewhere, master_only, npc_templates_for, MasterRequiredMixin,
)
from .services import (
    active_encounter, add_condition, condition_text, copy_into_fight, current_combatant, knowledge_of, magic_drained,
    set_knowledge,
)

GOLD = "Pieza de oro (po)"
# The master's quick steps of gold on a sheet: «−100», «+10»…
GOLD_STEPS = (1, 10, 100)


def gold_item(create=False):
    """The gold of every inventory: the catalog's «Pieza de oro (po)», made if it is missing and `create`."""
    gold = Item.objects.filter(name=GOLD, template__isnull=True).order_by("pk").first()
    if gold is None and create:
        gold = Item.objects.create(name=GOLD, description="Monedas de oro: la moneda de cuenta. 1 po cada una.")
    return gold


def gold_row(character):
    """The character's gold in its inventory, put there with 0 if it had none (locks it for update)."""
    row, _ = Inventory.objects.select_for_update().get_or_create(character=character, item=gold_item(create=True),
                                                                 defaults={"quantity": 0})
    return row
BACKGROUND_MAX = 10000
SHEET_TABS = [("res", gettext_noop("Resumen")), ("act", gettext_noop("Acciones")), ("spells", gettext_noop("Conjuros")), ("inv", gettext_noop("Inventario")),
              ("feats", gettext_noop("Rasgos")), ("bio", gettext_noop("Biografía"))]
# Aegis combat magic: the «Conjuros» tab of a class with add-ons (the Arcane Warrior) shows them.
ADDONS_TAB = gettext_noop("Añadidos")


# ---------------------------------------------------------------------------
# Lista
# ---------------------------------------------------------------------------

def search_words(character, *more):
    """What the search of «Personajes» looks in, as it compares it: its name, race, class, subclass and player (and
    whatever else is given), without accents or capitals (catalog_images.name_key, the same as the page's script)."""
    parts = [character.name, character.race.name if character.race_id else "",
             character.subrace.name if character.subrace_id else "", character.char_class.name if character.char_class_id else "",
             character.subclass.name if character.subclass_id else "", character.player.username if character.player_id else "",
             *more]
    return name_key(" ".join(part for part in parts if part))


def _matches(words, query):
    return all(word in words for word in name_key(query).split())




class CharacterListView(CampaignMemberMixin, TemplateView):
    """The party, and for masters the campaign's NPCs and the NPC templates. A search box filters the three lists as
    you type (mesa.js, form[data-filtrar]); without JavaScript it reloads the page with ?q=."""
    template_name = "characters.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        campaign, user = self.campaign, self.request.user
        q = self.request.GET.get("q", "").strip()[:80]
        context["q"] = q
        in_campaign = Character.objects.filter(campaigns=campaign).select_related(
            "race", "subrace", "char_class", "subclass", "player", "faction")
        factions = campaign_factions(campaign) if self.is_master else {}
        context["factions"] = list(factions.values())
        # The party: the player characters and the NPCs a master put in it (rule 23). Players see neither another
        # player's character still waiting for approval nor a hidden one (rule 24); their own, always.
        pcs = in_campaign.filter(Q(is_npc=False) | ~Q(in_party=""))
        if not self.is_master:
            pcs = pcs.filter(Q(status=Character.Status.APROBADO, hidden=False) | Q(player=user))
        pcs = list(pcs.order_by("-status", "is_npc", "name"))  # «pendiente» first, then the players' characters
        for character in pcs:
            character.can_edit = can_edit_character(user, character, campaign)
            character.search = search_words(character)
        # The dead of the party (Hayate) leave it for «Fallecidos», a list a button beside «El grupo» opens: their
        # sheets stay, to remember them (and for the master to bring one back from its sheet editor).
        fallen = [c for c in pcs if c.dead]
        pcs = [c for c in pcs if not c.dead]
        context["party"] = [c for c in pcs if _matches(c.search, q)]
        context["fallen"] = [c for c in fallen if _matches(c.search, q)]
        context["fallen_count"] = len(fallen)
        context["show_fallen"] = self.request.GET.get("fallecidos") == "1"  # without JavaScript, the button reloads
        if self.is_master and campaign.is_aegis:  # unique skills are an Aegis rule
            context["skill_requests"] = list(UniqueSkill.objects.filter(
                status=UniqueSkill.Status.PENDIENTE, character__campaigns=campaign).select_related("character__player")
                .distinct().order_by("updated_at"))
            for pending in context["skill_requests"]:
                pending.prefix = f"unica-{pending.pk}"  # the ids of its form's fields
        if self.is_master:
            # Races, classes… its players wrote by hand, waiting for the master (they play with them meanwhile).
            context["answer_requests"] = list(in_campaign.filter(answers_review=Character.AnswersReview.PENDIENTE).order_by("name"))
            for pending in context["answer_requests"]:
                pending.answers = notifications.answers_text(notifications.own_answers(pending))
            # XP for the party: an NPC with it only for a while starts unticked.
            context["xp_party"] = [c for c in pcs if c.status == Character.Status.APROBADO]
            for character in context["xp_party"]:
                character.xp_ticked = character.in_party != Character.InParty.TEMPORAL
            with_character = {c.player_id for c in pcs}
            context["no_character"] = [u for u in campaign.players.order_by("username") if u.pk not in with_character]
            npcs = list(in_campaign.filter(is_npc=True).select_related("template").order_by("name"))
            for npc in npcs:
                npc.knowledge = knowledge_of(npc)
                npc.search = search_words(npc, npc.template.name if npc.template_id else "",
                                          npc.faction.title if npc.faction_id in factions else "")
            context["npcs"] = [c for c in npcs if _matches(c.search, q)]
            context["npc_groups"] = by_faction(context["npcs"], factions)
            here = {c.pk for c in npcs}
            context["templates"] = [{
                "character": t,
                "copies": t.copies.filter(campaigns=campaign).count(),
                "unique": t.characterability_set.filter(ability__unique=True).exists(),
                "general": not t.campaigns.exists(),
                "in_campaign": t.pk in here,
                "search": search_words(t, t.faction.title if t.faction_id in factions else ""),
            } for t in npc_templates_for(campaign).select_related("race", "subrace", "char_class", "subclass", "faction")
                .order_by("name")
                if _matches(search_words(t, t.faction.title if t.faction_id in factions else ""), q)]
            context["template_groups"] = by_faction(context["templates"], factions, lambda row: row["character"])
            context["encounter"] = active_encounter(campaign)
        return context


class DynamicsView(CampaignMemberMixin, TemplateView):
    """«Habilidades únicas»: every approved unique skill of the campaign, and every other gimmick (an ability told as a
    dynamic: a final phase, an alternative), as cards (partials/unique_skill_card.html), one entry per character.
    The party's, for everyone. The bosses' and named enemies' are their dynamics, what makes each fight unlike any
    other: the master sees them all, with a list at the top of the rule each one breaks and what each still lacks;
    players see only those of the enemies they know (game rule 24). Unique skills are an Aegis rule."""
    template_name = "dynamics.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        campaign, user, is_master = self.campaign, self.request.user, self.is_master
        cards = {}  # character → [{name, text, unique, parts}], the unique skill first
        if campaign.is_aegis:
            for skill in (UniqueSkill.objects.filter(character__campaigns=campaign, status=UniqueSkill.Status.APROBADA)
                          .select_related("ability").distinct()):
                cards.setdefault(skill.character_id, []).insert(0, {
                    "name": skill.ability.name, "text": skill.ability.description, "unique": True})
            for row in (CharacterAbility.objects.filter(character__campaigns=campaign, ability__unique=False)
                        .select_related("ability").distinct().order_by("ability__name")):
                if is_dynamic(row.ability.description):
                    cards.setdefault(row.character_id, []).append({
                        "name": row.ability.name, "text": row.ability.description, "unique": False})
        characters = (Character.objects.filter(pk__in=cards).select_related("faction", "player").order_by("name"))
        party, enemies, others = [], [], []
        for character in characters:
            knowledge = knowledge_of(character)
            mine = character.player_id == user.pk
            mine_cards = cards[character.pk]
            for card in mine_cards:
                card["parts"] = skill_parts(card["text"])
            # The search box (mesa.js) looks in its name, faction, and its skills' names and what they do.
            search = name_key(" ".join([character.name, character.faction.title if character.faction_id else ""]
                                       + [part for card in mine_cards for part in (card["name"], card["text"])]))
            row = {"character": character, "knowledge": knowledge, "search": search, "cards": mine_cards}
            if character.party_member:
                if is_master or mine or (character.status == Character.Status.APROBADO and not character.hidden):
                    party.append(row)
                continue
            if not is_master and knowledge != "conocido":
                continue
            (enemies if is_named_enemy(character) else others).append(row)
        lacking = sum(1 for row in enemies for card in row["cards"]
                      if not (card["parts"]["rule"] and card["parts"]["counter"] and card["parts"]["table"]))
        context.update(party=party, enemies=enemies, others=others, lacking=lacking)
        return context


@require_POST
@campaign_member
def character_review(request, campaign, pk):
    """The master approves or rejects a character made by a player."""
    master_only(request)
    character = get_object_or_404(Character, pk=pk, campaigns=campaign, status=Character.Status.PENDIENTE)
    if request.POST.get("accion") == "aprobar":
        # Approving the character accepts what its player wrote by hand too: the sheet is final.
        character.status = Character.Status.APROBADO
        character.answers_review, character.answers_note = Character.AnswersReview.DEFINITIVA, ""
        character.save(update_fields=["status", "answers_review", "answers_note"])
        notifications.notify_player(campaign, character, f"El máster ha aprobado a {character.name}: ya forma parte del "
                                                         "grupo y su ficha es definitiva.",
                                    notifications.sheet_url(campaign, character))
        msg = f"{character.name} ya forma parte del grupo."
    else:
        notifications.notify_player(campaign, character, f"El máster ha rechazado a {character.name}. Puedes crear otro "
                                                         "personaje.", reverse("creator", args=[campaign.pk]))
        msg = f"Has rechazado a {character.name}."
        character.delete()
    return respond(request, redirect_to=reverse("characters", args=[campaign.pk]), msg=msg)


@require_POST
@campaign_member
def character_copy(request, campaign, pk):
    """Copy an NPC template into the campaign, or put it straight into the turns. Into the turns nothing is copied: a
    generic NPC comes in as one more of it, only in that fight, and a person of its own (game rule 25) comes in itself.
    A person is never copied: «into the campaign» only adds it to the campaign."""
    master_only(request)
    template = get_object_or_404(npc_templates_for(campaign).select_related("acts_with"), pk=pk)
    to_turns = bool(request.POST.get("turnos"))
    back = reverse("turns" if to_turns else "characters", args=[campaign.pk])
    encounter = active_encounter(campaign) if to_turns else None
    if encounter is not None:
        from .views_turns import joined_text
        try:
            # A template that acts with another brings its partner (Shayne and Aurox).
            joined = copy_into_fight(template, campaign, encounter)
        except ValueError as error:
            return respond(request, redirect_to=back, error=True, msg=str(error))
        return respond(request, redirect_to=back, msg=joined_text(joined))
    if template.unique_person:
        template.campaigns.add(campaign)
        return respond(request, redirect_to=reverse("characters", args=[campaign.pk]),
                       msg=f"{template.name} es una persona única: no se copia. Está en la campaña tal cual.")
    try:
        copy = template.make_copy(campaigns=[campaign])
    except ValueError as error:
        unique_ability = template.abilities.filter(unique=True).exists()
        return respond(request, redirect_to=back, error=True,
                       msg=f"{template.name} tiene una habilidad única: no se puede copiar." if unique_ability else str(error))
    msg = f"Creado {copy.name}, con su propio equipo."
    if to_turns:  # no fight going on
        return respond(request, redirect_to=reverse("characters", args=[campaign.pk]),
                       msg=msg + " No hay combate en marcha: queda en la campaña.")
    return respond(request, redirect_to=back, msg=msg)


@require_POST
@campaign_member
def faction_new(request, campaign):
    """A new faction from «Personajes» (game rule 29): a page of the world of the category «Facción», hidden from the
    players until the master reveals it in «Mundo». One of the same name is reused."""
    master_only(request)
    title = (request.POST.get("nombre") or "").strip()[:200]
    back = reverse("characters", args=[campaign.pk])
    if not title:
        return respond(request, redirect_to=back, error=True, msg="Escribe el nombre de la facción.")
    page, created = Page.objects.get_or_create(campaign=campaign, title=title, category=Page.Category.FACCION)
    return respond(request, redirect_to=back,
                   msg=f"Facción «{page.title}» creada: dásela a quien sea suyo. Su página está en «Mundo», oculta al grupo."
                   if created else f"La facción «{page.title}» ya existía.")


@require_POST
@campaign_member
def character_settings(request, campaign, pk):
    """The master's switches of a character in «Personajes» (game rules 23 to 25): an NPC in the party for a while
    (temporal) or for good (definitivo), or out of it; hidden from the players or not; an NPC a person of its own or
    a generic one; its faction (game rule 29) and whether it is friendly. Only the fields sent change."""
    master_only(request)
    character = character_in_campaign(campaign, pk, request.user)
    post, fields, said = request.POST, [], []
    name = character.name
    if "faccion" in post:
        value = post["faccion"]
        page = (Page.objects.filter(campaign=campaign, category=Page.Category.FACCION, pk=int(value)).first()
                if value.isdigit() else None)
        if (page.pk if page else None) != character.faction_id:
            character.faction = page
            fields.append("faction")
            said.append(f"{name} es de {page.title}." if page else f"{name} queda sin facción.")
    if "amistoso" in post and character.is_npc:
        value = post.get("amistoso") == "1"
        if value != character.friendly:
            character.friendly = value
            fields.append("friendly")
            said.append(f"{name} es amistoso con el grupo." if value else f"{name} ya no es amistoso con el grupo.")
    if "grupo" in post and character.is_npc:
        value = post["grupo"] if post["grupo"] in Character.InParty.values else Character.InParty.NO
        if value != character.in_party:
            character.in_party = value
            fields.append("in_party")
            said.append({Character.InParty.NO: f"{name} deja el grupo.",
                         Character.InParty.TEMPORAL: f"{name} acompaña al grupo por un tiempo.",
                         Character.InParty.DEFINITIVO: f"{name} es del grupo."}[value])
    if "oculto" in post:
        value = post.get("oculto") == "1"  # a box: its hidden "0", or the "1" after it when ticked
        if value != character.hidden:
            character.hidden = value
            fields.append("hidden")
            if value:  # its silhouette, ready for when it shows up in a fight (silueta.py)
                silhouette_of(character)
            said.append(f"{name} queda oculto a los jugadores." if value else f"Los jugadores ya ven a {name}.")
    if "conocimiento" in post and character.is_npc:
        # What the players know of it (game rule 24): set_knowledge saves it itself.
        text = set_knowledge(character, post["conocimiento"])
        if text:
            said.append(text)
    if "unico" in post and character.is_npc:
        value = post.get("unico") == "1"
        if value != character.unique_person:
            if not value and character.dead:
                return respond(request, redirect_to=reverse("characters", args=[campaign.pk]), error=True,
                               msg=f"{name} está muerto: un PNJ genérico no muere. Revívelo antes de marcarlo como genérico.")
            character.unique_person = value
            fields.append("unique_person")
            said.append(f"{name} es una persona única: puede morir y guarda sus heridas de un combate a otro." if value
                        else f"{name} es genérico: no muere y entra en cada combate a tope.")
    if fields:
        character.save(update_fields=fields)
    return respond(request, redirect_to=reverse("characters", args=[campaign.pk]) + f"#personaje-{character.pk}",
                   msg=" ".join(said) or "Nada que cambiar.")


MAX_FIGURE = 4 * 1024 * 1024  # a traced figure, as a PNG in base64: far more than a black and white 640 px one needs


@campaign_member
def silhouette_editor(request, campaign, pk):
    """The master traces by hand the figure a hidden character's silhouette cuts out (silueta.py), when the automatic
    one misses: over its portrait, a brush, an eraser and a lasso (silueta.js), starting from the figure it has now.
    Saved, the silhouette is drawn from it; «Volver a la automática» forgets it. Back to the page it was opened from."""
    master_only(request)
    character = character_in_campaign(campaign, pk, request.user)
    back = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = reverse("characters", args=[campaign.pk]) + f"#personaje-{character.pk}"
    if request.method == "POST":
        name = character.name
        try:
            if request.POST.get("accion") == "automatica":
                silueta.automatic(character)
                messages.success(request, f"La silueta de {name} vuelve a ser la automática.")
                return redirect(back)
            data = request.POST.get("figura", "")
            prefix = "data:image/png;base64,"
            if not data.startswith(prefix) or len(data) > MAX_FIGURE:
                raise ValueError("No llegó la figura trazada.")
            silueta.trace(character, base64.b64decode(data[len(prefix):], validate=True))
        except ValueError as error:  # a broken base64 is one too (binascii.Error)
            messages.error(request, f"No se pudo guardar la silueta de {name}: {error}")
            return redirect(reverse("character_silhouette", args=[campaign.pk, character.pk]) + "?" + urlencode({"next": back}))
        messages.success(request, f"Silueta de {name} trazada a mano: así la ven los jugadores mientras esté oculto.")
        return redirect(back)
    return render(request, "silhouette_editor.html", {
        "campaign": campaign, "is_master": True, "character": character, "back": back,
        "picture": character.portrait.split("#", 1)[0] if character.portrait else "",
        "can_draw": bool(character.portrait) and silueta.available(),
        "traced": silueta.is_traced(character),
        "silhouette": silueta.silhouette_of(character) if character.portrait else "",
    })


@campaign_member
def silhouette_figure(request, campaign, pk):
    """The figure its silhouette cuts out now (white on black, PNG), for the editor to start from: the one traced by
    hand, or the automatic one («?automatica=1» asks for that one). «X-Figura» says which: «mano» or «automatica»."""
    master_only(request)
    character = character_in_campaign(campaign, pk, request.user)
    try:
        png, traced = silueta.figure_png(character, automatic=request.GET.get("automatica") == "1")
    except Exception:  # no portrait, no OpenCV, a picture that will not load: the editor starts empty
        raise Http404("Sin figura.")
    response = HttpResponse(png, content_type="image/png")
    response["Cache-Control"] = "no-store"
    response["X-Figura"] = "mano" if traced else "automatica"
    return response


@campaign_member
def character_delete(request, campaign, pk):
    """The master deletes a sheet: a player's character, an NPC or an NPC template (with its copies), with the weapons
    and armor of its own (game rule 11). The page says first what goes. Not while it, or a copy of it, is in a
    campaign the master does not direct (game rule 27)."""
    from .views_catalog import confirm_delete
    master_only(request)
    character = character_in_campaign(campaign, pk, request.user)
    blockers = list(character_in_use_elsewhere(request.user, character))
    if request.method == "POST" and not blockers:
        name = character.name
        character.delete()  # its copies by CASCADE; their own pieces by the signals
        messages.success(request, f"Ficha de {name} borrada.")
        return redirect("characters", campaign_id=campaign.pk)
    going = [f"La ficha de {character.name}"
             + (f", personaje de {character.player.username}" if character.player_id else "")
             + ": sus números, su inventario, sus habilidades y sus estados"]
    copies = list(character.copies.order_by("name").values_list("name", flat=True)) if character.is_npc_template else []
    if copies:
        going.append("Sus copias: " + names_text(copies))
    if character.combatants.exists():
        going.append("Sus puestos en los combates")
    return confirm_delete(request, campaign, title=f"¿Borrar la ficha de {character.name}?", going=going,
                          blockers=blockers, back=reverse("sheet", args=[campaign.pk, character.pk]),
                          button="Borrar la ficha", kept="Las piezas del catálogo y los objetos que comparte con otros "
                                                        "(oro, pociones) se quedan.")


def names_text(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " y " + names[-1]


@require_POST
@campaign_member
def party_xp(request, campaign):
    """The master gives the same XP to the party members they tick. Whoever gets
    enough for the next level sees «Subir de nivel» on their sheet."""
    master_only(request)
    back = reverse("characters", args=[campaign.pk])
    amount = _positive(request.POST.get("cantidad"))
    if amount is None:
        return respond(request, redirect_to=back, error=True, msg="Escribe cuánta XP das a cada uno.")
    ids = [value for value in request.POST.getlist("personajes") if value.isdigit()]
    chosen = campaign.party.filter(pk__in=ids)
    if not chosen.exists():
        return respond(request, redirect_to=back, error=True, msg="Marca al menos un personaje del grupo.")
    chosen.update(xp=F("xp") + amount)
    chosen = list(campaign.party.filter(pk__in=ids).order_by("name"))
    msg = f"{amount} XP para {names_text(c.name for c in chosen)}."
    ready = [c.name for c in chosen if c.can_level_up]
    if ready:
        msg += f" Ya pueden subir de nivel: {names_text(ready)}."
    return respond(request, redirect_to=back, msg=msg)


# ---------------------------------------------------------------------------
# Habilidad única (game rule 17): the player proposes it, a master approves it
# (changing it if needed) or rejects it. Used by the sheet and the list.
# ---------------------------------------------------------------------------

def unique_skill_of(character):
    return UniqueSkill.objects.filter(character=character).select_related("ability").first()


def _skill_text(data):
    form = UniqueSkillForm(data)
    if not form.is_valid():
        raise SheetError(next(iter(form.errors.values()))[0])
    return form.cleaned_data["name"].strip(), form.cleaned_data["description"].strip()


def propose_unique_skill(request, character, data):
    """A player proposes (or rewrites) their character's unique skill; when a master
    writes it, it is approved at once. Returns the message."""
    name, description = _skill_text(data)
    skill = unique_skill_of(character) or UniqueSkill(character=character)
    if skill.status == UniqueSkill.Status.APROBADA and skill.pk:
        raise SheetError(f"{character.name} ya tiene su habilidad única: {skill.name}.")
    if request.campaign.is_master(request.user):
        try:
            skill.approve(name, description)
        except ValidationError as error:
            raise SheetError(" ".join(error.messages))
        return f"{character.name} tiene la habilidad única {name}."
    again = skill.pk is not None and skill.status == UniqueSkill.Status.PENDIENTE
    skill.propose(name, description)
    skill.save()
    # The masters are told; the player can use it meanwhile (it shows on the sheet as provisional).
    who = request.user.get_short_name() or request.user.username
    notifications.notify_masters(
        request.campaign, f"{who} {'ha cambiado su propuesta de' if again else 'propone'} habilidad única para "
                          f"{character.name}: «{name}». Apruébala, cámbiala o recházala.",
        notifications.sheet_url(request.campaign, character, "habilidad-unica"), but=request.user)
    return f"Propuesta enviada: puedes usar {name} mientras el máster la aprueba, la cambia o la rechaza."


def review_unique_skill(skill, action, data, campaign):
    """A master approves the proposal (with their changes, if any) or rejects it; its player is told (rejected, they
    must update the sheet). Returns the message."""
    note = (data.get("nota") or "").strip()[:2000]
    character = skill.character
    who, url = character.name, notifications.sheet_url(campaign, character, "habilidad-unica")
    noted = f" Nota del máster: {note}" if note else ""
    if action == "rechazar":
        skill.reject(note)
        notifications.notify_player(campaign, character, f"El máster ha rechazado la habilidad única «{skill.name}» de {who}: "
                                                         f"actualiza la ficha (corrígela o propón otra).{noted}", url)
        return f"Has rechazado la habilidad única de {who}. Se lo hemos avisado" + (", con tu nota." if note else ".")
    name, description = _skill_text(data)
    changed = (name, description) != (skill.name, skill.description)
    try:
        skill.approve(name, description, note)
    except ValidationError as error:
        raise SheetError(" ".join(error.messages))
    notifications.notify_player(campaign, character, f"El máster ha aprobado la habilidad única «{name}» de {who}"
                                                     + (", con cambios" if changed else "") + f": ya es definitiva.{noted}", url)
    return f"{who} tiene la habilidad única {name}" + (", con tus cambios." if changed else ".")


def review_answers(request, character, accept, data):
    """A master accepts what the player wrote by hand (race, lineage, class, subclass): the sheet is final; or rejects
    it, with a note: the player is told to update it (character_answers). Returns the message."""
    if not request.is_master:
        raise PermissionDenied("Solo el máster revisa lo que el jugador escribió a mano.")
    if not character.answers_review:
        raise SheetError(f"{character.name} no tiene nada escrito a mano por revisar.")
    campaign, answers = request.campaign, notifications.answers_text(notifications.own_answers(character)) or "lo escrito a mano"
    if accept:
        character.answers_review, character.answers_note = Character.AnswersReview.DEFINITIVA, ""
        notifications.notify_player(campaign, character, f"El máster ha aceptado {answers} de {character.name}: "
                                                         "la ficha ya es definitiva.", notifications.sheet_url(campaign, character))
        return f"Aceptado: {answers}. La ficha de {character.name} es definitiva."
    note = (data.get("nota") or "").strip()[:2000]
    character.answers_review, character.answers_note = Character.AnswersReview.RECHAZADA, note
    notifications.notify_player(campaign, character, f"El máster ha rechazado {answers} de {character.name}: actualiza la "
                                                     "ficha." + (f" Nota del máster: {note}" if note else ""),
                                reverse("character_answers", args=[campaign.pk, character.pk]))
    return f"Rechazado: {answers}. Le hemos avisado para que actualice la ficha" + (", con tu nota." if note else ".")


def change_unique_skill(request, character, action, data):
    """After approval a master can rewrite the unique skill (it stays the same ability,
    with the new name and text) or take it away, so the player can propose another.
    Before approval the player can withdraw the proposal. Returns the message."""
    skill = unique_skill_of(character)
    if skill is None:
        raise SheetError(f"{character.name} no tiene habilidad única.")
    if action == "unica_retirar":
        if skill.status == UniqueSkill.Status.APROBADA:
            raise SheetError("Ya está aprobada: solo el máster puede quitarla.")
        skill.delete()
        return f"Propuesta de habilidad única retirada: {skill.name}."
    if not request.is_master:
        raise PermissionDenied("Solo el máster cambia o quita una habilidad única aprobada.")
    if skill.status != UniqueSkill.Status.APROBADA:
        raise SheetError("Todavía no está aprobada: apruébala o recházala.")
    if action == "unica_quitar":
        # Deleting the ability deletes the skill row and the character's link to it.
        skill.ability.delete()
        return f"{character.name} ya no tiene la habilidad única {skill.name}. Puede proponer otra."
    name, description = _skill_text(data)
    note = (data.get("nota") or "").strip()[:2000]
    skill.ability.name, skill.ability.description = name, description
    skill.ability.save(update_fields=["name", "description"])
    skill.name, skill.description = name, description
    if note:
        skill.master_note = note
    skill.save()
    return f"Habilidad única de {character.name} cambiada: {name}."


def change_gimmick(request, character, action, data):
    """The master gives a character one more gimmick (an ability told as a dynamic: a final phase, an alternative),
    changes one or takes it away. It is an ability of its own, not unique: rule 6 does not apply to it."""
    if not request.is_master:
        raise PermissionDenied("Solo el máster da gimmicks.")
    if not request.campaign.is_aegis:
        raise SheetError("Esta campaña juega con el SRD: los gimmicks van con las habilidades únicas de Aegis.")
    if action in ("gimmick_editar", "gimmick_quitar"):
        row = get_object_or_404(CharacterAbility.objects.select_related("ability"), character=character,
                                ability_id=_positive(data.get("valor")), ability__unique=False)
        ability = row.ability
        if action == "gimmick_quitar":
            # Its own ability goes with it; one others hold too only leaves this character.
            if ability.characterability_set.exclude(pk=row.pk).exists():
                row.delete()
            else:
                ability.delete()
            return f"{character.name} ya no tiene el gimmick {ability.name}."
    if action not in ("gimmick_anadir", "gimmick_editar"):
        raise SheetError("Acción desconocida.")
    name, description = _skill_text(data)
    if not is_dynamic(description):
        raise SheetError("Un gimmick tiene que romper una regla, decir cómo se lleva en mesa o cómo se le gana.")
    if action == "gimmick_editar":
        ability.name, ability.description = name, description
        ability.save(update_fields=["name", "description"])
        return f"Gimmick de {character.name} cambiado: {name}."
    ability = Ability.objects.create(name=name, description=description)
    CharacterAbility.objects.create(character=character, ability=ability)
    return f"{character.name} tiene un gimmick más: {name}."


class GimmickBankView(MasterRequiredMixin, TemplateView):
    """«Banco de gimmicks»: a hundred boss gimmicks by kind (data/gimmicks.json), each as a card, to start a unique
    skill or a boss's dynamic from. The master gives one to a character from here, as one more gimmick to adapt. Only
    for masters: the players write their own unique skills."""
    template_name = "gimmick_bank.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Copies: bank() is cached, and its entries are shared by every page.
        kinds = [(kind, [{**e, "search": name_key(" ".join([e["name"], e["kind"], e["text"]]))} for e in entries])
                 for kind, entries in bank_kinds()]
        context["kinds"] = kinds
        context["total"] = sum(len(entries) for _, entries in kinds)
        if self.is_master and self.campaign.is_aegis:
            context["givable"] = list(Character.objects.filter(campaigns=self.campaign, is_npc=True, template__isnull=True)
                                      .order_by("name").only("pk", "name"))
        return context


@require_POST
@campaign_member
def gimmick_give(request, campaign):
    """The master gives a character a gimmick of the bank, as one more gimmick (to change on its sheet)."""
    master_only(request)
    if not campaign.is_aegis:
        raise Http404("Los gimmicks van con las habilidades únicas de Aegis.")
    entry = next((e for e in bank() if e["key"] == request.POST.get("gimmick")), None)
    if entry is None:
        raise Http404("Ese gimmick no está en el banco.")
    character = get_object_or_404(Character, pk=_positive(request.POST.get("personaje")), campaigns=campaign)
    ability = Ability.objects.create(name=entry["name"], description=entry["text"])
    CharacterAbility.objects.create(character=character, ability=ability)
    back = reverse("sheet", args=[campaign.pk, character.pk]) + "?tab=feats#gimmicks"
    return respond(request, redirect_to=back, msg=f"{character.name} tiene un gimmick más: {entry['name']}. "
                                                  "Adáptalo desde su ficha.")


@require_POST
@campaign_member
def unique_skill_review(request, campaign, pk):
    """Approve, change or reject a unique skill from the list of things to review."""
    master_only(request)
    if not campaign.is_aegis:
        raise Http404("Las habilidades únicas son una regla de Aegis.")
    skill = get_object_or_404(UniqueSkill.objects.select_related("character"), pk=pk,
                              character__campaigns=campaign, status=UniqueSkill.Status.PENDIENTE)
    back = reverse("characters", args=[campaign.pk])
    try:
        with transaction.atomic():
            msg = review_unique_skill(skill, request.POST.get("accion"), request.POST, campaign)
    except SheetError as error:
        return respond(request, redirect_to=back, error=True, msg=str(error))
    return respond(request, redirect_to=back, msg=msg)


# ---------------------------------------------------------------------------
# Ficha
# ---------------------------------------------------------------------------

def spell_info(spell, character, max_slot):
    """Damage of a spell for each slot it can be cast with, and its scaling rule.
    Cantrips scale with character levels 5, 11 and 17; spells, per slot level above theirs."""
    attack = next(iter(spell.attacks.all()), None)
    if attack is None:
        return [], ""
    per = " + ".join(f"{d.amount}d{d.sides}" for d in attack.dice.all() if d.per_extra_level)
    base = attack.damage_text(character, 0)
    if spell.level == 0:
        extra = sum(1 for threshold in (5, 11, 17) if character.level >= threshold)
        rule = f"Daño base {base}" + (f"; +{per} a los niveles 5, 11 y 17." if per else ".")
        return [(0, attack.damage_text(character, extra))], rule
    rule = f"Daño base {base}" + (f"; +{per} por cada nivel de espacio por encima del {spell.level}." if per else ".")
    return [(slot, attack.damage_text(character, slot - spell.level)) for slot in range(spell.level, max_slot + 1)], rule


def granted_sources(character):
    """(label, link model, field, source) for the race, subrace, class and subclass
    of the character that grant abilities; missing ones are left out."""
    sources = [
        ("Raza", RaceAbility, "race", character.race), ("Linaje", SubraceAbility, "subrace", character.subrace),
        ("Clase", ClassAbility, "char_class", character.char_class), ("Subclase", SubclassAbility, "subclass", character.subclass),
    ]
    return [source for source in sources if source[3] is not None]


def upgrade_counts(character, weapon=None, armor=None):
    """How many upgrades of each kind a named character's weapon or armor has (game rule 26), to keep count of them:
    [{"key", "label", "n", "max" (None: no limit), "plus" (what they add)}]. [] for a generic NPC's piece."""
    if not character.named:
        return []
    if weapon is not None:
        counts = [{"key": "golpe", "label": "Golpe", "n": weapon.handling_upgrades, "max": rules.MAX_HANDLING_UPGRADES,
                   "plus": weapon.handling_upgrades}]
        if weapon.damage_per_upgrade or weapon.damage_upgrades:
            counts.append({"key": "dano", "label": "Daño", "n": weapon.damage_upgrades, "max": rules.MAX_DAMAGE_UPGRADES,
                           "plus": weapon.damage_plus(character)})
        return counts
    if armor is not None:
        return [{"key": "ap", "label": "AP", "n": armor.ap_upgrades, "max": None, "plus": armor.ap_upgrades},
                {"key": "map", "label": "AP mágico", "n": armor.magic_ap_upgrades, "max": None, "plus": armor.magic_ap_upgrades}]
    return []


def sheet_context(request, campaign, character):
    user = request.user
    is_master = campaign.is_master(user)
    can_edit = can_edit_character(user, character, campaign)
    level = character.level
    prev_xp, next_xp = rules.XP_THRESHOLDS[level - 1], rules.xp_for_next_level(level)
    armor = character.equipped_armor
    tab = request.POST.get("tab") or request.GET.get("tab") or "res"
    if tab not in dict(SHEET_TABS):
        tab = "res"
    weighing = campaign.track_weight  # the optional rule of weight and load (counters.load_of)

    inventory = list(character.inventory_set.select_related("item__template", "item__weapon", "item__armor__armor_type")
                     .order_by("item__name"))
    gold = next((row for row in inventory if row.item.name == GOLD), None)
    rows, weapons = [], []
    for row in inventory:
        if row is gold:
            continue
        item = row.item
        weapon, armor_row = getattr(item, "weapon", None), getattr(item, "armor", None)
        if weapon:
            kind, desc = gettext_noop("Arma"), f"Golpe {weapon.to_hit}"
        elif armor_row:
            kind = gettext_noop("Armadura")
            desc = (f"{armor_row.armor_type.type} · AP {armor_row.ap + armor_row.armor_type.ap}"
                    f" · AP mágico {armor_row.magic_ap + armor_row.armor_type.magic_ap}")
        else:
            kind, desc = (gettext_noop("Consumible") if item.consumable else gettext_noop("Objeto")), Truncator(item.description).chars(90)
        equipment = weapon or armor_row
        # The master changes the piece in the catalog: its template, whose numbers all its copies have (game rule 26).
        template = item.template if item.template_id else item
        rows.append({"row": row, "item": item, "kind": kind, "desc": desc,
                     "weight": counters.item_weight(item) if weighing else None,
                     "equipment": equipment, "equipped": bool(equipment and equipment.equipped), "armor": armor_row,
                     "ups": upgrade_counts(character, weapon, armor_row),
                     "edit_url": reverse("catalog_pieza_edit", args=[campaign.pk, template.pk])
                     if is_master and can_change_piece(user, campaign, template) else ""})
        if weapon and weapon.equipped:
            try:
                to_hit = weapon.to_hit_bonus(character)
            except ValueError:
                to_hit = None
            attacks = []
            for attack in weapon.attacks.prefetch_related("dice", "armor_damages"):
                meta = ["Alcance sin definir" if attack.range is None else f"Alcance {attack.range} m"]
                if attack.area:
                    meta.append(f"área {attack.area} m")
                if attack.cooldown:
                    meta.append(f"enfriamiento {attack.cooldown} rondas")
                attacks.append({"attack": attack, "damage": weapon.damage_text(attack, character), "meta": " · ".join(meta),
                                "armor": [str(ad) for ad in attack.armor_damages.all()]})
            traits = [{"label": e.effect.name + (f" {e.value}" if e.value is not None else ""), "title": e.effect.description}
                      for e in item.itemeffect_set.select_related("effect")]
            handling, damage_ups = weapon.upgrades_for(character)
            weapons.append({"item": item, "weapon": weapon, "to_hit": to_hit, "traits": traits, "attacks": attacks,
                            "row": row, "handling": handling, "damage_ups": damage_ups,
                            "damage_plus": weapon.damage_plus(character), "max_handling": rules.MAX_HANDLING_UPGRADES,
                            "max_damage": rules.MAX_DAMAGE_UPGRADES, "ups": rows[-1]["ups"],
                            "edit_url": rows[-1]["edit_url"]})

    max_slot = rules.max_spell_slot(level)
    spell_groups = {}
    for spell in character.spells.prefetch_related("components", "attacks__dice").order_by("level", "name"):
        damages, rule = spell_info(spell, character, max_slot)
        by_slot = dict(damages)
        slots = [{"level": s, "cost": rules.magic_point_cost(s), "damage": by_slot.get(s, "")}
                 for s in range(spell.level, max_slot + 1)] if spell.level > 0 else []
        first_attack = next(iter(spell.attacks.all()), None)
        spell_groups.setdefault(spell.level, []).append({
            "spell": spell, "slots": slots, "damage": damages[0][1] if damages else "", "rule": rule,
            "area": first_attack.area if first_attack and first_attack.area else None,
            "components": ", ".join(c.type for c in spell.components.all()),
            "range": "Personal o toque" if spell.range == 0 else ("Especial" if spell.range is None else f"{spell.range} m"),
            "castable": spell.level == 0 or (character.has_magic and spell.level <= max_slot),
        })

    addons = character.char_class.addon_groups()  # Aegis combat magic

    granted = []
    for label, link_model, field, source in granted_sources(character):
        links = link_model.objects.filter(**{field: source}).select_related("ability").order_by("level_required", "ability__name")
        granted.append({"title": f"{label} · {source.name}",
                        "items": [{"ability": link.ability, "level": link.level_required, "reached": level >= link.level_required}
                                  for link in links]})

    abilities = list(character.characterability_set.select_related("ability").order_by("ability__name"))
    for row in abilities:
        row.gimmick = campaign.is_aegis and not row.ability.unique and is_dynamic(row.ability.description)
        row.prefix = f"gimmick-{row.ability_id}"  # the ids of its form's fields
    # The unique skill: everyone sees it once approved; the proposal, only its player and the masters.
    # Unique skills are an Aegis rule: in an SRD campaign an approved one is just a unique ability.
    skill = unique_skill_of(character) if campaign.is_aegis else None
    if skill and skill.status != UniqueSkill.Status.APROBADA and not can_edit:
        skill = None
    encounter = active_encounter(campaign)
    actor = current_combatant(encounter)
    history = character.events.filter(campaign=campaign)
    if not is_master:
        history = history.filter(hidden=False)
    sheet_view = user.sheet_view if user.sheet_view in User.SheetView.values else User.SheetView.WEB
    context = {
        "campaign": campaign, "is_master": is_master, "sheet_view": sheet_view,
        "character": character, "can_edit": can_edit, "tab": tab,
        "tabs": [{"key": k, "label": ADDONS_TAB if k == "spells" and addons else label, "current": k == tab}
                 for k, label in SHEET_TABS],
        "level": level, "xp_next": next_xp,
        # Past 100 % while the player has not levelled up yet; below 0 if the master took XP back.
        "xp_pct": 100 if next_xp is None else rules.clamp(round(100 * (character.xp - prev_xp) / (next_xp - prev_xp)), 0, 100),
        "stats": [{"abbr": rules.ABILITY_ABBR[key], "score": getattr(character, key),
                   "mod": rules.ability_modifier(getattr(character, key))} for key in rules.ABILITY_KEYS],
        "armor": armor, "max_ap": character.max_ap, "max_magic_ap": character.max_magic_ap,
        "armor_source": (f"{armor.item.name} {armor.ap}" + (f" (+{armor.ap_upgrades} de mejoras)" if armor.ap_upgrades else "")
                         + f" + {armor.armor_type.type} {armor.armor_type.ap}" if armor else "Sin armadura")
                        + (f" · ajuste del máster {character.ap_bonus:+d}" if character.ap_bonus else ""),
        # Knocked down / dead (house rule): how far it is from dying, and whether a second fall in this fight kills it.
        "knocked_down": character.knocked_down, "death_hp": character.death_hp,
        "fell_this_fight": bool(encounter and character.knocked_down_in_id == encounter.pk),
        "mp_pips": [i < character.magic_points for i in range(character.magic_points_max)],
        "spell_catalog": _spell_catalog(character, campaign) if is_master and tab == "spells" else [],
        "effects": list(character.activeeffect_set.select_related("effect").order_by("effect__name")),
        # States to add: the effects that are not weapon or armor traits.
        "effect_catalog": Effect.objects.conditions() if can_edit else [],
        "abilities": abilities, "tracked": [a for a in abilities if a.tracked],
        # «Habilidades propias» without the unique skill, which has its own card, nor its other gimmicks (abilities
        # told as a dynamic: a final phase, an alternative), which have theirs in «Más gimmicks».
        "own_abilities": [a for a in abilities if not (skill and a.ability_id == skill.ability_id) and not a.gimmick],
        "extra_dynamics": [a for a in abilities if a.gimmick and not (skill and a.ability_id == skill.ability_id)],
        "unique_skill": skill,
        # What its player wrote by hand (race, class…) and whether a master has reviewed it.
        "own_answers": notifications.answers_text(notifications.own_answers(character)) if character.answers_review else "",
        # A boss's unique skill is its dynamic: the master is told what it lacks to make its fight unique.
        "enemy_dynamic": is_master and is_named_enemy(character),
        "can_propose_skill": campaign.is_aegis and can_edit and (skill is None or skill.status != UniqueSkill.Status.APROBADA),
        "weapons": weapons, "spell_groups": sorted(spell_groups.items()), "max_slot": max_slot,
        "addon_groups": addons, "addon_dc": character.addon_save_dc if addons else None,
        "inventory": rows, "gold": gold.quantity if gold else 0,
        # Gold is always in the inventory, with 0 if it has none: its row is made the first time it changes.
        "gold_item": gold.item if gold else gold_item(), "gold_steps": GOLD_STEPS,
        # The master's own pieces (bespoke) and the hidden ones (game rule 28) are not offered to players.
        "catalog": (Item.objects.filter(template__isnull=True, **({} if is_master else {"bespoke": False, "hidden": False}))
                    .for_campaign(campaign).order_by("name") if can_edit else []),
        # Weapon and armor upgrades: only a named character's take them (game rule 26). Its player upgrades them too,
        # and the masters are told.
        "upgradable": can_edit and character.named,
        "granted": granted,
        "history": history.select_related("session").order_by("session__number", "id"),
        # Its gallery: the portraits it can wear (the one it wears first) and the pictures of its story.
        "gallery_portraits": gallery_portraits(character),
        "gallery_story": list(character.images.filter(kind=CharacterImage.Kind.HISTORIA)),
        "portrait_base": _base(character.portrait),
        # «En el mundo»: the pages of this sheet the reader can see (its own page, its faction, its place).
        "world_pages": list(Page.objects.visible_for(user, campaign).filter(sheets=character).order_by("category", "title")),
        "my_turn": bool(actor and actor.on_sheet and actor.character_id == character.pk), "encounter": encounter,
        # The campaign's own counters on this sheet, its hunger and its load, when the master uses them (counters.py).
        "sheet_counters": counters.sheet_counters(campaign, character, user, is_master),
        "hunger": counters.hunger_box(campaign, character, user, is_master),
        "load": counters.load_of(character) if weighing else None,
    }
    if sheet_view == User.SheetView.FICHA:
        context.update(paper_context(character, weapons, spell_groups, abilities, granted, skill, addons))
    return context


def paper_context(character, weapons, spell_groups, abilities, granted, skill, addons=()):
    """What only the «Vista ficha» (the paper sheet layout) needs, from the same data."""
    mods = {key: rules.ability_modifier(getattr(character, key)) for key in rules.ABILITY_KEYS}
    held = {row.ability_id for row in abilities}
    spells = [s for _, group in sorted(spell_groups.items()) for s in group]
    # Spell save DC and spell attack: 8 + modifier and the modifier of the class's primary
    # ability (proficiency is not modelled yet, as in the skills).
    key = rules.ability_from_name(character.char_class.primary_ability) if character.has_magic or spells else None
    spell_mod = mods[key] if key else None
    hp = character.temp_hp
    return {
        "paper_stats": [{"label": rules.ABILITY_SHEET_LABEL[k], "score": getattr(character, k), "mod": mods[k]} for k in rules.ABILITY_KEYS],
        "paper_skills": [{"name": name, "abbr": rules.ABILITY_ABBR[k], "bonus": mods[k]} for name, k in rules.SKILLS],
        "paper_saves": [{"name": rules.ABILITY_NAMES[k], "bonus": mods[k]} for k in rules.ABILITY_KEYS],
        # Attacks are often named after their weapon («Daga · slash · 1 mano»): no need to say it twice.
        "paper_attacks": [{"weapon": w, "attack": a,
                           "label": a["attack"].name if a["attack"].name.startswith(w["item"].name) else f'{w["item"].name} · {a["attack"].name}'}
                          for w in weapons for a in w["attacks"]],
        "paper_weapons_without_attacks": [w for w in weapons if not w["attacks"]],
        "paper_abilities": [row for row in abilities if not (skill and row.ability_id == skill.ability_id) and not row.gimmick],
        "paper_granted": [i["ability"] for g in granted for i in g["items"] if i["reached"] and i["ability"].pk not in held],
        "paper_spells": spells,
        "spell_mod": spell_mod, "spell_dc": None if spell_mod is None else 8 + spell_mod,
        "magic_page": character.has_magic or bool(spells) or bool(addons),
        # The current hit points are tinted when low (a quarter or less) and at 0 or below.
        "hp_state": "cero" if hp <= 0 else ("baja" if hp * 4 <= character.hp else ""),
    }


def _spell_catalog(character, campaign):
    """Spells a master can teach the character: those of its class list first, then the rest. The general catalog's
    and the campaign's own (game rule 27)."""
    class_ids = set(character.char_class.spells.values_list("pk", flat=True))
    spells = list(Spell.objects.for_campaign(campaign).exclude(pk__in=character.spells.values("pk"))
                  .order_by("level", "name"))
    groups = [(f"Lista de {character.char_class.name}", [sp for sp in spells if sp.pk in class_ids]),
              ("Otros conjuros", [sp for sp in spells if sp.pk not in class_ids])]
    return [(label, group) for label, group in groups if group]


CSRF_FIELD = re.compile(r'name="csrfmiddlewaretoken" value="[^"]*"')


def sheet_panel(request, campaign, character):
    """The sheet's panel (#ficha) in the reader's view, and a fingerprint of what it shows.
    The page asks for it every few seconds and only replaces it when the fingerprint
    changes (e.g. the master took hit points away from the Turns screen). The CSRF
    tokens change on every render, so they are left out of the fingerprint."""
    context = sheet_context(request, campaign, character)
    html = render_to_string("partials/sheet_panel.html", context, request=request)
    version = hashlib.sha1(CSRF_FIELD.sub("", html).encode(), usedforsecurity=False).hexdigest()[:16]
    return context, html, version


class SheetView(CampaignMemberMixin, TemplateView):
    template_name = "sheet.html"

    def get(self, request, *args, **kwargs):
        if is_ajax(request):
            character = character_in_campaign(self.campaign, kwargs["pk"], request.user)
            _, html, version = sheet_panel(request, self.campaign, character)
            return JsonResponse({"html": html, "target": "#ficha", "version": version})
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        character = character_in_campaign(self.campaign, self.kwargs["pk"], self.request.user)
        sheet, html, version = sheet_panel(self.request, self.campaign, character)
        # The panel is the output of render_to_string, already escaped by the template
        # engine; it is rendered once to also fingerprint it, so it is marked safe here.
        context.update(sheet, panel=mark_safe(html), sheet_version=version)  # nosec B308 B703
        return context


def _sheet_tab(request):
    tab = request.POST.get("tab") or request.GET.get("tab") or "res"
    return tab if tab in dict(SHEET_TABS) else "res"


def _sheet_response(request, campaign, character, msg="", error=False):
    character = Character.objects.get(pk=character.pk)
    if is_ajax(request):
        _, html, version = sheet_panel(request, campaign, character)
        return JsonResponse({"msg": msg, "error": error, "html": html, "target": "#ficha", "version": version})
    url = reverse("sheet", args=[campaign.pk, character.pk]) + f"?tab={_sheet_tab(request)}"
    return respond(request, redirect_to=url, msg=msg, error=error)


@require_POST
@campaign_member
def sheet_view_choice(request, campaign, pk):
    """«Vista web» / «Vista ficha»: kept on the user, so every sheet opens in that view.
    Anyone who can read the sheet can choose how to see it."""
    character = character_in_campaign(campaign, pk, request.user)
    view = request.POST.get("vista")
    if view not in User.SheetView.values:
        raise Http404("Vista desconocida.")
    request.user.sheet_view = view
    request.user.save(update_fields=["sheet_view"])
    return _sheet_response(request, campaign, character)


def _positive(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


class SheetError(Exception):
    """An action that cannot be done: nothing is saved and the message is shown."""


HP_FIELDS = ["temp_hp", "temp_ap", "dead", "knocked_down_in"]


def change_hp(character, delta, encounter=None):
    """Add `delta` to the current hit points, up to the maximum (house rule):
    at 0 or fewer the character is knocked down; at minus half its maximum
    (rules.death_hp) it dies, and so it does if it is knocked down a second time
    in `encounter`, the fight going on. Dead characters do not change. A generic NPC (Bandido, game rule 25) is
    not a person: it never dies; at 0 it is out of the fight («fuera»), and it stays at 0 until it is healed.
    Returns (hit points before, what happened: "", "derribado", "muerto", "segunda" or "fuera")."""
    if character.dead:
        raise SheetError(f"{character.name} está muerto. Solo el máster puede revivirlo.")
    if character.generic:
        before = character.temp_hp
        character.temp_hp = rules.clamp(before + delta, 0, character.hp)
        character.knocked_down_in = None
        return before, "fuera" if before > 0 >= character.temp_hp else ""
    before, lowest = character.temp_hp, rules.death_hp(character.hp)
    character.temp_hp = rules.clamp(before + delta, lowest, character.hp)
    if character.temp_hp <= lowest:
        character.dead = True
        return before, "muerto"
    if before > 0 >= character.temp_hp:
        if encounter is not None and character.knocked_down_in_id == encounter.pk:
            character.dead = True
            return before, "segunda"
        character.knocked_down_in = encounter
        return before, "derribado"
    return before, ""


def hp_event_text(character, event, in_fight):
    """What to tell after a change of hit points, if anything happened."""
    name = character.name
    if event == "muerto":
        return f" {name} llega a {character.temp_hp} de vida y muere."
    if event == "segunda":
        return f" {name} cae por segunda vez en este combate y muere."
    if event == "derribado":
        again = " o si vuelve a caer en este combate" if in_fight else ""
        return f" ¡{name} cae derribado! Muere si llega a {character.death_hp} de vida{again}."
    if event == "fuera":
        return f" {name} queda fuera de combate."
    return ""


def take_damage(character, amount, penetrating=0, shredding=0, encounter=None):
    """A hit (game rule 3 and house rule): True Damage = Damage - AP goes to the hit
    points. Penetrante ignores that many AP for this hit; triturante takes that many
    AP away after the damage. Otherwise the AP stay as they were. Returns the message."""
    damages = [(kind, n) for kind, n in ((ArmorDamage.Type.PENETRATING, penetrating),
                                         (ArmorDamage.Type.SHREDDING, shredding)) if n]
    ap = character.temp_ap
    met = rules.ap_against_attack(ap, damages)
    true = rules.true_damage(amount, ap, damages)
    before, event = change_hp(character, -true, encounter)
    character.temp_ap = rules.ap_after_attack(ap, damages)
    how = f"{amount} − {met} AP = {true}" if met else f"{amount}"
    if penetrating:
        how += f" (penetrante {penetrating})"
    msg = f"{character.name} recibe {how} de daño: vida {before} → {character.temp_hp}."
    if character.temp_ap != ap:
        msg += f" Triturante {shredding}: AP {ap} → {character.temp_ap}."
    return msg + hp_event_text(character, event, encounter is not None)


def armor_damage_amount(value):
    """Penetrante or triturante of a hit: empty is 0; otherwise a whole number from 0."""
    if value in (None, ""):
        return 0
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise SheetError("Penetrante y triturante son números enteros (o se dejan vacíos).")
    if value < 0:
        raise SheetError("Penetrante y triturante no pueden ser negativos.")
    return value


def _equip(character, row):
    weapon, armor = Weapon.objects.filter(item=row.item).first(), Armor.objects.filter(item=row.item).first()
    if weapon:
        weapon.equipped = not weapon.equipped
        weapon.full_clean()
        weapon.save(update_fields=["equipped"])
        return f"{row.item.name}: {'equipada' if weapon.equipped else 'guardada'}."
    if armor is None:
        raise SheetError("Ese objeto no se equipa.")
    if not armor.equipped:
        # Only one armor equipped (game rule 5): take off the one worn.
        Armor.objects.filter(equipped=True, item__inventory__character=character).update(equipped=False)
    armor.equipped = not armor.equipped
    armor.full_clean()
    armor.save(update_fields=["equipped"])
    character.temp_ap = character.max_ap
    return f"{row.item.name}: {'puesta' if armor.equipped else 'quitada'}. AP {character.temp_ap}."


UPGRADE_ACTIONS = ("mejora_golpe_mas", "mejora_golpe_menos", "mejora_dano_mas", "mejora_dano_menos",
                   "mejora_ap_mas", "mejora_ap_menos", "mejora_map_mas", "mejora_map_menos")


def _upgrade(request, character, action):
    """A weapon or armor upgrade at the smith, or one taken back (game rule 26). A weapon: handling, +1 to hit each up
    to +5; damage, its damage per upgrade to all its attacks each, up to 5. An armor: +1 AP or +1 magic AP each. Only a
    named character's pieces. The master gives them, or the character's player, and then the campaign's masters are
    told: they see it in their notices, now or the next time they come in."""
    if not character.named:
        raise SheetError(f"{character.name} es un PNJ genérico: lleva las armas del catálogo, sin mejoras. "
                         "Márcalo como persona única si quieres mejorarlas.")
    row = get_object_or_404(Inventory.objects.select_related("item"), pk=request.POST.get("valor"), character=character)
    step = 1 if action.endswith("_mas") else -1
    if action.startswith(("mejora_golpe", "mejora_dano")):
        weapon = get_object_or_404(Weapon.objects.select_related("item"), item=row.item)
        kind, msg = _upgrade_weapon(weapon, character, action.startswith("mejora_golpe"), step)
        tab = "act"
    else:
        armor = get_object_or_404(Armor.objects.select_related("item", "armor_type"), item=row.item)
        kind, msg = _upgrade_armor(armor, character, action.startswith("mejora_ap"), step)
        tab = "inv"
    if not request.is_master:
        who = request.user.get_short_name() or request.user.username
        of = f"del {kind[3:]}" if kind.startswith("el ") else f"de {kind}"
        done = f"ha mejorado {kind}" if step > 0 else f"ha quitado una mejora {of}"
        notifications.notify_masters(
            request.campaign, f"{who} {done} de {row.item.name} ({character.name}). {msg}",
            reverse("sheet", args=[request.campaign.pk, character.pk]) + f"?tab={tab}", but=request.user)
        msg += " El máster ya lo sabe."
    return msg


def _upgrade_weapon(weapon, character, handling, step):
    """One handling (`handling`) or damage upgrade more (`step` 1) or less (-1): (what it upgrades, the message)."""
    name = weapon.item.name
    if handling:
        value = weapon.handling_upgrades + step
        if value > rules.MAX_HANDLING_UPGRADES:
            raise SheetError(f"{name} ya tiene +{rules.MAX_HANDLING_UPGRADES} de maniobrabilidad, el máximo.")
        if value < 0:
            raise SheetError(f"{name} no tiene mejoras de maniobrabilidad.")
        weapon.handling_upgrades = value
        weapon.save(update_fields=["handling_upgrades"])
        return "la maniobrabilidad", f"{name}: maniobrabilidad +{value}, golpe {weapon.to_hit_bonus(character):+d}."
    value = weapon.damage_upgrades + step
    if step > 0 and not weapon.damage_per_upgrade:
        raise SheetError(f"{name} no tiene daño por mejora: el máster lo pone en su ficha del catálogo.")
    if value > rules.MAX_DAMAGE_UPGRADES:
        raise SheetError(f"{name} ya tiene {rules.MAX_DAMAGE_UPGRADES} mejoras de daño, el máximo.")
    if value < 0:
        raise SheetError(f"{name} no tiene mejoras de daño.")
    weapon.damage_upgrades = value
    weapon.save(update_fields=["damage_upgrades"])
    word = "mejora" if value == 1 else "mejoras"
    return "el daño", f"{name}: {value} {word} de daño, +{weapon.damage_plus(character)} al daño de cada ataque."


def _upgrade_armor(armor, character, plain, step):
    """One AP (`plain`) or magic AP upgrade more (`step` 1) or less (-1): (what it upgrades, the message). The point
    is added to the piece's own AP; worn, the character has it at once, and loses it if it is taken back."""
    name = armor.item.name
    field, counter, label = ("ap", "ap_upgrades", "AP") if plain else ("magic_ap", "magic_ap_upgrades", "AP mágico")
    value = getattr(armor, counter) + step
    if value > rules.MAX_ARMOR_UPGRADES:
        raise SheetError(f"{name} ya tiene {rules.MAX_ARMOR_UPGRADES} mejoras de {label}.")
    if value < 0:
        raise SheetError(f"{name} no tiene mejoras de {label}.")
    setattr(armor, counter, value)
    setattr(armor, field, getattr(armor, field) + step)
    armor.save(update_fields=[counter, field])
    if plain and armor.equipped:
        maximum = armor_max_ap(armor, character.ap_bonus)
        character.temp_ap = max(0, min(character.temp_ap + step, maximum)) if step > 0 else min(character.temp_ap, maximum)
    total = getattr(armor, field) + getattr(armor.armor_type, field)
    word = "mejora" if value == 1 else "mejoras"
    return f"el {label}", f"{name}: {label} {total} ({value} {word} de {label})."


def _apply(request, character, action, arg):
    """Run one sheet action on `character` (locked for update) and return the message."""
    post, name = request.POST, character.name
    encounter = active_encounter(request.campaign)
    if action in ("vida_menos", "vida_mas"):
        # The −1 / +1 buttons fix the counter by hand: no AP in between.
        _, event = change_hp(character, -1 if action == "vida_menos" else 1, encounter)
        return hp_event_text(character, event, encounter is not None).strip()
    if action in ("dano", "curar"):
        amount = _positive(post.get("cantidad"))
        if amount is None:
            raise SheetError("Escribe una cantidad mayor que 0.")
        if action == "dano":
            return take_damage(character, amount, armor_damage_amount(post.get("penetrante")),
                               armor_damage_amount(post.get("triturante")), encounter)
        before, _ = change_hp(character, amount, encounter)
        return f"{name} se cura {amount}: vida {before} → {character.temp_hp}."
    if action == "revivir":
        if not request.is_master:
            raise PermissionDenied("Solo el máster revive a un personaje.")
        if not character.dead:
            raise SheetError(f"{name} no está muerto.")
        character.dead, character.knocked_down_in = False, None
        character.temp_hp = max(1, character.temp_hp)
        return f"{name} vuelve a la vida con {character.temp_hp} de vida."
    if action in ("ap_menos", "ap_mas", "ap_quitar", "ap_sumar", "ap_restaurar"):
        # Current AP, between 0 and the maximum the equipped armor gives (game rule 2).
        if action == "ap_restaurar":
            character.temp_ap = character.max_ap
            return f"AP restaurado: {character.temp_ap}."
        amount = 1
        if action in ("ap_quitar", "ap_sumar"):
            amount = _positive(post.get("cantidad"))
            if amount is None:
                raise SheetError("Escribe cuántos AP.")
        before = character.temp_ap
        sign = 1 if action in ("ap_mas", "ap_sumar") else -1
        character.temp_ap = rules.clamp(before + sign * amount, 0, character.max_ap)
        return f"{name}: AP {before} → {character.temp_ap}." if action in ("ap_quitar", "ap_sumar") else ""
    if action in ("xp_dar", "xp_quitar"):
        # Only masters give XP; the level waits until the player levels up.
        if not request.is_master:
            raise PermissionDenied("Solo el máster da experiencia.")
        amount = _positive(post.get("cantidad"))
        if amount is None:
            raise SheetError("Escribe cuánta XP.")
        before = character.xp
        character.xp = before + amount if action == "xp_dar" else max(0, before - amount)
        msg = f"{name}: XP {before} → {character.xp}."
        if character.can_level_up:
            msg += f" Ya puede subir al nivel {character.level + 1}."
        return msg
    if action in ("insp_dar", "insp_gastar"):
        if action == "insp_gastar" and character.inspiration <= 0:
            raise SheetError(f"{name} no tiene inspiración.")
        character.inspiration += 1 if action == "insp_dar" else -1
        return ""
    if action == "magia_ajuste":
        # The master adds or takes away magic points over what the class gives.
        if not request.is_master:
            raise PermissionDenied("Solo el máster ajusta los puntos de magia.")
        try:
            bonus = int(post.get("ajuste", ""))
        except ValueError:
            raise SheetError("Escribe el ajuste: un número, positivo o negativo.")
        before = character.magic_points_max
        character.magic_points_bonus = bonus
        after = character.magic_points_max
        character.magic_points = rules.clamp(character.magic_points + after - before, 0, after)
        return (f"{name}: {character.class_magic_points} puntos de magia por {character.char_class.name} "
                f"nivel {character.level}, ajuste {bonus:+d}. Máximo {before} → {after}.")
    if action.startswith("gimmick_"):
        return change_gimmick(request, character, action, post)
    if action.startswith("unica_") and not request.campaign.is_aegis:
        raise SheetError("Esta campaña juega con el SRD: las habilidades únicas son una regla de Aegis.")
    if action == "unica_proponer":
        return propose_unique_skill(request, character, post)
    if action in ("unica_editar", "unica_quitar", "unica_retirar"):
        return change_unique_skill(request, character, action, post)
    if action in ("unica_aprobar", "unica_rechazar"):
        if not request.is_master:
            raise PermissionDenied("Solo el máster revisa las habilidades únicas.")
        skill = get_object_or_404(UniqueSkill, character=character, status=UniqueSkill.Status.PENDIENTE)
        return review_unique_skill(skill, "rechazar" if action == "unica_rechazar" else "aprobar", post, request.campaign)
    if action in ("propias_aceptar", "propias_rechazar"):
        return review_answers(request, character, action == "propias_aceptar", post)
    if action in ("conjuro_ensenar", "conjuro_olvidar"):
        # Spells are given by the master (bought, learnt in the story...), not chosen when levelling up.
        if not request.is_master:
            raise PermissionDenied("Solo el máster enseña conjuros.")
        if action == "conjuro_olvidar":
            spell = get_object_or_404(character.spells, pk=post.get("conjuro"))
            character.spells.remove(spell)
            return f"{name} olvida {spell.name}."
        spell = get_object_or_404(Spell.objects.for_campaign(request.campaign), pk=post.get("conjuro"))
        if character.spells.filter(pk=spell.pk).exists():
            raise SheetError(f"{name} ya conoce {spell.name}.")
        character.spells.add(spell)
        return f"{name} aprende {spell.name}."
    if action in ("magia_gastar", "anadido", "lanzar") and magic_drained(character):
        raise SheetError(f"{name} sufre Drenado mágico: no puede usar magia mientras dure.")
    if action in ("magia_gastar", "magia_recuperar"):
        if not character.has_magic:
            raise SheetError(f"{name} no usa puntos de magia.")
        character.magic_points = rules.clamp(character.magic_points + (1 if action == "magia_recuperar" else -1),
                                             0, character.magic_points_max)
        return ""
    if action == "anadido":
        # Aegis combat magic: an add-on goes with an attack (or a defence) and costs its «a».
        addon = get_object_or_404(ClassAddon, pk=_positive(post.get("anadido")) or 0, char_class_id=character.char_class_id)
        cost = _positive(post.get("coste")) or addon.cost
        if cost not in addon.costs:
            raise SheetError(f"{addon.name} cuesta {addon.cost_text}.")
        if character.magic_points < cost:
            raise SheetError(f"No quedan puntos de magia para {addon.name}: cuesta {cost}a y le quedan {character.magic_points}.")
        character.magic_points -= cost
        return (f"{name} usa {addon.name} ({cost}a): le quedan {character.magic_points} "
                f"de {character.magic_points_max} puntos de magia.")
    if action == "usar_habilidad":
        row = get_object_or_404(CharacterAbility.objects.select_related("ability"), pk=post.get("valor"), character=character)
        try:
            row.use()
        except ValueError:
            raise SheetError(f"{row.ability.name} no está lista.")
        row.save()
        msg = f"{name} usa {row.ability.name}."
        if row.has_uses:
            msg += f" Le quedan {row.uses_left} de {row.max_uses}."
        if row.has_cooldown:
            msg += f" Vuelve a estar lista en {row.cooldown_rounds} rondas."
        return msg
    if action in ("descanso_corto", "descanso_largo"):
        rest = CharacterAbility.Recharge.LARGO if action == "descanso_largo" else CharacterAbility.Recharge.CORTO
        for row in character.characterability_set.all():
            row.recover(rest)
            row.save()
        if rest == CharacterAbility.Recharge.CORTO:
            return f"{name} hace un descanso corto: recupera las habilidades de descanso corto."
        if character.dead:
            raise SheetError(f"{name} está muerto: no puede descansar.")
        character.temp_hp, character.temp_ap = character.hp, character.max_ap
        if character.has_magic:
            character.magic_points = character.magic_points_max
        return f"{name} hace un descanso largo: vida, AP, puntos de magia y usos al máximo."
    if action == "lanzar":
        spell = get_object_or_404(character.spells, pk=post.get("conjuro"))
        if spell.level == 0:
            return f"{name} lanza {spell.name}. Los trucos no gastan puntos de magia."
        slot = _positive(post.get("espacio")) or spell.level
        if not spell.level <= slot <= rules.max_spell_slot(character.level):
            raise SheetError(f"{name} no puede lanzar {spell.name} con un espacio de nivel {slot}.")
        cost = rules.magic_point_cost(slot)
        if not character.has_magic or character.magic_points < cost:
            raise SheetError(f"No quedan puntos de magia para un espacio de nivel {slot} (cuesta {cost}).")
        character.magic_points -= cost
        return (f"{name} lanza {spell.name} con un espacio de nivel {slot}: "
                f"−{cost} puntos de magia, le quedan {character.magic_points}.")
    if action in ("objeto_menos", "objeto_mas", "usar_objeto", "equipar"):
        row = get_object_or_404(Inventory.objects.select_related("item"), pk=post.get("valor"), character=character)
        if action == "equipar":
            return _equip(character, row)
        if action == "usar_objeto" and not row.item.consumable:
            raise SheetError(f"{row.item.name} no se gasta al usarlo.")
        if action == "objeto_mas" and row.item.is_equipment:
            raise SheetError("Cada arma o armadura es una copia propia: añádela desde el catálogo.")
        row.quantity += 1 if action == "objeto_mas" else -1
        if row.quantity <= 0:
            row.delete()  # the signal also unequips it
            character.temp_ap = min(character.temp_ap, character.max_ap)
        else:
            row.save(update_fields=["quantity"])
        return f"{name} usa {row.item.name}." if action == "usar_objeto" else ""
    if action in UPGRADE_ACTIONS:
        return _upgrade(request, character, action)
    if action == "anadir_objeto":
        offered = Item.objects.for_campaign(request.campaign)
        if not request.is_master:  # what the sheet offers a player: not a master's own piece nor a hidden one
            offered = offered.filter(bespoke=False, hidden=False)
        template = get_object_or_404(offered, pk=post.get("objeto"), template__isnull=True)
        if template.is_equipment:
            # Weapons and armor: an individual copy (game rule 12).
            Inventory.objects.create(character=character, item=template.make_copy(), quantity=1)
        else:
            quantity = _positive(post.get("cantidad")) or 1
            row, created = Inventory.objects.get_or_create(character=character, item=template, defaults={"quantity": quantity})
            if not created:
                row.quantity += quantity
                row.save(update_fields=["quantity"])
        return f"{template.name}, al inventario."
    if action in ("oro_mas", "oro_menos"):
        # The master's quick steps (GOLD_STEPS): up or down at once, never below 0.
        if not request.is_master:
            raise PermissionDenied("Solo el máster sube o baja el oro de golpe: paga o recibe.")
        if arg not in GOLD_STEPS:
            raise SheetError("Ese paso de oro no existe.")
        row = gold_row(character)
        before = row.quantity
        row.quantity = before + arg if action == "oro_mas" else max(0, before - arg)
        row.save(update_fields=["quantity"])
        return f"Oro de {name}: {before} → {row.quantity} po."
    if action in ("pagar", "recibir"):
        amount = _positive(post.get("cantidad"))
        if amount is None:
            raise SheetError("Escribe cuánto oro.")
        row = gold_row(character)
        if action == "pagar" and row.quantity < amount:
            raise SheetError(f"{name} solo tiene {row.quantity} po.")
        row.quantity += amount if action == "recibir" else -amount
        row.save(update_fields=["quantity"])
        return f"{name} {'recibe' if action == 'recibir' else 'paga'} {amount} po. Tiene {row.quantity} po."
    if action == "estado_anadir":
        effect = get_object_or_404(Effect.objects.conditions(), pk=post.get("efecto"))
        rounds = _positive(post.get("rondas")) or 1
        row = add_condition(effect, rounds, character=character)  # one it already has lasts the longer of the two
        return condition_text(name, effect, row, rounds)
    if action in ("estado_menos", "estado_mas", "estado_quitar"):
        row = get_object_or_404(ActiveEffect.objects.select_related("effect"), pk=post.get("valor"), character=character)
        if action == "estado_quitar" or (action == "estado_menos" and row.remaining_turns <= 1):
            row.delete()
            return f"{name} ya no tiene {row.effect.name}."
        row.remaining_turns += 1 if action == "estado_mas" else -1
        row.save(update_fields=["remaining_turns"])
        return ""
    if action == "subtitulo":
        character.subtitle = " ".join(post.get("subtitulo", "").split())[:SUBTITLE_MAX]
        return "Subtítulo guardado." if character.subtitle else "Sin subtítulo."
    if action == "notas":
        character.notes = post.get("notas", "")[:5000]
        if "subtitulo" in post:  # the short line under its picture in «Personajes»
            character.subtitle = " ".join(post.get("subtitulo", "").split())[:SUBTITLE_MAX]
        # A long backstory fits (Thalion's is over 5,000 characters); the notes stay shorter.
        character.background = post.get("trasfondo", character.background)[:BACKGROUND_MAX]
        return "Notas guardadas."
    raise Http404("Acción desconocida.")


@require_POST
@campaign_member
def sheet_action(request, campaign, pk):
    """Every counter of the sheet, by AJAX or with a normal form. The action is
    `accion`, optionally with an argument after a colon («accion:2»).
    Players only change their own characters; masters, any in their campaign."""
    character = character_in_campaign(campaign, pk, request.user)
    if not can_edit_character(request.user, character, campaign):
        raise PermissionDenied("Esta ficha no es tuya.")
    action, _, arg = request.POST.get("accion", "").partition(":")
    arg = int(arg) if arg.isdigit() else None
    if action == "retrato":
        return _portrait(request, campaign, character)
    if action.startswith("galeria"):
        return _gallery(request, campaign, character, action, arg)
    if action.startswith("contador_") or action in ("comer", "comer_otra", "pasa_dia"):
        return _counter_on_sheet(request, campaign, character, request.POST.get("accion", ""))
    try:
        with transaction.atomic():
            character = Character.objects.select_for_update().get(pk=character.pk)
            msg = _apply(request, character, action, arg)
            character.full_clean(exclude=["portrait"])
            character.save()
    except SheetError as error:
        return _sheet_response(request, campaign, character, str(error), error=True)
    return _sheet_response(request, campaign, character, msg)


COUNTER_VERBS = {"contador_menos": "menos", "contador_mas": "mas", "contador_poner": "poner"}


def _counter_on_sheet(request, campaign, character, raw):
    """The campaign's counters on a sheet («contador_menos:<id>», «contador_mas:<id>», «contador_poner:<id>» with
    `valor`, or «contador_poner:<id>:<n>» from a pip or a step) and its hunger («comer» a ration, «comer_otra» thing,
    and the master's «pasa_dia» for the whole party)."""
    from .views_table import counter_change
    action, _, rest = raw.partition(":")
    try:
        with transaction.atomic():
            if action in ("comer", "comer_otra"):
                if not campaign.track_hunger or not counters.is_party_member(character):
                    raise SheetError("En esta campaña no se cuenta el hambre de esta ficha.")
                msg = counters.eat(character, campaign, ration=action == "comer")
            elif action == "pasa_dia":
                if not request.is_master:
                    raise PermissionDenied("Solo el máster hace pasar los días.")
                if not campaign.track_hunger:
                    raise SheetError("El hambre no está activada en esta campaña.")
                lines = counters.pass_day(campaign)
                msg = "Pasa un día. " + (" ".join(lines) if lines else "Todo el grupo había comido.")
            else:
                pk, _, inline = rest.partition(":")
                verb = COUNTER_VERBS.get(action)
                if verb is None or not pk.isdigit():
                    raise Http404("Acción desconocida.")
                counter = get_object_or_404(Counter, pk=int(pk), campaign=campaign, system="", active=True)
                if not counters.applies_to(counter, character) or not counters.can_see(counter, request.is_master):
                    raise Http404("Ese contador no va en esta ficha.")
                if not counters.can_change(counter, request.user, request.is_master, character):
                    raise PermissionDenied("Ese contador solo lo cambia el máster.")
                value = counter_change(counters.value_for(counter, character), verb + (f":{inline}" if inline else ""),
                                       request.POST.get("valor"))
                if value is None:
                    raise SheetError("Escribe un número.")
                before, after = counters.set_value(counter, character, value)
                msg = f"{counter.name}: {counters.describe(counter, before)} → {counters.describe(counter, after)}."
                reached = counters.notes_for(counter.levels, after)
                if reached and after != before:
                    msg += " " + " · ".join(reached)
    except (SheetError, ValueError) as error:
        return _sheet_response(request, campaign, character, str(error), error=True)
    return _sheet_response(request, campaign, character, msg)


def _portrait(request, campaign, character):
    """The portrait's URL: an image uploaded to the store by the picker, or a link. Empty removes it."""
    try:
        url = ImagenURLFormField(required=False).clean(request.POST.get("retrato", ""))
    except ValidationError:
        return _sheet_response(request, campaign, character, "Sube una imagen o pega su enlace (https://…).", error=True)
    keep_in_gallery(character)  # the one it wore stays among its portraits, with its framing
    character.portrait = url
    character.save(update_fields=["portrait"])
    keep_in_gallery(character)  # and so does the new one (or the same one, framed again)
    return _sheet_response(request, campaign, character, "Retrato cambiado." if url else "Retrato quitado.")


# ---- A character's pictures: several portraits (it wears one) and pictures of its story ----
SUBTITLE_MAX = 120
MAX_PICTURES = 30


def _base(url):
    """An image's address without its framing (#encuadre=…): the same picture, framed in any way."""
    return (url or "").split("#", 1)[0]


def keep_in_gallery(character):
    """The portrait it wears is one of its portraits: its row in the gallery keeps the same framing it wears (a new one
    if it was not there). So every portrait keeps its framing, worn or not."""
    if not character.portrait:
        return
    rows = list(character.images.filter(kind=CharacterImage.Kind.RETRATO))
    row = next((r for r in rows if _base(r.url) == _base(character.portrait)), None)
    if row is None:
        CharacterImage.objects.create(character=character, url=character.portrait, kind=CharacterImage.Kind.RETRATO,
                                      order=max((r.order for r in rows), default=-1) + 1)
    elif row.url != character.portrait:
        row.url = character.portrait
        row.save(update_fields=["url"])


def gallery_portraits(character):
    """Its portraits, the one it wears first (marked `worn`); the one it wears is always among them."""
    base = _base(character.portrait)
    rows = list(character.images.filter(kind=CharacterImage.Kind.RETRATO))
    if character.portrait and not any(_base(r.url) == base for r in rows):
        rows.append(CharacterImage(character=character, url=character.portrait, kind=CharacterImage.Kind.RETRATO, order=-1))
    for row in rows:
        row.worn = bool(base) and _base(row.url) == base
    return sorted(rows, key=lambda r: (not r.worn, r.order, r.pk or 0))


def _gallery(request, campaign, character, action, arg):
    """The gallery of the sheet: «galeria_retrato» adds a portrait (not worn yet), «galeria_historia» a picture of its
    story with its caption; «galeria_usar:id» wears one of its portraits (the one it wore stays, framed as it was) and
    «galeria_quitar:id» takes a picture away (not the portrait it wears)."""
    kinds = {"galeria_retrato": CharacterImage.Kind.RETRATO, "galeria_historia": CharacterImage.Kind.HISTORIA}
    if action in kinds:
        try:
            url = ImagenURLFormField(required=True).clean(request.POST.get("imagen", ""))
        except ValidationError:
            return _sheet_response(request, campaign, character, "Sube una imagen o pega su enlace (https://…).", error=True)
        if character.images.count() >= MAX_PICTURES:
            return _sheet_response(request, campaign, character, f"Como mucho {MAX_PICTURES} imágenes.", error=True)
        keep_in_gallery(character)
        rows = character.images.filter(kind=kinds[action])
        if any(_base(r.url) == _base(url) for r in rows):
            return _sheet_response(request, campaign, character, "Esa imagen ya está en su galería.", error=True)
        CharacterImage.objects.create(character=character, url=url, kind=kinds[action],
                                      caption=" ".join(request.POST.get("pie", "").split())[:200],
                                      order=max((r.order for r in rows), default=-1) + 1)
        return _sheet_response(request, campaign, character, "Imagen añadida a su galería.")
    row = get_object_or_404(CharacterImage, pk=arg, character=character)
    if action == "galeria_usar":
        if row.kind != CharacterImage.Kind.RETRATO:
            raise Http404("Solo se lleva un retrato.")
        keep_in_gallery(character)
        character.portrait = row.url
        character.save(update_fields=["portrait"])
        return _sheet_response(request, campaign, character, "Lleva otro retrato.")
    if action == "galeria_quitar":
        if row.kind == CharacterImage.Kind.RETRATO and _base(row.url) == _base(character.portrait):
            return _sheet_response(request, campaign, character, "Es el retrato que lleva: ponle otro antes de quitarlo.",
                                   error=True)
        row.delete()
        return _sheet_response(request, campaign, character, "Imagen quitada de su galería.")
    raise Http404("Acción desconocida.")


# ---------------------------------------------------------------------------
# Editar ficha (máster): anything on a sheet, with or without the rules
# ---------------------------------------------------------------------------

@campaign_member
def character_edit(request, campaign, pk):
    """The master changes whatever they want on a character or NPC sheet: identity, race and
    class (or new ones), level, XP, hit points, AC, AP, magic, scores, the armor worn; and can
    give it a unique weapon or an armor of their own. Only data that would break is refused."""
    master_only(request)
    character = character_in_campaign(campaign, pk, request.user)
    worn = character.equipped_armor
    data = (request.POST,) if request.method == "POST" else ()
    form = CharacterMasterForm(*data, instance=character, campaign=campaign)
    weapon_form = BespokeWeaponFields(*data[:1])
    armor_form = BespokeArmorFields(*data[:1])
    worn_form = None
    if worn:
        worn_form = EquippedArmorForm(*data[:1], initial={
            "worn_type": worn.armor_type.type, "worn_ap": worn.ap + worn.armor_type.ap,
            "worn_magic_ap": worn.magic_ap + worn.armor_type.magic_ap})
    forms_ = [f for f in (form, weapon_form, armor_form, worn_form) if f is not None]
    if request.method == "POST" and all(f.is_valid() for f in forms_):
        with transaction.atomic():
            character = form.save()
            if worn_form is not None:
                armor_type, _ = ArmorType.objects.get_or_create(type=worn_form.cleaned_data["worn_type"],
                                                                defaults={"ap": 0, "magic_ap": 0})
                worn.armor_type = armor_type
                worn.ap = worn_form.cleaned_data["worn_ap"] - armor_type.ap
                worn.magic_ap = worn_form.cleaned_data["worn_magic_ap"] - armor_type.magic_ap
                worn.save(update_fields=["armor_type", "ap", "magic_ap"])
            given = []
            if weapon_form.weapon_data():
                given.append(bespoke.give(character, bespoke.weapon(weapon_form.weapon_data(), campaign)).name)
            if armor_form.armor_data():
                given.append(bespoke.give(character, bespoke.armor(armor_form.armor_data(), campaign)).name)
        msg = f"Ficha de {character.name} guardada."
        if given:
            msg += " Lleva ahora " + names_text(given) + "."
        messages.success(request, msg)
        return redirect("sheet", campaign_id=campaign.pk, pk=character.pk)
    def score(key):
        value = form[key].value()
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    # The parts of the sheet, in the order of the page, for the index beside it.
    parts = [("identidad", "Identidad", "identidad"), ("campana", "En la campaña", "campana"),
             ("raza", "Raza y clase", "raza"), ("numeros", "Nivel, vida y defensas", "numeros"),
             ("caracteristicas", "Características", "caracteristicas"), ("equipo", "Armadura y armas", "equipo")]
    return render(request, "character_edit.html", {
        "campaign": campaign, "is_master": True, "character": character, "form": form, "weapon_form": weapon_form,
        "armor_form": armor_form, "worn_form": worn_form, "worn": worn, "parts": parts,
        "worn_ap": (worn.ap + worn.armor_type.ap) if worn else 0,
        "stats": [{"field": form[key], "abbr": rules.ABILITY_ABBR[key],
                   "mod": rules.ability_modifier(score(key)) if score(key) is not None else 0} for key in rules.ABILITY_KEYS],
        "score_max": rules.MASTER_MAX_SCORE,
        "new_race_open": bool(form["new_race"].value() or form["new_race"].errors or form["new_subrace"].value()),
        "new_class_open": bool(form["new_class"].value() or form["new_class"].errors or form["new_subclass"].value()),
        "weapon_open": bool(weapon_form.is_bound and (weapon_form.errors or weapon_form.data.get("weapon_name"))),
        "armor_open": bool(armor_form.is_bound and (armor_form.errors or armor_form.data.get("armor_name"))),
    })


# ---------------------------------------------------------------------------
# Creador de personajes: 6 steps with a Django form each; the draft is kept in
# the session. A player's character is «pendiente» until the master approves it.
# Masters also make NPCs with it (`npc`): same steps, no player, free scores and
# their own hit points if they want; the NPC is a template of the campaign.
# ---------------------------------------------------------------------------

STEPS = [gettext_noop("Raza y linaje"), gettext_noop("Clase"), gettext_noop("Características"), gettext_noop("Nombre, retrato y trasfondo"), gettext_noop("Equipo inicial"), gettext_noop("Habilidad única"), gettext_noop("Resumen")]
STEP_ICONS = ["raza", "clase", "caracteristicas", "identidad", "equipo", "habilidad", "resumen"]
STEP_INTROS = [
    gettext_noop("De dónde viene: su pueblo y, si lo tiene, su linaje. Cada uno da sus rasgos desde el nivel 1."),
    gettext_noop("Cómo pelea y qué sabe hacer. La clase decide su dado de golpe y su magia."),
    gettext_noop("Fuerza, Destreza, Constitución, Inteligencia, Sabiduría y Carisma: cuánto tiene de cada una."),
    gettext_noop("Quién es: su nombre, su cara y su historia."),
    gettext_noop("Con qué empieza: las armas y la armadura que lleva puestas."),
    gettext_noop("Lo que solo tiene este personaje en la campaña."),
    gettext_noop("Repásalo antes de crearlo. Puedes volver a cualquier paso."),
]
STEP_FORMS = [RaceStepForm, ClassStepForm, ScoresStepForm, IdentityStepForm, EquipmentStepForm, UniqueSkillStepForm]
LAST_STEP = len(STEPS) - 1
UNIQUE_SKILL_STEP = 5  # Aegis only


def hit_die(char_class):
    """Sides of the class hit die, read from its SRD description («Dado de puntos de golpe: 1d10…»)."""
    match = re.search(r"Dado de puntos de golpe: 1d(\d+)", (char_class.description if char_class else "") or "")
    return int(match.group(1)) if match else None


def first_level_hp(char_class, constitution):
    """At level 1: the maximum of the hit die plus the Constitution modifier (SRD), at least 1."""
    die = hit_die(char_class)
    return max(1, die + rules.ability_modifier(constitution)) if die else None


def npc_hp(char_class, constitution, level, aegis):
    """An NPC's hit points when the master leaves them empty: the class at level 1 (a d8 if the
    class does not say its die) and the average of each level above, at least 1 per level."""
    die = hit_die(char_class) or 8
    con = rules.ability_modifier(constitution)
    per_level = (rules.LEVEL_UP_HIT_DIE // 2 + 1) if aegis else (die // 2 + 1)
    return max(1, die + con) + (level - 1) * max(1, per_level + con)


WEAPON_FIELDS = [name for name in EquipmentStepForm.base_fields if name.startswith("weapon_")]
ARMOR_FIELDS = [name for name in EquipmentStepForm.base_fields if name.startswith("armor_")]


def _new_draft(npc=False):
    return {"method": "libre" if npc else "puntos", "scores": {key: 10 if npc else 8 for key in rules.ABILITY_KEYS},
            "weapons": [], "armor": None}


def _initial(draft, step):
    if step == 0:
        return {"race": OTHER if draft.get("race_custom") is not None else draft.get("race"),
                "subrace": OTHER if draft.get("subrace_custom") is not None else draft.get("subrace"),
                **(draft.get("race_custom") or {}), "subrace_name": draft.get("subrace_custom") or ""}
    if step == 1:
        return {"char_class": OTHER if draft.get("class_custom") is not None else draft.get("char_class"),
                "subclass": OTHER if draft.get("subclass_custom") is not None else draft.get("subclass"),
                **(draft.get("class_custom") or {}), "subclass_name": draft.get("subclass_custom") or ""}
    if step == 2:
        return {"method": draft.get("method", "puntos"), **draft.get("scores", {})}
    if step == 3:
        return {"name": draft.get("name", ""), "background": draft.get("background", ""), "player": draft.get("player"),
                "hp": draft.get("hp"), "level": draft.get("level") or 1, "ac": draft.get("ac"),
                "unique_person": "1" if draft.get("unique_person") else "0", "portrait": draft.get("portrait", "")}
    if step == 4:
        return {"weapons": draft.get("weapons", []), "armor": draft.get("armor"),
                **(draft.get("weapon_fields") or {}), **(draft.get("armor_fields") or {})}
    # The unique skill, back into its parts (rule, steps, how to run it at the table, counter) to go on writing it.
    return {"name": draft.get("skill_name", ""), **skill_fields(draft.get("skill_description", ""))}


def _keep_portrait(draft, form):
    """Keep the portrait's URL in the draft (the picker has already uploaded the image to the store).
    Called even when another field of the step is wrong, so the portrait is not lost."""
    cleaned = getattr(form, "cleaned_data", None) or {}
    if "portrait" in cleaned:
        draft["portrait"] = cleaned["portrait"] or ""


def _store(draft, step, form):
    data = form.cleaned_data
    # «Otra…»: its name (maybe empty, «Por concretar») instead of a choice of the catalog; None when one was chosen.
    if step == 0:
        draft["race"] = data["race"].pk if data.get("race") else None
        draft["subrace"] = data["subrace"].pk if data.get("subrace") else None
        draft["race_custom"] = ({"race_name": (data.get("race_name") or "").strip(), "race_speed": data.get("race_speed")}
                                if data.get("other_race") else None)
        draft["subrace_custom"] = (data.get("subrace_name") or "").strip() if data.get("other_subrace") else None
    elif step == 1:
        draft["char_class"] = data["char_class"].pk if data.get("char_class") else None
        draft["subclass"] = data["subclass"].pk if data.get("subclass") else None
        draft["class_custom"] = ({"class_name": (data.get("class_name") or "").strip(), "class_magic": data.get("class_magic")}
                                 if data.get("other_class") else None)
        draft["subclass_custom"] = (data.get("subclass_name") or "").strip() if data.get("other_subclass") else None
    elif step == 2:
        draft["method"], draft["scores"] = data["method"], form.scores()
        draft["scores_done"] = True  # chosen, not only the start (the guide's tick)
    elif step == 3:
        draft["name"], draft["background"] = data["name"].strip(), data["background"]
        if "player" in form.fields:
            draft["player"] = data["player"].pk if data.get("player") else None
        for name in IdentityStepForm.NPC_ONLY:
            if name in form.fields:
                draft[name] = data.get(name)
        _keep_portrait(draft, form)
    elif step == 4:
        draft["weapons"] = [item.pk for item in data["weapons"]]
        draft["armor"] = data["armor"].pk if data.get("armor") else None
        if "weapon_name" in form.fields:
            draft["weapon_fields"] = {name: data.get(name) for name in WEAPON_FIELDS}
            draft["armor_fields"] = {name: data.get(name) for name in ARMOR_FIELDS}
            draft["bespoke_weapon"], draft["bespoke_armor"] = form.weapon_data(), form.armor_data()
    elif step == 5:
        draft["skill_name"], draft["skill_description"] = data["name"].strip(), data["description"].strip()


def npc_tiers(campaign):
    """What the campaign's own NPCs are like, class by class. In a campaign like Infinity Blade the classes of its NPCs
    are tiers (Tropa, Veterano, Élite, Jefe, Inmortal…): for each one, how many there are and their range of level, hit
    points, AC and AP; and its typical NPC (the middle value of each), the start the creator offers for a new one."""
    templates = list(Character.objects.filter(campaigns=campaign, is_npc=True, template__isnull=True, char_class__isnull=False)
                     .only("pk", "char_class_id", "level", "hp", "ac", "ap_bonus", *rules.ABILITY_KEYS))
    worn = {row["item__inventory__character"]: row["ap"] + row["armor_type__ap"] for row in Armor.objects.filter(
        equipped=True, item__inventory__character__in=templates).values("item__inventory__character", "ap", "armor_type__ap")}
    by_class = {}
    for npc in templates:
        by_class.setdefault(npc.char_class_id, []).append(npc)

    def span(values):
        return str(min(values)) if min(values) == max(values) else f"{min(values)}–{max(values)}"

    def middle(values):
        return sorted(values)[len(values) // 2]

    tiers = {}
    for class_id, rows in by_class.items():
        levels, hps, acs = [n.level for n in rows], [n.hp for n in rows], [n.ac for n in rows]
        aps = [max(0, worn.get(n.pk, 0) + n.ap_bonus) for n in rows]
        tiers[class_id] = {"n": len(rows), "level": span(levels), "hp": span(hps), "ac": span(acs), "ap": span(aps),
                           "typical": {"level": middle(levels), "hp": middle(hps), "ac": middle(acs)},
                           "scores": {key: middle([getattr(n, key) for n in rows]) for key in rules.ABILITY_KEYS}}
    return tiers


def standard_order(char_class):
    """The characteristics from the one a class needs most to the one it needs least, for «Repartir por mí» with the
    standard array: its main characteristic, then Constitution and Destreza, then the rest."""
    first = rules.ability_from_name(char_class.primary_ability) if char_class else None
    order = [first, "constitution", "dexterity", "wisdom", "charisma", "intelligence", "strength"]
    return [key for i, key in enumerate(order) if key and key not in order[:i]]


def step_done(draft, npc=False):
    """Whether each step of the creator has what it needs, for the ticks of the guide."""
    scores_ok = bool(draft.get("scores_done")) and ScoresStepForm(_initial(draft, 2), free=npc).is_valid()
    return [bool(draft.get("race") or draft.get("race_custom") is not None),
            bool(draft.get("char_class") or draft.get("class_custom") is not None),
            scores_ok, bool(draft.get("name")),
            bool(draft.get("weapons") or draft.get("armor") or draft.get("bespoke_weapon") or draft.get("bespoke_armor")),
            bool(draft.get("skill_name")), False]


def draft_problems(draft, npc=False, aegis=True):
    """What is still missing before the character can be sent, as (step, message)."""
    problems = []
    for step, form in [(0, RaceStepForm(_initial(draft, 0), npc=npc)), (1, ClassStepForm(_initial(draft, 1), npc=npc, aegis=aegis)),
                       (2, ScoresStepForm(_initial(draft, 2), free=npc))]:
        if not form.is_valid():
            problems += [(step, message) for errors in form.errors.values() for message in errors]
    if not draft.get("name"):
        problems.append((3, "Falta el nombre."))
    return problems


def _step_url(campaign, step, npc=False):
    return reverse("npc_creator" if npc else "creator", args=[campaign.pk]) + f"?paso={rules.clamp(step, 0, LAST_STEP)}"


def _form_kwargs(form_class, campaign, is_master, npc):
    if form_class is IdentityStepForm:
        return {"campaign": campaign, "is_master": is_master, "npc": npc}
    if form_class is ScoresStepForm:
        return {"free": npc}
    if form_class is ClassStepForm:
        return {"npc": npc, "aegis": campaign.is_aegis}  # the classes of Aegis only in its campaigns
    if form_class is EquipmentStepForm:
        return {"npc": npc, "campaign": campaign}  # the general catalog and the campaign's own pieces
    if form_class is RaceStepForm:
        return {"npc": npc}
    return {}


def _target_step(going, step, skipped):
    """Where a button sends: «siguiente», «atras» or a step of the list on top («paso-3»)."""
    if going and going.startswith("paso-") and going[5:].isdigit():
        target = rules.clamp(int(going[5:]), 0, LAST_STEP)
        return target + 1 if target in skipped else target
    target = step - 1 if going == "atras" else step + 1
    if target in skipped:
        target += -1 if going == "atras" else 1
    return target


def choice_cards(campaign, npc, chosen_race="", chosen_subrace="", chosen_class="", chosen_subclass=""):
    """The races (with their lineages) and the classes (with their subclasses) as the creator's cards, the chosen ones
    checked: for the creator and for a player correcting what the master rejected (character_answers)."""
    catalog = {} if npc else {"bespoke": False}
    # Races and classes as cards, with what they give at level 1 (shown when chosen). A master's NPC sees first the
    # races and classes made for this campaign's NPCs (its kinds and its tiers), with how its NPCs use them.
    race_list = list(Race.objects.filter(**catalog).prefetch_related(
        Prefetch("subraces", queryset=Subrace.objects.filter(**catalog).order_by("name"))).order_by("name"))
    class_list = list(CharacterClass.objects.filter(**catalog, **({} if campaign.is_aegis else {"aegis_only": False}))
                      .prefetch_related(Prefetch("subclasses", queryset=Subclass.objects.filter(**catalog).order_by("name")))
                      .order_by("name"))
    race_gifts, class_gifts = {}, {}
    for t in RaceAbility.objects.filter(race__in=race_list, level_required__lte=1).select_related("ability"):
        race_gifts.setdefault(t.race_id, []).append(t.ability.name)
    for t in ClassAbility.objects.filter(char_class__in=class_list, level_required__lte=1).select_related("ability"):
        class_gifts.setdefault(t.char_class_id, []).append(t.ability.name)
    npcs_by_race = {}
    tiers = npc_tiers(campaign) if npc else {}
    if npc:
        npcs_by_race = dict(Character.objects.filter(campaigns=campaign, is_npc=True, template__isnull=True)
                            .values_list("race").annotate(n=Count("id")).order_by())
    races = [{"race": r, "checked": str(r.pk) == chosen_race, "gifts": race_gifts.get(r.pk, []), "npcs": npcs_by_race.get(r.pk, 0),
              "subraces": [{"subrace": s, "checked": str(s.pk) == chosen_subrace} for s in r.subraces.all()]} for r in race_list]
    classes = [{"c": c, "die": hit_die(c), "checked": str(c.pk) == chosen_class, "gifts": class_gifts.get(c.pk, []),
                "tier": tiers.get(c.pk),
                "subclasses": [{"subclass": sc, "checked": str(sc.pk) == chosen_subclass} for sc in c.subclasses.all()]}
               for c in class_list]
    if npc:
        # The campaign's kinds and tiers first: the ones its NPCs use, the most used first.
        own_races = sorted((r for r in races if r["race"].bespoke or r["npcs"]), key=lambda r: -r["npcs"])
        race_groups = [g for g in [(gettext_noop("Los de tus PNJ"), own_races),
                                   (gettext_noop("Razas del reglamento"), [r for r in races if r not in own_races])] if g[1]]
        own_classes = sorted((c for c in classes if c["c"].bespoke or c["tier"]),
                             key=lambda c: (c["tier"] or {}).get("typical", {}).get("level", 99))
        class_groups = [g for g in [(gettext_noop("Los rangos de tus PNJ"), own_classes),
                                    (gettext_noop("Clases del reglamento"), [c for c in classes if c not in own_classes])] if g[1]]
    else:
        race_groups, class_groups = [("", races)], [("", classes)]
    return {"races": races, "race_groups": race_groups, "classes": classes, "class_groups": class_groups, "tiers": tiers}


def _answer_initial(character):
    """The character's race, lineage, class and subclass as the creator's forms take them: one written by hand is
    «otra» with its name."""
    initial = {}
    for field, name_field in (("race", "race_name"), ("subrace", "subrace_name"), ("char_class", "class_name"),
                              ("subclass", "subclass_name")):
        part = getattr(character, field)
        if part is None:
            initial[field] = ""
        elif part.bespoke:
            initial[field], initial[name_field] = OTHER, part.name
        else:
            initial[field] = str(part.pk)
    initial["race_speed"] = character.race.speed
    initial["class_magic"] = character.char_class.magic
    return initial


@campaign_member
def character_answers(request, campaign, pk):
    """Its player changes the race, lineage, class and subclass of their character, with the creator's cards and its
    «Otra…»: after a master rejected what they wrote by hand, or while it waits. Something written by hand again goes
    to the masters to review; only choices of the list make the sheet final."""
    character = get_object_or_404(Character.objects.select_related("race", "subrace", "char_class", "subclass"),
                                  pk=pk, campaigns=campaign)
    if not can_edit_character(request.user, character, campaign):
        raise PermissionDenied("Esta ficha no es tuya.")
    if not (request.is_master or character.answers_review):
        messages.info(request, f"La raza y la clase de {character.name} ya son definitivas: pídele al máster si quieres cambiarlas.")
        return redirect("sheet", campaign_id=campaign.pk, pk=character.pk)
    data = request.POST if request.method == "POST" else _answer_initial(character)
    race_form, class_form = RaceStepForm(data), ClassStepForm(data, aegis=campaign.is_aegis)
    if request.method == "POST" and race_form.is_valid() and class_form.is_valid():
        by_player = not request.is_master
        r, c = race_form.cleaned_data, class_form.cleaned_data
        with transaction.atomic():
            if r["other_race"]:
                character.race = bespoke.race(r.get("race_name"), r.get("race_speed"), by_player)
            else:
                character.race = r["race"]
            if r["other_subrace"]:
                character.subrace = bespoke.subrace(character.race, r.get("subrace_name"), by_player)
            else:
                character.subrace = r.get("subrace")
            if c["other_class"]:
                character.char_class = bespoke.char_class(c.get("class_name"), c.get("class_magic"), by_player)
            else:
                character.char_class = c["char_class"]
            if c["other_subclass"]:
                character.subclass = bespoke.subclass(character.char_class, c.get("subclass_name"), by_player)
            else:
                character.subclass = c.get("subclass")
            character.save(update_fields=["race", "subrace", "char_class", "subclass"])
            if by_player and notifications.own_answers(character):
                notifications.ask_review_of_answers(campaign, character, request.user, "al actualizar su ficha")
                messages.success(request, f"Ficha de {character.name} actualizada: el máster revisará lo que has escrito a mano.")
            else:
                character.answers_review, character.answers_note = Character.AnswersReview.DEFINITIVA, ""
                character.save(update_fields=["answers_review", "answers_note"])
                if by_player:
                    who = request.user.get_short_name() or request.user.username
                    notifications.notify_masters(campaign, f"{who} ha actualizado la raza y la clase de {character.name} con "
                                                           "las de la lista.", notifications.sheet_url(campaign, character),
                                                 but=request.user)
                messages.success(request, f"Ficha de {character.name} actualizada.")
        return redirect("sheet", campaign_id=campaign.pk, pk=character.pk)

    def picked(form, name):
        return OTHER if name in form.other else str(form.data.get(name, "") or "")
    chosen = {"chosen_race": picked(race_form, "race"), "chosen_subrace": picked(race_form, "subrace"),
              "chosen_class": picked(class_form, "char_class"), "chosen_subclass": picked(class_form, "subclass")}
    cards = choice_cards(campaign, False, chosen["chosen_race"], chosen["chosen_subrace"], chosen["chosen_class"],
                         chosen["chosen_subclass"])
    return render(request, "character_answers.html", {
        "campaign": campaign, "character": character, "is_master": request.is_master, "npc": False,
        "race_form": race_form, "class_form": class_form, "other": OTHER, "subclass_level": rules.SUBCLASS_LEVEL,
        "answers": notifications.answers_text(notifications.own_answers(character)), **chosen, **cards,
    })


@campaign_member
def creator(request, campaign):
    return _creator(request, campaign, npc=False)


@campaign_member
def npc_creator(request, campaign):
    """The same creator, for a master's NPC."""
    master_only(request)
    return _creator(request, campaign, npc=True)


def _creator(request, campaign, npc):
    key = ("creador-pnj:" if npc else "creador:") + str(campaign.pk)
    draft = request.session.get(key) or _new_draft(npc)
    try:
        step = rules.clamp(int(request.POST.get("paso", request.GET.get("paso", 0))), 0, LAST_STEP)
    except ValueError:
        step = 0
    is_master = campaign.is_master(request.user)
    going = request.POST.get("ir")
    jumping = bool(going and going.startswith("paso-"))
    form = None
    skipped = set() if campaign.is_aegis else {UNIQUE_SKILL_STEP}  # an Aegis rule
    if step in skipped:
        return redirect(_step_url(campaign, step + 1, npc))
    if request.method == "POST" and going == "empezar":
        request.session[key] = _new_draft(npc)
        return redirect(_step_url(campaign, 0, npc))
    if step < LAST_STEP:
        form_class = STEP_FORMS[step]
        kwargs = _form_kwargs(form_class, campaign, is_master, npc)
        if request.method == "POST":
            form = form_class(request.POST, **kwargs)
            if form.is_valid():
                _store(draft, step, form)
            elif step == 3:
                _keep_portrait(draft, form)
            # Going back or jumping to another step keeps what is valid and leaves the rest.
            if form.is_valid() or going == "atras" or jumping:
                request.session[key] = draft
                return redirect(_step_url(campaign, _target_step(going, step, skipped), npc))
        else:
            initial = _initial(draft, step)
            if npc and step == 3 and "level" not in draft:
                tier = npc_tiers(campaign).get(draft.get("char_class"))
                if tier:
                    initial.update(tier["typical"])
            form = form_class(initial=initial, **kwargs)
    elif request.method == "POST":
        if going == "atras" or jumping:
            return redirect(_step_url(campaign, _target_step(going, step, skipped), npc))
        if not draft_problems(draft, npc, campaign.is_aegis):
            character = _create_character(request, campaign, draft, npc)
            request.session.pop(key, None)
            if npc:
                messages.success(request, f"PNJ creado: {character.name}. Está en los PNJ de la campaña y en las plantillas, "
                                          "para copiarlo las veces que quieras.")
            elif character.status == Character.Status.PENDIENTE:
                messages.success(request, f"{character.name} está pendiente: el máster lo aprobará o lo rechazará.")
            else:
                messages.success(request, f"{character.name} se ha unido al grupo.")
            return redirect("characters", campaign_id=campaign.pk)
    request.session[key] = draft
    return render(request, "creator.html", _creator_context(request, campaign, draft, step, form, is_master, npc))


def _creator_context(request, campaign, draft, step, form, is_master, npc=False):
    bound = form is not None and form.is_bound
    race = Race.objects.filter(pk=draft.get("race")).first()
    subrace = Subrace.objects.filter(pk=draft.get("subrace")).first()
    char_class = CharacterClass.objects.filter(pk=draft.get("char_class")).first()
    scores = {**{key: 8 for key in rules.ABILITY_KEYS}, **(draft.get("scores") or {})}
    method = draft.get("method", "libre" if npc else "puntos")
    if bound and step == 2:
        # Show what was typed, even if it was not valid.
        method = form.data.get("method", method)
        for key in rules.ABILITY_KEYS:
            if str(form.data.get(key, "")).isdigit():
                scores[key] = int(form.data[key])
    # What is checked: the data sent back with its errors, or the draft («otra» for a race or class written by hand).
    initial0, initial1 = _initial(draft, 0), _initial(draft, 1)
    def picked(name, initial, at_step):
        if bound and step == at_step:
            return OTHER if name in getattr(form, "other", ()) else str(form.data.get(name, ""))
        return str(initial.get(name) or "")
    chosen_race, chosen_subrace = picked("race", initial0, 0), picked("subrace", initial0, 0)
    chosen_class, chosen_subclass = picked("char_class", initial1, 1), picked("subclass", initial1, 1)
    chosen_weapons = [str(pk) for pk in (form.data.getlist("weapons") if bound and step == 4 else draft.get("weapons", []))]
    chosen_armor = str(form.data.get("armor", "")) if bound and step == 4 else str(draft.get("armor") or "")
    armor = Item.objects.filter(pk=draft.get("armor")).select_related("armor__armor_type").first()
    spent = rules.point_buy_spent(v for v in scores.values() if v in rules.POINT_BUY_COST)
    # Players never see the pieces, races and classes a master made by hand, nor the hidden pieces (game rule 28).
    catalog = {} if npc else {"bespoke": False}
    pieces = {} if npc else {"bespoke": False, "hidden": False}
    weapon_choices = []
    for item in (Item.objects.filter(weapon__isnull=False, template__isnull=True, **pieces)
                 .select_related("weapon").prefetch_related("weapon__attacks__dice").order_by("name")):
        damage = ", ".join(" + ".join(f"{d.amount}d{d.sides}" for d in a.dice.all() if not d.per_extra_level) or str(a.extra)
                           for a in item.weapon.attacks.all())
        weapon_choices.append({"item": item, "damage": damage, "checked": str(item.pk) in chosen_weapons})
    level = (draft.get("level") or 1) if npc else 1
    if bound and step == 3 and npc and str(form.data.get("level", "")).isdigit():
        level = int(form.data["level"])
    bespoke_armor = draft.get("bespoke_armor") if npc else None
    if bespoke_armor:
        max_ap = bespoke_armor["ap"]
    else:
        max_ap = (armor.armor.ap + armor.armor.armor_type.ap) if armor else 0
    if npc:
        hp = draft.get("hp") or npc_hp(char_class, scores["constitution"], level, campaign.is_aegis)
    else:
        hp = first_level_hp(char_class, scores["constitution"])
    done = step_done(draft, npc)
    steps = [{"n": i, "num": num, "label": label, "current": i == step, "icon": STEP_ICONS[i], "done": done[i]}
             for num, (i, label) in enumerate(((i, label) for i, label in enumerate(STEPS)
                                               if campaign.is_aegis or i != UNIQUE_SKILL_STEP), start=1)]
    cards = choice_cards(campaign, npc, chosen_race, chosen_subrace, chosen_class, chosen_subclass)
    races, race_groups, classes, class_groups, tiers = (cards[k] for k in ("races", "race_groups", "classes", "class_groups", "tiers"))
    tier = tiers.get(char_class.pk) if char_class else None
    subclass = Subclass.objects.filter(pk=draft.get("subclass")).first()
    race_custom, class_custom = draft.get("race_custom"), draft.get("class_custom")
    return {
        "campaign": campaign, "is_master": is_master, "step": step, "form": form, "draft": draft, "npc": npc,
        "steps": steps, "current_step": next(s for s in steps if s["current"]), "intro": STEP_INTROS[step],
        "steps_done": sum(1 for s in steps[:-1] if s["done"]), "steps_total": len(steps) - 1,
        "last_step": LAST_STEP,
        "races": races, "race_groups": race_groups, "class_groups": class_groups, "tier": tier,
        "standard_order": ",".join(standard_order(char_class)),
        "race": race, "subrace": subrace,
        # «Otra…»: its name, or «Por concretar» while it has none; "" when one of the list was chosen.
        "race_custom": (race_custom.get("race_name") or bespoke.PENDING) if race_custom is not None else "",
        "subrace_custom": (draft.get("subrace_custom") or bespoke.PENDING) if draft.get("subrace_custom") is not None else "",
        "chosen_race": chosen_race, "chosen_subrace": chosen_subrace, "chosen_class": chosen_class,
        "chosen_subclass": chosen_subclass, "other": OTHER, "subclass_level": rules.SUBCLASS_LEVEL,
        "race_traits": RaceAbility.objects.filter(race=race, level_required__lte=1).select_related("ability") if race else [],
        "subrace_traits": SubraceAbility.objects.filter(subrace=subrace, level_required__lte=1).select_related("ability") if subrace else [],
        "classes": classes,
        "char_class": char_class, "hit_die": hit_die(char_class),
        "class_custom": (class_custom.get("class_name") or bespoke.PENDING) if class_custom is not None else "",
        "subclass": subclass,
        "subclass_custom": (draft.get("subclass_custom") or bespoke.PENDING) if draft.get("subclass_custom") is not None else "",
        "class_traits": ClassAbility.objects.filter(char_class=char_class, level_required__lte=1).select_related("ability") if char_class else [],
        "method": method,
        "stats": [{"key": key, "abbr": rules.ABILITY_ABBR[key], "label": ScoresStepForm.base_fields[key].label,
                   "value": scores[key], "mod": rules.ability_modifier(scores[key])} for key in rules.ABILITY_KEYS],
        "score_min": 1 if npc else 3, "score_max": 30 if npc else 20,
        "points_left": rules.POINT_BUY_TOTAL - spent, "points_total": rules.POINT_BUY_TOTAL, "points_spent": spent,
        "tier_scores_json": json.dumps(tier["scores"]) if tier else "",
        "standard": rules.STANDARD_ARRAY, "point_costs": sorted(rules.POINT_BUY_COST.items()),
        "weapon_choices": weapon_choices,
        # A master's NPC sees the catalog's weapons and, apart, the ones made for other NPCs (many, folded).
        "catalog_weapons": [w for w in weapon_choices if not w["item"].bespoke],
        "bespoke_weapons": [w for w in weapon_choices if w["item"].bespoke],
        "bespoke_weapon_chosen": any(w["checked"] for w in weapon_choices if w["item"].bespoke),
        "armor_choices": [{"item": i, "checked": str(i.pk) == chosen_armor}
                          for i in Item.objects.filter(armor__isnull=False, template__isnull=True, **pieces)
                          .select_related("armor__armor_type").order_by("name")],
        "no_armor": not chosen_armor,
        "weapons": Item.objects.filter(pk__in=draft.get("weapons", [])).order_by("name"), "armor": armor,
        "bespoke_weapon": draft.get("bespoke_weapon") if npc else None, "bespoke_armor": bespoke_armor,
        "level": level, "max_ap": max_ap, "hp": hp,
        "ac": (draft.get("ac") if npc else None) or 10 + rules.ability_modifier(scores["dexterity"]),
        "player": None if npc else (User.objects.filter(pk=draft.get("player")).first() if is_master else request.user),
        "problems": draft_problems(draft, npc, campaign.is_aegis) if step == LAST_STEP else [],
        "portrait_url": draft.get("portrait", ""),
    }


@transaction.atomic
def _create_character(request, campaign, draft, npc=False):
    is_master = campaign.is_master(request.user)
    # A race, lineage, class or subclass written by hand («Otra…»): made now, kept out of the players' lists. A player's
    # waits for the master to give it its rules (and its name, if it had none: «Por concretar»).
    race_custom, class_custom, by_player = draft.get("race_custom"), draft.get("class_custom"), not is_master
    race = (bespoke.race(race_custom.get("race_name"), race_custom.get("race_speed"), by_player) if race_custom is not None
            else Race.objects.get(pk=draft["race"]))
    char_class = (bespoke.char_class(class_custom.get("class_name"), class_custom.get("class_magic"), by_player)
                  if class_custom is not None else CharacterClass.objects.get(pk=draft["char_class"]))
    if draft.get("subrace_custom") is not None:
        subrace_id = bespoke.subrace(race, draft["subrace_custom"], by_player).pk
    else:
        subrace_id = None if race_custom is not None else draft.get("subrace")
    if draft.get("subclass_custom") is not None:
        subclass_id = bespoke.subclass(char_class, draft["subclass_custom"], by_player).pk
    else:
        subclass_id = None if class_custom is not None else draft.get("subclass")
    scores = draft["scores"]
    level = (draft.get("level") or 1) if npc else 1
    if npc:
        player = None  # an NPC template of the campaign
        hp = draft.get("hp") or npc_hp(char_class, scores["constitution"], level, campaign.is_aegis)
        ac = draft.get("ac") or 10 + rules.ability_modifier(scores["dexterity"])
    else:
        player = User.objects.filter(pk=draft.get("player")).first() if is_master else request.user
        hp = first_level_hp(char_class, scores["constitution"]) or 1
        ac = 10 + rules.ability_modifier(scores["dexterity"])
    character = Character.objects.create(
        name=draft["name"], race=race, subrace_id=subrace_id, char_class=char_class, subclass_id=subclass_id,
        player=player, is_npc=npc, level=level, xp=rules.XP_THRESHOLDS[level - 1],
        status=Character.Status.APROBADO if is_master else Character.Status.PENDIENTE,
        hp=hp, temp_hp=hp, ac=ac, unique_person=bool(npc and draft.get("unique_person")),
        background=draft.get("background", ""), portrait=draft.get("portrait", ""), **scores,
    )
    character.campaigns.add(campaign)
    if draft.get("skill_name") and campaign.is_aegis:
        # The unique skill waits for a master, unless a master is creating the character.
        skill = UniqueSkill(character=character)
        if is_master:
            skill.approve(draft["skill_name"], draft["skill_description"])
        else:
            skill.propose(draft["skill_name"], draft["skill_description"])
            skill.save()
    for pk in draft.get("weapons", []) + ([draft["armor"]] if draft.get("armor") else []):
        template = Item.objects.filter(pk=pk, template__isnull=True).first()
        if template is None or ((template.bespoke or template.hidden) and not npc):
            continue
        bespoke.give(character, template)
    if npc and draft.get("bespoke_weapon"):
        bespoke.give(character, bespoke.weapon(draft["bespoke_weapon"], campaign))
    if npc and draft.get("bespoke_armor"):
        bespoke.give(character, bespoke.armor(draft["bespoke_armor"], campaign))  # worn instead of a catalog armor
    character.temp_ap = character.max_ap
    character.magic_points = character.magic_points_max  # what the class gives at its level, full
    fields = ["temp_ap", "magic_points"]
    if not is_master:
        # A player's: the masters are told, with what was written by hand and the unique skill proposed. What was
        # written by hand is provisional (they play with it) until a master reviews it.
        answers = notifications.own_answers(character)
        if answers:
            character.answers_review = Character.AnswersReview.PENDIENTE
            fields.append("answers_review")
        who = request.user.get_short_name() or request.user.username
        text = [f"{who} ha creado a {character.name}: espera tu aprobación."]
        if answers:
            text.append(f"Ha escrito a mano {notifications.answers_text(answers)}.")
        if draft.get("skill_name") and campaign.is_aegis:
            text.append(f"Propone la habilidad única «{draft['skill_name']}».")
        notifications.notify_masters(campaign, " ".join(text), notifications.sheet_url(campaign, character), but=request.user)
    character.save(update_fields=fields)
    return character


# ---------------------------------------------------------------------------
# Subir de nivel: the master gives XP, and once it reaches the next level the
# player (or a master) goes up from the sheet, one level at a time, choosing what
# that level gives with the campaign's ruleset (rules.py): hit points, the subclass,
# the ability score improvement or a feat at the feat levels, and in the SRD new
# spells. Magic points follow the class and level in both.
# ---------------------------------------------------------------------------

class LevelUpError(Exception):
    """The level cannot be saved: nothing is changed and the message is shown."""


def level_up_plan(character, campaign):
    """What going up to the next level gives `character` with the campaign's ruleset,
    and what there is to choose."""
    level, ruleset, char_class = character.level + 1, campaign.ruleset, character.char_class
    aegis = ruleset == rules.AEGIS
    features = []
    for label, link_model, field, source in granted_sources(character):
        for link in link_model.objects.filter(**{field: source}, level_required=level).select_related("ability"):
            features.append({"source": f"{label} · {source.name}", "ability": link.ability})
    subclasses = []
    # From level 3 without one: the class's subclasses, or «Otra subclase» written by hand (even a class with none).
    subclass_level = level >= rules.SUBCLASS_LEVEL and character.subclass_id is None
    if subclass_level:
        for subclass in character.char_class.subclasses.filter(bespoke=False).order_by("name"):
            links = SubclassAbility.objects.filter(subclass=subclass, level_required__lte=level).select_related("ability")
            subclasses.append({"subclass": subclass, "features": [link.ability for link in links.order_by("level_required", "ability__name")]})
    feat_level = rules.is_feat_level(level, ruleset, char_class.name)
    feats = []
    if feat_level:
        # Feats it does not have yet, and no unique feat another character of its campaigns has (game rule 6).
        held, campaigns = character.all_ability_ids(), list(character.campaigns.all())
        feats = [feat for feat in Ability.objects.filter(feat=True, feat_min_level__lte=level).exclude(pk__in=held).order_by("name")
                 if not (feat.unique and unique_ability_conflicts(character, campaigns, [feat.pk]))]
    magic = max(0, rules.class_magic_points(char_class.magic, level) + character.magic_points_bonus)
    # SRD: new spells from the class list, as many as its table adds, up to the highest slot.
    new_cantrips, new_spells, spells, max_slot = 0, 0, [], 0
    if not aegis:
        new_cantrips, new_spells = rules.srd_new_spells(char_class.name, level)
        max_slot = rules.highest_slot(char_class.magic, level)
        candidates = (char_class.spells.for_campaign(campaign).filter(level__lte=max_slot)
                      .exclude(pk__in=character.spells.values("pk")))
        if not new_cantrips:
            candidates = candidates.exclude(level=0)
        if not new_spells:
            candidates = candidates.filter(level=0)
        spells = list(candidates.order_by("level", "name"))
    return {
        "level": level, "ruleset": ruleset, "aegis": aegis, "con": character.modifier("con"),
        # Aegis: the 1d4 typed by the player. SRD: the class hit die (None if its description does not say).
        "die": rules.LEVEL_UP_HIT_DIE if aegis else hit_die(char_class),
        "features": features, "subclasses": subclasses, "subclass_level": subclass_level, "feat_level": feat_level, "feats": feats,
        "magic_before": character.magic_points_max, "magic_after": magic,
        "spells": spells, "new_cantrips": new_cantrips, "new_spells": new_spells, "max_slot": max_slot,
    }


@transaction.atomic
def apply_level_up(character_pk, level, form):
    """Save one level up with the form's choices and return the message for the sheet."""
    character = Character.objects.select_for_update().select_related("char_class").get(pk=character_pk)
    if character.level + 1 != level or not character.can_level_up:
        raise LevelUpError(f"{character.name} ya no puede subir al nivel {level}.")
    data, old_level, old_con = form.cleaned_data, character.level, character.modifier("con")
    done = []
    increases = form.increases()
    for key, points in increases.items():
        setattr(character, key, getattr(character, key) + points)
    if increases:
        done.append(" y ".join(f"{rules.ABILITY_ABBR[key]} +{points}" for key, points in increases.items()))
    feat = form.feat()
    if feat is not None:
        done.append(f"dote {feat.name}")
    if data.get("subclass"):
        character.subclass = data["subclass"]
        done.append(f"subclase {character.subclass.name}")
    elif form.other_subclass() is not None:
        character.subclass = bespoke.subclass(character.char_class, form.other_subclass(), getattr(form, "by_player", False))
        done.append(f"subclase {character.subclass.name}")
    magic_before = character.magic_points_max
    character.level = level
    # The new level's magic points: the maximum and the current ones go up the same.
    magic_after = character.magic_points_max
    character.magic_points = rules.clamp(character.magic_points + magic_after - magic_before, 0, magic_after)

    con = character.modifier("con")
    if "hp_roll" in form.fields:  # Aegis: the 1d4 rolled at the table
        gain = rules.level_up_hit_points(data["hp_roll"], con)
        how = f"1d{rules.LEVEL_UP_HIT_DIE}: {data['hp_roll']}, Constitución {con:+d}"
    elif "hp_gain" in form.fields:  # SRD, a class whose hit die is unknown
        gain, how = data["hp_gain"], "a mano"
    else:  # SRD: the class hit die, fixed or rolled here
        die, fixed = form.plan["die"], data["hp_method"] == "fijo"
        result = rules.fixed_hit_points(die) if fixed else secrets.randbelow(die) + 1
        gain = rules.level_up_hit_points(result, con)
        how = f"{'valor fijo' if fixed else f'tirada 1d{die}:'} {result}, Constitución {con:+d}"
    # A new Constitution modifier counts for the levels already had too (SRD).
    if con != old_con:
        gain += (con - old_con) * old_level
        how += f", {(con - old_con) * old_level:+d} por la Constitución de los niveles anteriores"
    before = character.hp
    character.hp += gain
    change_hp(character, gain)
    try:
        # Unique abilities (game rule 6): the new level, subclass or feat may grant one.
        character.full_clean(exclude=["portrait"])
        character.save()
        if feat is not None:
            row = CharacterAbility(character=character, ability=feat)
            row.full_clean()
            row.save()
    except ValidationError as error:
        raise LevelUpError(" ".join(error.messages))
    spells = list(data.get("spells") or [])
    if spells:
        character.spells.add(*spells)
        done.append("conjuros: " + names_text(spell.name for spell in spells))

    msg = f"{character.name} sube al nivel {level}. Vida máxima {before} → {character.hp} ({how})."
    if magic_after != magic_before:
        msg += f" Puntos de magia máximos {magic_before} → {magic_after}."
    if done:
        text = "; ".join(done)
        msg += f" {text[0].upper()}{text[1:]}."
    if character.can_level_up:
        msg += f" Todavía puede subir al nivel {level + 1}."
    return msg


@campaign_member
def level_up(request, campaign, pk):
    """The «Subir de nivel» screen. Players level up their own characters; masters, any in their campaign."""
    character = character_in_campaign(campaign, pk, request.user)
    if not can_edit_character(request.user, character, campaign):
        raise PermissionDenied("Esta ficha no es tuya.")
    sheet_url = reverse("sheet", args=[campaign.pk, character.pk])
    if not character.can_level_up:
        next_xp = rules.xp_for_next_level(character.level)
        messages.error(request, f"{character.name} está en el nivel {character.level}"
                       + (f" y necesita {next_xp} XP para el siguiente: tiene {character.xp}." if next_xp else ", el máximo."))
        return redirect(sheet_url)
    plan = level_up_plan(character, campaign)
    form = LevelUpForm(request.POST if request.method == "POST" else None, character=character, plan=plan)
    form.by_player = not request.is_master  # a subclass written by hand waits for the master
    if request.method == "POST":
        # The choices were made for one level: if it is done already (sent twice), do not repeat them.
        if request.POST.get("nivel") != str(plan["level"]):
            messages.error(request, f"{character.name} ya está en el nivel {character.level}.")
            return redirect(sheet_url)
        if form.is_valid():
            try:
                msg = apply_level_up(character.pk, plan["level"], form)
            except LevelUpError as error:
                form.add_error(None, str(error))
            else:
                if form.by_player and form.other_subclass() is not None:
                    character.refresh_from_db()
                    notifications.ask_review_of_answers(campaign, character, request.user, f"al subir al nivel {plan['level']}")
                messages.success(request, msg)
                return redirect(sheet_url)
    return render(request, "level_up.html", _level_up_context(request, campaign, character, plan, form))


def _level_up_context(request, campaign, character, plan, form):
    bound = form.is_bound
    chosen_subclass = str(form.data.get("subclass", "")) if bound else ""
    choice = str(form.data.get("choice", "")) if bound else LevelUpForm.IMPROVEMENT
    chosen_spells = {str(pk) for pk in form.data.getlist("spells")} if bound else set()
    spell_groups = {}
    for spell in plan["spells"]:
        spell_groups.setdefault(spell.level, []).append({"spell": spell, "checked": str(spell.pk) in chosen_spells})
    con, die = plan["con"], plan["die"]
    return {
        "campaign": campaign, "is_master": request.is_master,
        "character": character, "plan": plan, "form": form,
        "hp_range": (rules.level_up_hit_points(1, con), rules.level_up_hit_points(die, con)) if die else None,
        "hp_fixed_total": rules.level_up_hit_points(rules.fixed_hit_points(die), con) if die and not plan["aegis"] else None,
        "hp_fixed": rules.fixed_hit_points(die) if die else None,
        "hp_method": form.data.get("hp_method", "fijo") if bound else "fijo",
        "spell_groups": [{"level": level, "spells": spells, "open": any(s["checked"] for s in spells)}
                         for level, spells in sorted(spell_groups.items())],
        "stats": [{"key": key, "abbr": rules.ABILITY_ABBR[key], "label": label, "score": getattr(character, key),
                   "mod": rules.ability_modifier(getattr(character, key))} for key, label in LevelUpForm.SCORES],
        "asi_first": form.data.get("asi_first", "") if bound else "",
        "asi_second": form.data.get("asi_second", "") if bound else "",
        "subclasses": [{**option, "checked": str(option["subclass"].pk) == chosen_subclass} for option in plan["subclasses"]],
        # «Otra subclase»: chosen before, or the only card when the class has none in the catalog.
        "subclass_other": (bound and "subclass" in getattr(form, "other", ())) or (plan["subclass_level"] and not plan["subclasses"]),
        "other": OTHER,
        "improvement_checked": choice == LevelUpForm.IMPROVEMENT,
        "feats": [{"feat": feat, "checked": str(feat.pk) == choice} for feat in plan["feats"]],
    }
