"""Header data: the user's campaigns, the current one, the role and the menu."""
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from . import ambience, fx, notifications, player_view, preferences
from .models import ActiveEffect, Character, UniqueSkill
from .permissions import user_campaigns
from .services import active_encounter, current_combatant, scenes_awaiting

SECTIONS = [
    ("home", gettext_noop("Inicio"), "home"),
    ("diary", gettext_noop("Diario"), "diary"),
    ("world", gettext_noop("Mundo"), "world"),
    ("catalog", gettext_noop("Catálogo"), "catalog"),
    ("rumours", gettext_noop("Rumores"), "rumours"),
    ("map", gettext_noop("Mapa"), "map"),
    ("characters", gettext_noop("Personajes"), "characters"),
    ("turns", gettext_noop("Turnos"), "turns"),
]
# url_name prefix -> section
SECTION_OF = {"home": "home", "diary": "diary", "world": "world", "catalog": "catalog", "rumours": "rumours", "map": "map",
              "characters": "characters", "sheet": "characters", "creator": "characters", "level": "characters",
              "turns": "turns"}
STATUS_TEXT = {"activa": gettext_noop("Campaña activa"), "pausada": gettext_noop("Campaña en pausa"), "terminada": gettext_noop("Campaña terminada")}


def my_states(user, campaign):
    """What the user's characters suffer in this campaign (game rule 31), to remind them at the top of the page: each
    state with its GIF, how strong it is, how many rounds are left and what it does."""
    rows = (ActiveEffect.objects.filter(character__player=user, character__campaigns=campaign, character__dead=False)
            .select_related("effect", "character").order_by("character__name", "effect__name"))
    out = []
    for row in rows:
        effect = row.effect
        toll = ""
        if effect.tick_dice:
            amount = row.value or effect.tick_dice
            toll = _("Pierde %(n)s de vida al empezar cada activación%(ap)s.") % {
                "n": amount, "ap": "" if effect.tick_ignores_ap else " " + _("(contra sus AP)")}
        out.append({"character": row.character, "name": effect.name, "value": row.value, "rounds": row.remaining_turns,
                    "description": effect.description, "toll": toll,
                    "layers": fx.layers(fx.kind_for(effect.name, effect.gif), row.value)})
    return out


def campaign_nav(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    campaigns = list(user_campaigns(user).prefetch_related("masters"))
    match = getattr(request, "resolver_match", None)
    campaign_id = match.kwargs.get("campaign_id") if match else None
    current = next((c for c in campaigns if c.pk == campaign_id), None)
    as_player = player_view.campaigns_in(request.session)
    context = {"nav_campaigns": [
        {"campaign": c, "is_master": user in c.masters.all(), "as_player": c.pk in as_player,
         "status": _(STATUS_TEXT[c.status])} for c in campaigns
    ],
        # The bell: the reader's latest notices, from any of their campaigns, and how many are unread.
        "nav_notices": notifications.latest(user), "nav_notices_unread": notifications.unread_count(user),
        # The reader's settings that change every page (preferences.py): classes on <html>.
        "nav_prefs_classes": preferences.html_classes(user)}
    if current is None:
        return context
    masters = list(current.masters.all())
    # A master who looks at the table as a player (player_view.py) is one here; the switch, though, is theirs.
    directs = user in masters
    is_master = directs and current.pk not in as_player
    if is_master:
        others = [m.get_short_name() or m.username for m in masters if m != user]
        role = _("Diriges") + (" " + _("con") + " " + ", ".join(others) if others else "")
    else:
        role = _("Máster") + ": " + ", ".join(m.get_short_name() or m.username for m in masters)
    url_name = (match.url_name or "").split("_")[0]
    section = SECTION_OF.get(url_name, "")
    awaiting = len(scenes_awaiting(user, current, is_master))
    encounter = active_encounter(current)
    actor = current_combatant(encounter)
    my_turn = bool(actor and actor.character_id and actor.character.player_id == user.pk)
    # For masters: characters and unique skills waiting for their review.
    to_review = 0
    if is_master:
        to_review = (Character.objects.filter(campaigns=current).filter(
            Q(status=Character.Status.PENDIENTE) | Q(answers_review=Character.AnswersReview.PENDIENTE)).count()
                     + (UniqueSkill.objects.filter(character__campaigns=current, status=UniqueSkill.Status.PENDIENTE).count()
                        if current.is_aegis else 0))
    nav = []
    for key, label, url in SECTIONS:
        badge = ""
        if key == "diary" and awaiting:
            badge = str(awaiting)
        if key == "characters" and to_review:
            badge = str(to_review)
        if key == "turns" and encounter:
            badge = _("Te toca") if my_turn else f"R{encounter.round}"
        nav.append({"key": key, "label": _(label), "url": reverse(url, args=[current.pk]), "current": key == section, "badge": badge})
    # On the phone the menu is folded: its button shows how many things wait for the reader.
    context.update(nav_campaign=current, nav_is_master=is_master, nav_role=role, nav_items=nav,
                   nav_directs=directs, nav_as_player=directs and not is_master,
                   nav_waiting=awaiting + to_review,
                   nav_status=_(STATUS_TEXT[current.status]),
                   # What the reader's characters suffer, at the top of every page (in «Turnos», in its own refresh).
                   nav_states=my_states(user, current) if section != "turns" else [],
                   # The table's ambience (ambience.py): the campaign's backdrop, blurred behind the page, and the strip
                   # under the header with the weather and the party's counters.
                   nav_backdrop=ambience.backdrop_of(current), nav_backdrop_strength=current.backdrop_strength,
                   nav_strip=ambience.strip(current, user, is_master))
    return context
