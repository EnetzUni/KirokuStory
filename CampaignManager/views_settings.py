"""«Configuración», behind the gear of the header.

- Each user's own (preferences.py): their name and e-mail, the language, the size of the text, contrast, motion, the
  campaign's backdrop, how sheets open and the notices on logging in; and their password. The gear changes the most
  used at once (settings_quick); the page has all of it.
- Each user's profile, which the others at their tables see: their photo, their name, what they tell about
  themselves, the campaigns they share and the characters of theirs one may see. Changed in their settings.
- A campaign's, for its masters: the same as its assistant (views_setup.py), in one page: its general data, who
  plays, its world and content tab by tab, the table's settings (backdrop, weather, optional rules, counters), the
  player's view and, at the end, deleting it.
"""
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, translate_url
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext, gettext_noop
from django.views.decorators.http import require_POST

from . import ambience, preferences
from .ajax import is_ajax
from .forms import CampaignConfigForm, UserSettingsForm
from .models import Campaign, Counter, User
from .permissions import campaign_member, master_only, user_campaigns, visible_characters
from .views_setup import ICONS, LAST_STEP, SESSION_STEP, STEPS, step_counts, step_url

# The sections of the page, in order: (anchor, title). The guide on the left goes through them.
USER_SECTIONS = [("perfil", gettext_noop("Perfil")), ("apariencia", gettext_noop("Apariencia")), ("idioma", gettext_noop("Idioma")),
                 ("fichas", gettext_noop("Fichas")), ("avisos", gettext_noop("Avisos")),
                 ("cuenta", gettext_noop("Cuenta")), ("contrasena", gettext_noop("Contraseña"))]
CAMPAIGN_SECTIONS = [("general", gettext_noop("General")), ("mesa", gettext_noop("Quién juega")),
                     ("contenido", gettext_noop("Contenido")), ("ambiente", gettext_noop("Fondo y clima")),
                     ("reglas", gettext_noop("Reglas opcionales")), ("contadores", gettext_noop("Contadores")),
                     ("vista", gettext_noop("Vista de jugador")), ("peligro", gettext_noop("Borrar la campaña"))]


def _safe_next(request, default):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return target
    return default


@login_required
def user_settings(request):
    """The user's own settings, and the form to change the password, in one page: each form saves on its own."""
    user = request.user
    form, password_form = UserSettingsForm(instance=user, prefix="ajustes"), PasswordChangeForm(user, prefix="clave")
    if request.method == "POST":
        if request.POST.get("parte") == "contrasena":
            password_form = PasswordChangeForm(user, request.POST, prefix="clave")
            if password_form.is_valid():
                password_form.save()
                update_session_auth_hash(request, password_form.user)  # still logged in on this device
                messages.success(request, gettext("Contraseña cambiada."))
                return redirect(reverse("settings") + "#contrasena")
        else:
            form = UserSettingsForm(request.POST, instance=user, prefix="ajustes")
            if form.is_valid():
                user = form.save()
                messages.success(request, gettext("Configuración guardada."))
                # Back to this page, in the language chosen (it is in the address).
                return redirect(translate_url(reverse("settings"), user.language))
    # Django's form puts the cursor in the old password: that would open the page at its end.
    password_form.fields["old_password"].widget.attrs.pop("autofocus", None)
    return render(request, "settings.html", {"form": form, "password_form": password_form,
                                             "sections": USER_SECTIONS})


@require_POST
@login_required
def settings_quick(request):
    """What the gear changes at once: `ajuste` letra (`valor` menos / mas / a size), idioma (a language) or
    movimiento ("" / si / no). Back where it was pressed; by AJAX, a JSON with the classes of <html>."""
    user, setting, value = request.user, request.POST.get("ajuste", ""), request.POST.get("valor", "")
    if setting == "letra":
        if value in ("menos", "mas"):
            value = preferences.text_size_step(user.text_size, -1 if value == "menos" else 1)
        if value not in preferences.TEXT_SIZES:
            raise Http404("Tamaño desconocido.")
        user.text_size = value
    elif setting == "idioma":
        if value not in preferences.languages():
            raise Http404("Idioma desconocido.")
        user.language = value
    elif setting == "movimiento":
        if value not in User.Motion.values:
            raise Http404("Opción desconocida.")
        user.motion = value
    else:
        raise Http404("Ajuste desconocido.")
    user.save(update_fields=[{"letra": "text_size", "idioma": "language", "movimiento": "motion"}[setting]])
    back = _safe_next(request, reverse("start"))
    if is_ajax(request):
        return JsonResponse({"classes": preferences.html_classes(user), "text_size": user.text_size})
    if setting == "idioma":
        back = translate_url(back, value)  # the same page, in the language chosen
    return redirect(back)


@campaign_member
def campaign_config(request, campaign):
    """«Configuración de la campaña», for its masters: its general data here, and the rest of the assistant and of
    the table's settings, each part with what it has now and the way to it."""
    master_only(request)
    form = CampaignConfigForm(instance=campaign, prefix="campana")
    if request.method == "POST":
        form = CampaignConfigForm(request.POST, instance=campaign, prefix="campana")
        if form.is_valid():
            form.save()
            messages.success(request, gettext("Configuración de la campaña guardada."))
            return redirect(reverse("campaign_config", args=[campaign.pk]) + "#general")
    counts = step_counts(campaign)
    # The assistant's content tabs (not the first, which is the form here, nor the people, nor the summary).
    # Here the sessions tab is all of them, not only the first one.
    labels = {**dict(enumerate(STEPS)), SESSION_STEP: gettext_noop("Sesiones")}
    content = [{"n": i, "label": labels[i], "icon": ICONS[i], "count": counts[i][0], "done": counts[i][1],
                "url": step_url(campaign, i)} for i in range(2, LAST_STEP)]
    parts_done = sum(1 for c in counts[1:-1] if c[1])
    weather = ambience.WEATHER_BY_KEY.get(campaign.weather) or ambience.WEATHER_BY_KEY["despejado"]
    own_counters = (Counter.objects.filter(campaign=campaign, system="")
                    .aggregate(total=Count("pk"), on=Count("pk", filter=Q(active=True))))
    return render(request, "campaign_config.html", {
        "campaign": campaign, "is_master": True, "form": form, "sections": CAMPAIGN_SECTIONS,
        "content": content, "parts_done": parts_done, "parts_total": len(counts) - 2,
        "masters": list(campaign.masters.order_by("username")), "players": list(campaign.players.order_by("username")),
        "backdrop_name": ambience.backdrop_name(campaign), "backdrop_url": ambience.backdrop_of(campaign),
        "weather": weather, "own_counters": own_counters,
        "people_url": step_url(campaign, 1), "summary_url": step_url(campaign, LAST_STEP),
        # (key for views_table.rules_set, name, on, what it does)
        "optional_rules": [
            ("peso", gettext_noop("Peso e inventario"), campaign.track_weight,
             gettext_noop("El inventario suma lo que lleva cada uno y su carga frena.")),
            ("hambre", gettext_noop("Hambre"), campaign.track_hunger,
             gettext_noop("Cada ficha del grupo cuenta los días sin comer; 5 seguidos, Cansancio.")),
        ],
    })


@login_required
def profile(request, username):
    """A user's profile. Only for those who share a table with them (and the staff): to anyone else it does not
    exist. Their e-mail, only for themselves."""
    person = get_object_or_404(User, username=username, is_active=True)
    viewer = request.user
    shared = (Campaign.objects.filter(pk__in=user_campaigns(viewer).values("pk"))
              .filter(Q(masters=person) | Q(players=person)).distinct().order_by("name"))
    is_me = person == viewer
    if not (is_me or viewer.is_staff or shared.exists()):
        raise Http404("No compartís ninguna mesa.")
    mine = visible_characters(viewer).filter(player=person, is_npc=False)
    tables = [{"campaign": c, "is_master": c.masters.filter(pk=person.pk).exists(),
               "characters": list(mine.filter(campaigns=c).order_by("name"))} for c in shared]
    return render(request, "profile.html", {"person": person, "is_me": is_me, "tables": tables})
