"""«Ajustes de la mesa»: what the master sets for the table of one campaign, around the story: the backdrop behind
its pages (to set the scene the party is in), the weather at the table and what it does to the game, the optional
rules (the weight each one carries, hunger), and the campaign's own counters (Cordura, a threat clock…).

Everything here is the master's, except the counters a master lets players change (counters.can_change). The
backdrop and the weather change the whole page, so their forms reload it; the counters change by AJAX.
"""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from almacen.fields import ImagenURLFormField

from . import ambience, counters
from .ajax import is_ajax, respond
from .forms import CounterForm
from .models import Character, Counter, CounterValue
from .permissions import MasterRequiredMixin, campaign_member, master_only


def _back(request, campaign, default="table_settings"):
    """Where to go after a change: the page it was made from («next»), if it is one of ours; else `default`."""
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                  require_https=request.is_secure()):
        return target
    return reverse(default, args=[campaign.pk])


def _party(campaign):
    return [c for c in campaign.party.order_by("name") if not c.dead]


def hunger_rows(campaign):
    """Each one of the party with its days without food, whether it has eaten today and its rations."""
    counter = counters.hunger_counter(campaign)
    stored = counters.values_of(counter) if counter else {}
    rows = []
    for character in _party(campaign):
        row = stored.get(character.pk)
        days = row.value if row else 0
        rations = counters.rations_row(character)
        rows.append({"character": character, "days": days, "ate": bool(row and row.marked),
                     "rations": rations.quantity if rations else 0,
                     "state": "mal" if days >= counters.HUNGER_DAYS else ("aviso" if days >= counters.HUNGER_DAYS - 2 else "")})
    return rows


def settings_context(campaign):
    current = ambience.WEATHER_BY_KEY.get(campaign.weather) or ambience.WEATHER_BY_KEY["despejado"]
    own = list(Counter.objects.filter(campaign=campaign, system="").order_by("order", "pk"))
    return {
        "backdrop_groups": ambience.backdrop_groups(), "backdrop_url": ambience.backdrop_of(campaign),
        "backdrop_name": ambience.backdrop_name(campaign), "strengths": ambience.STRENGTHS,
        "weathers": ambience.WEATHERS, "current_weather": current,
        "hunger_rows": hunger_rows(campaign) if campaign.track_hunger else [], "hunger_days": counters.HUNGER_DAYS,
        "load_rows": [{"character": c, **counters.load_of(c)} for c in _party(campaign)] if campaign.track_weight else [],
        "own_counters": [{"counter": c, "preview": counters.widget(c, c.start)} for c in own],
    }


class TableSettingsView(MasterRequiredMixin, TemplateView):
    template_name = "table_settings.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(settings_context(self.campaign))
        return context


# ---- The backdrop ----

@require_POST
@campaign_member
def backdrop_set(request, campaign):
    """«preset:<key>» one of ours, «ninguno», «imagen» the master's own picture, «fuerza» how much it shows."""
    master_only(request)
    action = request.POST.get("accion", "")
    back = _back(request, campaign)
    if action.startswith("preset:"):
        key = action.split(":", 1)[1]
        if key not in ambience.BACKDROP_KEYS:
            raise Http404("Ese fondo no existe.")
        campaign.backdrop, campaign.backdrop_image = key, ""
        msg = _("Fondo de la campaña: %(name)s.") % {"name": _(ambience.backdrop_name(campaign))}
    elif action == "ninguno":
        campaign.backdrop, campaign.backdrop_image = "", ""
        msg = _("Sin fondo: las páginas vuelven a su color.")
    elif action == "imagen":
        try:
            url = ImagenURLFormField(required=True).clean(request.POST.get("imagen", ""))
        except ValidationError:
            return respond(request, redirect_to=back, msg=_("Sube una imagen o pega su enlace (https://…)."), error=True)
        campaign.backdrop_image = url
        msg = _("Fondo de la campaña: tu imagen.")
    elif action == "fuerza":
        strength = request.POST.get("fuerza", "")
        if strength not in {str(n) for n, _label in ambience.STRENGTHS}:
            raise Http404("Intensidad desconocida.")
        campaign.backdrop_strength = int(strength)
        msg = _("Intensidad del fondo: %(name)s.") % {"name": _(dict(ambience.STRENGTHS)[campaign.backdrop_strength])}
    else:
        raise Http404("Acción desconocida.")
    campaign.save(update_fields=["backdrop", "backdrop_image", "backdrop_strength"])
    return respond(request, redirect_to=back, msg=msg)


# ---- The weather ----

@require_POST
@campaign_member
def weather_set(request, campaign):
    """«encender» / «apagar» the reminder; «cambiar» the weather (`clima`); with «completo» (the settings page's form)
    also its note and whether the page draws it."""
    master_only(request)
    action = request.POST.get("accion", "cambiar")
    fields = []
    if action in ("encender", "apagar"):
        campaign.weather_aid = action == "encender"
        fields.append("weather_aid")
        msg = _("Recordatorio del clima encendido: sale arriba en cada página.") if campaign.weather_aid \
            else _("Recordatorio del clima apagado.")
    elif action == "cambiar":
        key = request.POST.get("clima", campaign.weather or "despejado")
        if key not in ambience.WEATHER_BY_KEY:
            raise Http404("Ese clima no existe.")
        campaign.weather = key
        fields.append("weather")
        if request.POST.get("completo"):
            campaign.weather_note = " ".join(request.POST.get("nota", "").split())[:300]
            campaign.weather_fx = bool(request.POST.get("dibujar"))
            campaign.weather_aid = True
            fields += ["weather_note", "weather_fx", "weather_aid"]
        weather = ambience.WEATHER_BY_KEY[key]
        msg = _("Ahora: %(icon)s %(name)s.") % {"icon": weather["icon"], "name": _(weather["name"])}
    else:
        raise Http404("Acción desconocida.")
    campaign.save(update_fields=fields)
    return respond(request, redirect_to=_back(request, campaign), msg=msg)


# ---- Optional rules: weight and hunger ----

RULES = {"peso": "track_weight", "hambre": "track_hunger"}


@require_POST
@campaign_member
def rules_set(request, campaign):
    """Switch an optional rule on or off (`regla`: peso / hambre; `valor`: 1 / 0). Off, nothing is lost: the weights
    of the things and the days without food stay, for when it is switched on again."""
    master_only(request)
    rule = request.POST.get("regla", "")
    if rule not in RULES:
        raise Http404("Regla desconocida.")
    on = request.POST.get("valor") == "1"
    setattr(campaign, RULES[rule], on)
    campaign.save(update_fields=[RULES[rule]])
    if rule == "hambre":
        counter = counters.hunger_counter(campaign, create=on)
        if counter is not None and counter.active != on:
            counter.active = on
            counter.save(update_fields=["active"])
        msg = (_("Hambre activada: cada ficha del grupo cuenta los días sin comer (5 seguidos: Cansancio).") if on
               else _("Hambre desactivada."))
    else:
        msg = (_("Peso activado: el inventario suma lo que lleva cada uno y su carga frena.") if on
               else _("Peso desactivado."))
    return respond(request, redirect_to=_back(request, campaign), msg=msg)


@require_POST
@campaign_member
def hunger_day(request, campaign):
    """«Pasa un día»: who has eaten starts again; who has not, a day more without food (5 in a row: Cansancio)."""
    master_only(request)
    if not campaign.track_hunger:
        return respond(request, redirect_to=_back(request, campaign), msg=_("El hambre no está activada."), error=True)
    with transaction.atomic():
        lines = counters.pass_day(campaign)
    msg = _("Pasa un día.") + " " + (" ".join(lines) if lines else _("Todo el grupo había comido."))
    return respond(request, redirect_to=_back(request, campaign), msg=msg)


# ---------------------------------------------------------------------------
# Counters
# ---------------------------------------------------------------------------

KIND_SAMPLES = {"numero": 7, "puntos": 3, "barra": 6, "deslizador": 4, "circular": 7, "reloj": 3, "escala": 1}


def kind_cards():
    """One sample of each way of drawing a counter, for the picker: [{value, label, help, w}]."""
    out = []
    for value, label in Counter.Kind.choices:
        maximum = {"puntos": 5, "reloj": 6, "escala": 3}.get(value, 10)
        sample = Counter(name=label, kind=value, minimum=0, maximum=maximum, color="#6B46C1",
                         levels="0: Calma\n1: Inquieto\n2: Asustado\n3: Aterrado" if value == "escala" else "")
        out.append({"value": value, "label": label, "help": _(counters.KIND_HELP[value]),
                    "w": counters.widget(sample, KIND_SAMPLES[value])})
    return out


def preset_cards():
    out = []
    for preset in counters.PRESETS:
        sample = Counter(**{k: preset[k] for k in ("name", "icon", "kind", "minimum", "maximum", "color", "levels")})
        sample.name = _(preset["name"])
        out.append({**preset, "name": sample.name, "description": _(preset["description"]),
                    "scope_label": Counter.Scope(preset["scope"]).label, "w": counters.widget(sample, preset["start"])})
    return out


def counter_rows(campaign):
    """The master's counters with where each one is on each sheet (or the party's one)."""
    rows = []
    for counter in (Counter.objects.filter(campaign=campaign, system="").prefetch_related("chosen", "values")
                    .order_by("order", "pk")):
        stored = counters.values_of(counter)
        if counter.scope == Counter.Scope.COMPARTIDO:
            row = stored.get(None)
            holders = [{"character": None, "w": counters.with_actions(
                counters.widget(counter, row.value if row else counter.start))}]
        else:
            holders = [{"character": c, "w": counters.with_actions(
                counters.widget(counter, stored[c.pk].value if c.pk in stored else counter.start))}
                for c in counters.holders(counter, campaign)]
        rows.append({"counter": counter, "holders": holders, "help": _(counters.KIND_HELP[counter.kind]),
                     "levels": counters.parse_levels(counter.levels)})
    return rows


def counters_context(request, campaign, form=None, editing=None):
    if form is None:
        editing_id = request.GET.get("editar", "")
        if editing_id.isdigit():
            editing = get_object_or_404(Counter, pk=int(editing_id), campaign=campaign, system="")
        form = CounterForm(instance=editing, campaign=campaign) if editing else CounterForm(campaign=campaign)
    return {"rows": counter_rows(campaign), "presets": preset_cards(), "kind_cards": kind_cards(), "form": form,
            "editing": editing, "limits": {"pips": counters.MAX_PIPS, "segments": counters.MAX_SEGMENTS,
                                           "steps": counters.MAX_STEPS}}


class CountersView(MasterRequiredMixin, TemplateView):
    """«Contadores»: make one (from a ready-made one or from nothing), see and change where it is on each sheet."""
    template_name = "counters.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(counters_context(self.request, self.campaign))
        return context


def _counters_list(request, campaign, msg="", error=False):
    context = {"campaign": campaign, "is_master": True, "rows": counter_rows(campaign)}
    return respond(request, redirect_to=reverse("counters", args=[campaign.pk]), template="partials/counters_list.html",
                   context=context, target="#contadores-lista", msg=msg, error=error)


def _next_order(campaign):
    top = Counter.objects.filter(campaign=campaign).aggregate(top=Max("order"))["top"]
    return (top + 1) if top is not None else 0


@require_POST
@campaign_member
def counter_save(request, campaign, pk=None):
    """A new counter (from a ready-made one, `preset`, or from the form) or one changed."""
    master_only(request)
    key = request.POST.get("preset", "")
    if pk is None and key:
        preset = counters.PRESET_BY_KEY.get(key)
        if preset is None:
            raise Http404("Ese contador no existe.")
        counter = Counter(campaign=campaign, order=_next_order(campaign), name=_(preset["name"]),
                          description=_(preset["description"]),
                          **{k: preset[k] for k in ("icon", "kind", "scope", "minimum", "maximum", "start", "color", "levels")},
                          players_edit=preset.get("players_edit", False), in_combat=preset.get("in_combat", True))
        counter.save()
        messages.success(request, _("Contador «%(name)s» añadido: cámbialo como quieras.") % {"name": counter.name})
        if counter.scope == Counter.Scope.ELEGIDOS:
            return redirect(reverse("counters", args=[campaign.pk]) + f"?editar={counter.pk}#contador-form")
        return redirect(reverse("counters", args=[campaign.pk]) + f"#contador-{counter.pk}")
    instance = get_object_or_404(Counter, pk=pk, campaign=campaign, system="") if pk else None
    form = CounterForm(request.POST, instance=instance, campaign=campaign)
    if not form.is_valid():
        context = {"campaign": campaign, "is_master": True, **counters_context(request, campaign, form=form, editing=instance)}
        return render(request, "counters.html", context, status=400)
    counter = form.save(commit=False)
    if instance is None:
        counter.order = _next_order(campaign)
    counter.save()
    form.save_m2m()
    word = _("cambiado") if instance else _("creado")
    messages.success(request, _("Contador «%(name)s» %(word)s.") % {"name": counter.name, "word": word})
    return redirect(reverse("counters", args=[campaign.pk]) + f"#contador-{counter.pk}")


@require_POST
@campaign_member
def counter_action(request, campaign, pk):
    """On a whole counter: «activar» / «desactivar» (kept, out of sight), «borrar», «subir» / «bajar» (its place),
    «reiniciar» (every sheet back to its start), «todos_menos» / «todos_mas» / «todos_poner» (every sheet at once)."""
    master_only(request)
    counter = get_object_or_404(Counter, pk=pk, campaign=campaign, system="")
    action = request.POST.get("accion", "")
    name = counter.name
    if action in ("activar", "desactivar"):
        counter.active = action == "activar"
        counter.save(update_fields=["active"])
        msg = (_("«%(name)s» activo: sale en las fichas.") if counter.active
               else _("«%(name)s» apagado: se guarda con sus valores, sin verse.")) % {"name": name}
    elif action == "borrar":
        counter.delete()
        msg = _("Contador «%(name)s» borrado, con sus valores.") % {"name": name}
    elif action in ("subir", "bajar"):
        row = list(Counter.objects.filter(campaign=campaign, system="").order_by("order", "pk"))
        i = row.index(counter)
        j = i - 1 if action == "subir" else i + 1
        if 0 <= j < len(row):
            row[i], row[j] = row[j], row[i]
            with transaction.atomic():
                for n, c in enumerate(row):
                    if c.order != n:
                        c.order = n
                        c.save(update_fields=["order"])
        msg = _("Orden cambiado.")
    elif action == "reiniciar":
        CounterValue.objects.filter(counter=counter).delete()
        msg = _("«%(name)s»: todas las fichas vuelven a %(start)s.") % {"name": name, "start": counter.start}
    elif action in ("todos_menos", "todos_mas", "todos_poner"):
        try:
            target = int(request.POST.get("valor", ""))
        except ValueError:
            target = None
        if action == "todos_poner" and target is None:
            return _counters_list(request, campaign, _("Escribe un número."), error=True)
        holders = [None] if counter.scope == Counter.Scope.COMPARTIDO else counters.holders(counter, campaign)
        with transaction.atomic():
            for character in holders:
                now = counters.value_for(counter, character)
                value = target if action == "todos_poner" else now + (1 if action == "todos_mas" else -1)
                counters.set_value(counter, character, value)
        msg = _("«%(name)s» cambiado en todas sus fichas.") % {"name": name}
    else:
        raise Http404("Acción desconocida.")
    return _counters_list(request, campaign, msg)


def counter_change(current, action, raw_value=""):
    """The new value of a counter from `current` by «menos», «mas» or «poner» (with `raw_value`, or after a colon:
    «poner:3», a pip or a step pressed); None if it is not a number."""
    action, _colon, inline = action.partition(":")
    if inline:
        raw_value = inline
    if action == "menos":
        return current - 1
    if action == "mas":
        return current + 1
    if action == "poner":
        try:
            return int(raw_value)
        except (TypeError, ValueError):
            return None
    raise Http404("Acción desconocida.")


def strip_response(request, campaign, msg="", error=False):
    """The strip at the top of the page (weather, the party's counters), re-rendered."""
    context = {"campaign": campaign, "nav_campaign": campaign, "nav_is_master": request.is_master,
               "nav_strip": ambience.strip(campaign, request.user, request.is_master)}
    return respond(request, redirect_to=_back(request, campaign, default="home"), template="partials/table_strip.html",
                   context=context, target="#mesa-franja", msg=msg, error=error)


@require_POST
@campaign_member
def counter_value(request, campaign, pk):
    """One sheet's value of a counter (`personaje`; none: the party's one): «menos», «mas» or «poner» (`valor`).
    From the counters page (`donde` «lista»), from the strip at the top of every page («franja») or from a fight card
    («turnos»)."""
    counter = get_object_or_404(Counter, pk=pk, campaign=campaign, system="")
    raw = request.POST.get("personaje", "")
    character = None
    if counter.scope != Counter.Scope.COMPARTIDO:
        if not raw.isdigit():
            raise Http404("¿De qué ficha?")
        character = get_object_or_404(Character, pk=int(raw), campaigns=campaign)
        if not counters.applies_to(counter, character):
            raise Http404("Ese contador no va en esa ficha.")
    if not counters.can_change(counter, request.user, request.is_master, character) or not (
            request.is_master or counter.active and counter.players_see):
        raise Http404("No puedes cambiar ese contador.")
    with transaction.atomic():
        now = counters.value_for(counter, character)
        value = counter_change(now, request.POST.get("accion", ""), request.POST.get("valor"))
        if value is None:
            msg, error = _("Escribe un número."), True
        else:
            before, after = counters.set_value(counter, character, value)
            who = character.name if character else _("el grupo")
            msg, error = f"{counter.name} ({who}): {before} → {after}.", False
    if request.POST.get("donde") == "franja":
        return strip_response(request, campaign, msg, error)
    if request.POST.get("donde") == "turnos":
        # From a fight card: the fight again, with the card as it is now.
        from .views_turns import turns_context
        return respond(request, redirect_to=reverse("turns", args=[campaign.pk]), template="partials/turns_list.html",
                       context=turns_context(request, campaign, request.is_master), target="#turnos", msg=msg,
                       error=error)
    if not request.is_master:
        return respond(request, redirect_to=_back(request, campaign, default="home"), msg=msg, error=error)
    if is_ajax(request) or request.POST.get("donde") == "lista":
        return _counters_list(request, campaign, msg, error)
    return respond(request, redirect_to=_back(request, campaign, default="counters"), msg=msg, error=error)
