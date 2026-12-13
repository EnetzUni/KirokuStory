"""Public forms of «Kiroku Story» (ModelForms with their validation)."""
from django import forms
from django.db.models import Exists, OuterRef, Q
from django.forms import inlineformset_factory
from django.utils import translation
from django.utils.translation import gettext, gettext_lazy as _l

from almacen.fields import ImagenURLFormField
from almacen.widgets import SelectorImagen

from . import bespoke, rules, weather
from .campaign_models import COLOR_PALETTE
from .dynamics import compose
from .mapping import parse_path
from .permissions import npc_templates_for
from .models import (
    BoardCard, Campaign, Character, CharacterClass, Counter, Effect, Item, Map, MapLocation, Page, Post, Quest, QuestObjective, Race,
    Rumour, RumourCategory, Scene, Session, Spell, Stat, Subclass, Subrace, TimelineEvent, User, Weapon,
    time_zone_choices, validate_to_hit,
)


class CampaignFormMixin:
    """ModelForm for a model with a campaign: the campaign comes from the URL."""

    def __init__(self, *args, campaign=None, **kwargs):
        self.campaign = campaign
        super().__init__(*args, **kwargs)
        if campaign is not None and hasattr(self.instance, "campaign_id"):
            self.instance.campaign = campaign


class SessionForm(CampaignFormMixin, forms.ModelForm):
    class Meta:
        model = Session
        fields = ["number", "title", "played_on", "world_day", "body", "video", "xp_awarded", "loot", "master_notes", "published"]
        labels = {
            "number": "Número", "title": "Título", "played_on": "Fecha de la partida", "world_day": "Día en el mundo",
            "body": "Lo que pasó", "video": "Vídeo de la sesión (YouTube…)", "xp_awarded": "XP repartida", "loot": "Botín",
            "master_notes": "Notas del máster (solo las ves tú)", "published": "Publicada (los jugadores la ven)",
        }
        widgets = {"played_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "body": forms.Textarea(attrs={"rows": 10}), "master_notes": forms.Textarea(attrs={"rows": 3})}
        help_texts = {"body": "Escribe [[Nombre]] para enlazar una página del Mundo o la ficha de un personaje. Una línea en blanco separa párrafos."}

    def clean_number(self):
        number = self.cleaned_data["number"]
        if Session.objects.filter(campaign=self.campaign, number=number).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ya hay una sesión con ese número en esta campaña.")
        return number


class EventForm(CampaignFormMixin, forms.ModelForm):
    """A new event of the timeline: in the session chosen (the last one, if none), and maybe an important one, with a
    screen of its own (its chronicle)."""

    class Meta:
        model = TimelineEvent
        fields = ["title", "kind", "session", "hidden", "important", "description", "secret"]
        labels = {"title": "Qué ha pasado", "kind": "Tipo", "session": "Sesión", "hidden": "Solo para el máster",
                  "important": "Importante: con su propia pantalla (crónica e imágenes)",
                  "description": "Descripción", "secret": "Secreto del máster (solo lo ves tú)"}
        # The model's help is for programmers: on the page, none (the labels say it).
        help_texts = {"secret": "", "important": "", "hidden": "", "session": ""}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sessions = Session.objects.filter(campaign=self.campaign) if self.campaign else Session.objects.none()
        self.fields["session"].queryset = sessions.order_by("-number")
        self.fields["session"].required = False
        self.fields["session"].empty_label = "La última sesión"
        self.fields["session"].label_from_instance = lambda s: f"S{s.number} · {s.title}"


class EventEditForm(EventForm):
    """Everything of an event, from the timeline: its words, its session (moving it), who was there, its day in the
    world, and its chronicle."""

    class Meta(EventForm.Meta):
        fields = EventForm.Meta.fields + ["world_day", "characters", "chronicle"]
        labels = {**EventForm.Meta.labels, "world_day": "Día en el mundo", "characters": "Quién estaba",
                  "chronicle": "Crónica: lo que pasó con todo detalle"}
        help_texts = {**EventForm.Meta.help_texts, "world_day": "", "characters": "",
                      "chronicle": "Se lee en su pantalla propia (si es importante). Una línea en blanco separa párrafos; "
                                   "[[Nombre]] enlaza una página del Mundo o una ficha."}
        widgets = {"characters": forms.CheckboxSelectMultiple, "description": forms.Textarea(attrs={"rows": 3}),
                   "secret": forms.Textarea(attrs={"rows": 2}), "chronicle": forms.Textarea(attrs={"rows": 8})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["session"].required = True
        self.fields["session"].empty_label = None
        # The party, and whoever is already in it (an enemy, a passer-by).
        chosen = self.instance.characters.all() if self.instance.pk else Character.objects.none()
        party = self.campaign.party if self.campaign else Character.objects.none()
        self.fields["characters"].queryset = (Character.objects.filter(Q(pk__in=party.values("pk")) | Q(pk__in=chosen.values("pk")))
                                              .order_by("is_npc", "name"))
        self.fields["characters"].required = False


class ChronicleForm(forms.ModelForm):
    """An important event's chronicle, on its own screen."""

    class Meta:
        model = TimelineEvent
        fields = ["important", "chronicle"]
        labels = {"important": "Importante: destaca en la línea del tiempo", "chronicle": "Crónica"}
        help_texts = {"important": "Sin marcar, los jugadores no ven esta pantalla.",
                      "chronicle": "Lo que pasó con todo detalle. Una línea en blanco separa párrafos; [[Nombre]] enlaza "
                                   "una página del Mundo o una ficha."}
        widgets = {"chronicle": forms.Textarea(attrs={"rows": 12})}


class BoardCardForm(CampaignFormMixin, forms.ModelForm):
    class Meta:
        model = BoardCard
        fields = ["kind", "title", "text", "image", "page", "classified"]
        labels = {"kind": "Tipo", "title": "Título", "text": "Texto", "image": "Foto", "page": "Página del Mundo",
                  "classified": "Clasificada: los jugadores la verán oculta hasta que la reveles"}
        widgets = {"text": forms.Textarea(attrs={"rows": 3}), "kind": forms.RadioSelect}

    def clean(self):
        cleaned = super().clean()
        cleaned["kind"] = cleaned.get("kind") or BoardCard.Kind.PISTA
        if cleaned["kind"] != BoardCard.Kind.PERSONA:
            cleaned["image"] = ""  # only people have a photo
        return cleaned

    def __init__(self, *args, is_master=False, visible_pages=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["page"].queryset = visible_pages if visible_pages is not None else Page.objects.none()
        self.fields["page"].required = False
        self.fields["kind"].required = False
        if not is_master:
            del self.fields["classified"]


class SceneForm(CampaignFormMixin, forms.ModelForm):
    class Meta:
        model = Scene
        fields = ["title", "location", "participants", "is_open"]
        labels = {"title": "Título", "location": "Lugar", "participants": "Participan", "is_open": "Abierta"}
        widgets = {"participants": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Page.objects.filter(campaign=self.campaign).order_by("title")
        self.fields["participants"].queryset = Character.objects.filter(campaigns=self.campaign).order_by("is_npc", "name")


class PostForm(forms.Form):
    """A message in a scene. `as_who` is a character id or "narrador"."""

    as_who = forms.ChoiceField(label="Escribir como")
    # Empty only with a picture attached (views_diary.post_add checks it).
    text = forms.CharField(label="Mensaje", widget=forms.Textarea(attrs={"rows": 4}), max_length=5000, required=False,
                           help_text="Empieza con /tirar 1d20+3 para tirar dados con el mensaje. **negrita**, *cursiva*, "
                                     "_subrayado_, -tachado-; una línea con # delante, grande; con -# delante, pequeña.")
    whisper = forms.BooleanField(label="Susurro al máster", required=False)
    whisper_to = forms.ModelChoiceField(label="Susurrar a", queryset=Character.objects.none(), required=False,
                                        empty_label="Nadie: lo ve toda la mesa")

    def __init__(self, *args, options=(), whisper_targets=None, is_master=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["as_who"].choices = list(options)
        if is_master:
            del self.fields["whisper"]
            self.fields["whisper_to"].queryset = whisper_targets
        else:
            del self.fields["whisper_to"]


class ColorPaletteWidget(forms.Widget):
    """A colour chosen with one click among the palette's swatches, none, or any other with the
    browser's colour picker («Otro»). Sends the colour as #RRGGBB, or "" for none."""
    template_name = "widgets/paleta_color.html"
    OTHER = "otro"

    def __init__(self, palette=COLOR_PALETTE, attrs=None):
        super().__init__(attrs)
        self.palette = palette

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        value = (value or "").upper()
        known = {color.upper() for color, _ in self.palette}
        other = bool(value) and value not in known
        context["widget"].update(
            swatches=[{"color": color, "label": label, "checked": value == color.upper()} for color, label in self.palette],
            none_checked=not value, other_checked=other, other_value=(value if other else self.palette[0][0]).lower(),
            other_name=f"{name}_{self.OTHER}", group_label=self.attrs.get("aria-label", ""))
        return context

    def value_from_datadict(self, data, files, name):
        choice = data.get(name, "")
        return data.get(f"{name}_{self.OTHER}", "") if choice == self.OTHER else choice

    def id_for_label(self, id_):
        return ""  # a group of swatches: the label names the group (aria-label), not one of them


class QuestForm(CampaignFormMixin, forms.ModelForm):
    """An adventure: status, the sessions it spans and (in the formset) its objectives. Its colour
    and header image help tell it apart; a mission without a colour takes its adventure's."""

    class Meta:
        model = Quest
        fields = ["title", "parent", "color", "cover", "description", "status", "start_session", "end_session", "giver",
                  "secret", "hidden"]
        labels = {"title": "Título", "parent": "Dentro de la aventura", "description": "Descripción", "status": "Estado",
                  "giver": "Quién la encarga", "color": "Color", "cover": "Portada",
                  "start_session": "Empieza en la sesión", "end_session": "Termina en la sesión",
                  "secret": "Secreto del máster (solo lo ves tú)", "hidden": "Oculta: los jugadores no la ven"}
        help_texts = {"end_session": "Déjalo vacío mientras está en curso. Al completarla, fallarla o acabarla sin dato, la sesión en que acabó.",
                      "start_session": "",
                      "description": "Los jugadores la leen. Lo que no deben saber va en el secreto del máster.",
                      "parent": "Vacío: es una aventura (un arco). Si eliges una, esta es una de sus misiones y se cuenta dentro de ella.",
                      "color": "Para distinguirla de un vistazo en «Aventuras», la línea del tiempo y el inicio. "
                               "Una misión sin color usa el de su aventura.",
                      "cover": "Una imagen de cabecera, como la portada de la campaña: se ve en pequeño encima de la aventura, también plegada."}
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "secret": forms.Textarea(attrs={"rows": 3}),
                   "color": ColorPaletteWidget(attrs={"aria-label": "Color"})}

    def clean_color(self):
        return (self.cleaned_data.get("color") or "").upper()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["giver"].queryset = Page.objects.filter(campaign=self.campaign).order_by("title")
        sessions = Session.objects.filter(campaign=self.campaign).order_by("number")
        for name in ("start_session", "end_session"):
            self.fields[name].queryset = sessions
            self.fields[name].label_from_instance = lambda s: f"{s.number} · {s.title}"
        self.fields["end_session"].empty_label = "Todavía no ha terminado"
        self.fields["start_session"].empty_label = "Sin sesión"
        # Only adventures (no missions) can hold missions, and an adventure with missions stays one.
        adventures = Quest.objects.filter(campaign=self.campaign, parent__isnull=True).order_by("title")
        if self.instance.pk:
            adventures = adventures.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = adventures
        self.fields["parent"].empty_label = "Ninguna: es una aventura"
        if self.instance.pk and self.instance.missions.exists():
            self.fields["parent"].disabled = True
            self.fields["parent"].help_text = "Tiene misiones dentro, así que es una aventura."


# The adventure's checklist. One empty form: the «new objective» box. With JavaScript,
# «Añadir objetivo» turns it into a row of the list and empties it for the next one, so
# there is no limit; the order is given when saving (new ones go at the end).
ObjectiveFormSet = inlineformset_factory(
    Quest, QuestObjective, fields=["text", "done", "hidden"], extra=1, can_delete=True,
    labels={"text": "Objetivo", "done": "Cumplido", "hidden": "Oculto (se revela al cumplirlo)"},
    widgets={"text": forms.TextInput(attrs={"class": "entrada", "maxlength": 300})},
)


class PageForm(CampaignFormMixin, forms.ModelForm):
    """A page of the world. The editor (world_edit.html) lays it out: title and category on top, the two
    texts with their link finder, and the rest (visibility, image, where it is, its sheets) to one side."""

    class Meta:
        model = Page
        fields = ["title", "category", "revealed", "parent", "summary", "body", "secret", "image", "location", "sheets"]
        labels = {"title": "Título", "category": "Categoría", "revealed": "Visible para el grupo", "parent": "Dentro de",
                  "summary": "Resumen", "body": "Lo que sabe el grupo", "secret": "Secreto del máster", "image": "Imagen",
                  "location": "Lugar del mapa", "sheets": "Fichas"}
        widgets = {"title": forms.TextInput(attrs={"class": "editor-titulo", "placeholder": "Título de la página",
                                                   "autocomplete": "off"}),
                   "category": forms.RadioSelect, "revealed": forms.CheckboxInput(attrs={"role": "switch"}),
                   "body": forms.Textarea(attrs={"rows": 9, "placeholder": "Lo que el grupo sabe o ha oído."}),
                   "secret": forms.Textarea(attrs={"rows": 4, "placeholder": "Lo que solo sabes tú."}),
                   # The editor's preview above already shows the picture.
                   "summary": forms.Textarea(attrs={"rows": 2}), "image": SelectorImagen(vista=False),
                   "sheets": forms.CheckboxSelectMultiple(attrs={"class": "lista-fichas"})}
        help_texts = {"body": "Para enlazar otra página, escribe su nombre entre dobles corchetes, como [[Puerto Gris]], "
                              "o [[Puerto Gris|el puerto]] para enlazar otras palabras. Una línea en blanco separa párrafos.",
                      "revealed": "Si no, los jugadores no la ven: ni en el menú ni en los enlaces.",
                      "summary": "Se ve en la vista previa al pasar sobre un enlace. Si lo dejas vacío, se usa la primera frase.",
                      "location": "Solo para lugares.", "parent": "Solo un lugar o una facción.", "secret": "",
                      "sheets": "Las fichas de esta página: la de su PNJ, las tropas de una facción o de un lugar, un personaje de aquí. "
                                "La página las enseña con sus números y cada ficha enlaza de vuelta. Los jugadores solo ven las del grupo."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["title"].widget.attrs["autofocus"] = True  # a new page starts by its name
        others = Page.objects.filter(campaign=self.campaign, category__in=Page.PARENT_CATEGORIES)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = others.order_by("title")
        self.fields["parent"].empty_label = "Ninguno"
        taken = Page.objects.filter(campaign=self.campaign, location__isnull=False).exclude(pk=self.instance.pk)
        self.fields["location"].queryset = (MapLocation.objects.filter(map__campaign=self.campaign)
                                            .exclude(page__in=taken).select_related("map").order_by("map__order", "name"))
        self.fields["location"].label_from_instance = lambda loc: f"{loc.map.name} · {loc.name}"
        # The party and the NPC templates the master can open from this campaign (not the copies of a fight),
        # the ones already on this page first.
        templates = npc_templates_for(self.campaign).values("pk")
        linked = Page.sheets.through.objects.filter(page_id=self.instance.pk, character_id=OuterRef("pk"))
        self.fields["sheets"].queryset = (Character.objects.filter(Q(campaigns=self.campaign, is_npc=False) | Q(pk__in=templates))
                                          .distinct().annotate(linked=Exists(linked)).order_by("-linked", "is_npc", "name"))
        self.fields["sheets"].label_from_instance = sheet_label

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("location") and cleaned.get("category") != Page.Category.LUGAR:
            self.add_error("location", "Solo las páginas de lugar pueden tener un lugar del mapa.")
        return cleaned


def sheet_label(character):
    """«Leah · PJ» or «Samurái Takeda · PNJ, nivel 5»: who each box of «Fichas» is."""
    return f"{character.name} · PNJ, nivel {character.level}" if character.is_npc else f"{character.name} · PJ"


class MapForm(CampaignFormMixin, forms.ModelForm):
    class Meta:
        model = Map
        fields = ["name", "image", "order"]
        labels = {"name": "Nombre", "image": "Imagen", "order": "Orden"}


class LocationForm(forms.ModelForm):
    class Meta:
        model = MapLocation
        fields = ["name", "x", "y", "status", "importance"]
        labels = {"name": "Nombre", "x": "X (%)", "y": "Y (%)", "status": "Estado", "importance": "Importancia"}


# ---------------------------------------------------------------------------
# Creador de personajes: one form per step. The view keeps the cleaned values
# (as primary keys) in the session until the last step.
# ---------------------------------------------------------------------------

# The card «Otra…» of a creator's step: a race, lineage, class or subclass not in the list, written by hand (its name
# can wait: the master writes it later).
OTHER = "otra"


def _take_other(form, *names):
    """The fields whose radio says «Otra…»: emptied in the form's data (not a choice of the catalog) and returned."""
    chosen = set()
    if form.is_bound:
        data = form.data.copy()
        for name in names:
            if data.get(name) == OTHER:
                data[name] = ""
                chosen.add(name)
        form.data = data
    return chosen


class RaceStepForm(forms.Form):
    """The race and its lineage, from the catalog or written by hand («Otra raza», «Otro linaje»). A player's are kept
    out of the catalog lists and the master gives them their rules later; a master's NPC may use the master's own races."""
    race = forms.ModelChoiceField(Race.objects.filter(bespoke=False).order_by("name"), label="Raza", widget=forms.RadioSelect,
                                  required=False)
    subrace = forms.ModelChoiceField(Subrace.objects.filter(bespoke=False).order_by("name"), label="Linaje", required=False,
                                     widget=forms.RadioSelect)
    race_name = forms.CharField(label="Nombre de la raza", required=False, max_length=100,
                                help_text="Si aún no lo sabes, déjalo vacío: queda «Por concretar».")
    race_speed = forms.IntegerField(label="Velocidad (m)", required=False, min_value=0, max_value=200, initial=9)
    subrace_name = forms.CharField(label="Nombre del linaje", required=False, max_length=100,
                                   help_text="Vacío: queda «Por concretar».")

    def __init__(self, *args, npc=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.other = _take_other(self, "race", "subrace")
        if npc:
            self.fields["race"].queryset = Race.objects.order_by("name")  # the master's own races too
            self.fields["subrace"].queryset = Subrace.objects.order_by("name")

    def clean(self):
        cleaned = super().clean()
        race, subrace = cleaned.get("race"), cleaned.get("subrace")
        # A race of the list wins over a name left written; with none chosen, a name is a race of its own (or «Otra»).
        if race is None and ("race" in self.other or (cleaned.get("race_name") or "").strip()):
            cleaned["other_race"], cleaned["race"], cleaned["subrace"] = True, None, None
            cleaned["other_subrace"], cleaned["subrace_name"] = False, ""
            return cleaned
        cleaned["other_race"], cleaned["race_name"] = False, ""
        if race is None:
            if not self.has_error("race"):
                self.add_error("race", "Elige una raza o «Otra raza».")
            return cleaned
        if subrace is None and ("subrace" in self.other or (cleaned.get("subrace_name") or "").strip()):
            cleaned["other_subrace"] = True
            return cleaned
        cleaned["other_subrace"], cleaned["subrace_name"] = False, ""
        if subrace is not None and subrace.race_id != race.pk:
            self.add_error("subrace", f"{subrace} es un linaje de {subrace.race}, no de {race}.")
        elif subrace is None and race.subraces.filter(pk__in=self.fields["subrace"].queryset).exists():
            self.add_error("subrace", f"Elige el linaje de {race} o «Otro linaje».")
        return cleaned


class ClassStepForm(forms.Form):
    """The class and, if wanted already, its subclass: from the catalog or written by hand («Otra clase», «Otra
    subclase»). The subclass can wait: it is chosen on going up to level 3."""
    char_class = forms.ModelChoiceField(CharacterClass.objects.filter(bespoke=False).order_by("name"), label="Clase",
                                        widget=forms.RadioSelect, required=False)
    subclass = forms.ModelChoiceField(Subclass.objects.filter(bespoke=False).order_by("name"), label="Subclase", required=False,
                                      widget=forms.RadioSelect)
    class_name = forms.CharField(label="Nombre de la clase", required=False, max_length=100,
                                 help_text="Si aún no lo sabes, déjalo vacío: queda «Por concretar».")
    class_magic = forms.ChoiceField(label="Su magia", required=False, choices=CharacterClass.Magic.choices,
                                    initial=CharacterClass.Magic.NINGUNA)
    subclass_name = forms.CharField(label="Nombre de la subclase", required=False, max_length=100,
                                    help_text="Vacío: queda «Por concretar».")

    def __init__(self, *args, npc=False, aegis=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.other = _take_other(self, "char_class", "subclass")
        if npc:
            self.fields["char_class"].queryset = CharacterClass.objects.order_by("name")
            self.fields["subclass"].queryset = Subclass.objects.order_by("name")
        if not aegis:  # a campaign with the standard SRD: not our own classes
            self.fields["char_class"].queryset = self.fields["char_class"].queryset.filter(aegis_only=False)

    def clean(self):
        cleaned = super().clean()
        char_class, subclass = cleaned.get("char_class"), cleaned.get("subclass")
        if char_class is None and ("char_class" in self.other or (cleaned.get("class_name") or "").strip()):
            cleaned["other_class"], cleaned["char_class"] = True, None
        else:
            cleaned["other_class"], cleaned["class_name"] = False, ""
            if char_class is None:
                if not self.has_error("char_class"):
                    self.add_error("char_class", "Elige una clase o «Otra clase».")
                return cleaned
        if subclass is None and ("subclass" in self.other or (cleaned.get("subclass_name") or "").strip()):
            cleaned["other_subclass"], cleaned["subclass"] = True, None
            return cleaned
        cleaned["other_subclass"], cleaned["subclass_name"] = False, ""
        if subclass is not None and (char_class is None or subclass.char_class_id != char_class.pk):
            self.add_error("subclass", f"{subclass} es una subclase de {subclass.char_class}"
                                       f"{f', no de {char_class}' if char_class else ''}.")
        return cleaned


class ScoresStepForm(forms.Form):
    """Standard array (15, 14, 13, 12, 10, 8, one each) or point buy (27 points, 8 to 15).
    NPCs made by a master can also take any score from 1 to 30 («libre»)."""
    METHODS = [("estandar", "Valores estándar"), ("puntos", "Reparto de puntos")]
    FREE = ("libre", "Libre")
    method = forms.ChoiceField(choices=METHODS, label="Método", widget=forms.RadioSelect, initial="puntos")
    strength = forms.IntegerField(label="Fuerza", min_value=3, max_value=20)
    dexterity = forms.IntegerField(label="Destreza", min_value=3, max_value=20)
    constitution = forms.IntegerField(label="Constitución", min_value=3, max_value=20)
    intelligence = forms.IntegerField(label="Inteligencia", min_value=3, max_value=20)
    wisdom = forms.IntegerField(label="Sabiduría", min_value=3, max_value=20)
    charisma = forms.IntegerField(label="Carisma", min_value=3, max_value=20)

    def __init__(self, *args, free=False, **kwargs):
        super().__init__(*args, **kwargs)
        if free:
            self.fields["method"].choices = [*self.METHODS, self.FREE]
            for key in rules.ABILITY_KEYS:
                self.fields[key] = forms.IntegerField(label=self.fields[key].label, min_value=1, max_value=rules.MASTER_MAX_SCORE)

    def scores(self):
        return {key: self.cleaned_data[key] for key in rules.ABILITY_KEYS}

    def clean(self):
        cleaned = super().clean()
        if any(cleaned.get(key) is None for key in rules.ABILITY_KEYS):
            return cleaned
        values = [cleaned[key] for key in rules.ABILITY_KEYS]
        if cleaned.get("method") == "libre":
            return cleaned  # only offered to NPCs; each field already checks 1 to 30
        if cleaned.get("method") == "estandar":
            if sorted(values, reverse=True) != rules.STANDARD_ARRAY:
                raise forms.ValidationError("Con los valores estándar, reparte 15, 14, 13, 12, 10 y 8: uno en cada característica.")
        elif not all(value in rules.POINT_BUY_COST for value in values):
            raise forms.ValidationError("Con el reparto de puntos, cada característica va de 8 a 15.")
        elif rules.point_buy_spent(values) != rules.POINT_BUY_TOTAL:
            left = rules.POINT_BUY_TOTAL - rules.point_buy_spent(values)
            raise forms.ValidationError(
                f"Te quedan {left} puntos por gastar." if left > 0 else f"Te has pasado {-left} puntos de los {rules.POINT_BUY_TOTAL}.")
        return cleaned


class IdentityStepForm(forms.Form):
    name = forms.CharField(label="Nombre", max_length=100)
    portrait = ImagenURLFormField(label="Retrato", required=False, widget=SelectorImagen(encuadre="personaje"))
    background = forms.CharField(label="Trasfondo", required=False, max_length=10000, widget=forms.Textarea(attrs={"rows": 6}))
    player = forms.ModelChoiceField(User.objects.none(), label="Jugador", required=False)
    # NPCs only: level, hit points and armor class need not follow the rules (a bestiary entry, a boss...).
    level = forms.IntegerField(label="Nivel", required=False, min_value=1, max_value=rules.MAX_LEVEL, initial=1)
    hp = forms.IntegerField(label="Vida máxima", required=False, min_value=1, max_value=9999,
                            help_text="Vacía: la de la clase (dado de golpe + Constitución a nivel 1, y la media de cada nivel más).")
    ac = forms.IntegerField(label="Clase de armadura", required=False, min_value=0, max_value=60,
                            help_text="Vacía: 10 + el modificador de Destreza.")
    # A person of its own (Ausar el Vil) or a generic one (Bandido), game rule 25.
    unique_person = forms.TypedChoiceField(label="Quién es", required=False, coerce=lambda value: value == "1",
                                           empty_value=False, initial="0", widget=forms.RadioSelect,
                                           choices=[("0", "Uno genérico"), ("1", "Una persona con nombre")])
    NPC_ONLY = ("level", "hp", "ac", "unique_person")

    def __init__(self, *args, campaign=None, is_master=False, npc=False, **kwargs):
        super().__init__(*args, **kwargs)
        if is_master and not npc:
            self.fields["player"].queryset = campaign.players.order_by("username")
        else:
            del self.fields["player"]
        if not npc:
            for name in self.NPC_ONLY:
                del self.fields[name]


class BespokeWeaponFields(forms.Form):
    """A unique weapon written by the master. Leave the name empty for none."""
    STATS = [("str", "Fuerza"), ("dex", "Destreza")]
    weapon_name = forms.CharField(label="Nombre del arma única", required=False, max_length=100)
    weapon_description = forms.CharField(label="Su historia o lo que hace", required=False, max_length=3000,
                                         widget=forms.Textarea(attrs={"rows": 3}))
    weapon_damage = forms.CharField(label="Dados de daño", required=False, max_length=60,
                                    help_text="Por ejemplo «2d6» o «1d10 + 1d4». Vacío si solo hace daño fijo.")
    weapon_extra = forms.IntegerField(label="Daño fijo", required=False, min_value=-50, max_value=200, initial=0)
    weapon_stat_bonus = forms.ChoiceField(label="Suma al daño", required=False,
                                          choices=[("", "Nada"), *STATS])
    weapon_hit_bonus = forms.IntegerField(label="Bonificador de golpe", required=False, min_value=-20, max_value=40, initial=0)
    weapon_hit_stat = forms.ChoiceField(label="Golpea con", choices=STATS, initial="str", required=False)
    weapon_range = forms.IntegerField(label="Alcance (m)", required=False, min_value=0, max_value=1000, initial=1)
    weapon_pierce = forms.IntegerField(label="Penetrante", required=False, min_value=0, max_value=50,
                                       help_text="AP que ignora. 0 o vacío: nada.")
    weapon_shred = forms.IntegerField(label="Triturante", required=False, min_value=0, max_value=50,
                                      help_text="AP que quita después del golpe.")
    weapon_image = ImagenURLFormField(label="Imagen del arma", required=False, widget=SelectorImagen(encuadre="objeto"))

    def clean_weapon_damage(self):
        text = self.cleaned_data.get("weapon_damage", "")
        try:
            bespoke.parse_dice(text)
        except ValueError as error:
            raise forms.ValidationError(f"«{error}» no son dados: escribe por ejemplo 2d6 o 1d10 + 1d4.")
        return text

    def weapon_data(self):
        data = self.cleaned_data
        name = (data.get("weapon_name") or "").strip()
        if not name:
            return None
        return {"name": name, "description": data.get("weapon_description", ""),
                "dice": bespoke.parse_dice(data.get("weapon_damage")), "extra": data.get("weapon_extra") or 0,
                "stat_bonus": data.get("weapon_stat_bonus") or "", "hit_bonus": data.get("weapon_hit_bonus") or 0,
                "hit_stat": data.get("weapon_hit_stat") or "str", "range": data.get("weapon_range"),
                "pierce": data.get("weapon_pierce") or 0, "shred": data.get("weapon_shred") or 0,
                "image": data.get("weapon_image") or ""}


class BespokeArmorFields(forms.Form):
    """An armor of the master's own: its type and how many AP it gives in total."""
    armor_name = forms.CharField(label="Nombre de la armadura propia", required=False, max_length=100)
    armor_type = forms.ChoiceField(label="Tipo", required=False, choices=[])
    armor_ap = forms.IntegerField(label="AP en total", required=False, min_value=0, max_value=200, initial=0)
    armor_magic_ap = forms.IntegerField(label="AP mágico en total", required=False, min_value=0, max_value=200, initial=0)
    armor_image = ImagenURLFormField(label="Imagen de la armadura", required=False, widget=SelectorImagen(encuadre="objeto"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["armor_type"].choices = [(name, name) for name in bespoke.armor_type_names()]

    def armor_data(self):
        data = self.cleaned_data
        name = (data.get("armor_name") or "").strip()
        if not name:
            return None
        return {"name": name, "type": data.get("armor_type") or bespoke.ARMOR_TYPE_NAMES[0],
                "ap": data.get("armor_ap") or 0, "magic_ap": data.get("armor_magic_ap") or 0,
                "image": data.get("armor_image") or ""}


class EquipmentStepForm(BespokeWeaponFields, BespokeArmorFields):
    weapons = forms.ModelMultipleChoiceField(
        Item.objects.filter(weapon__isnull=False, template__isnull=True, bespoke=False, hidden=False).order_by("name"),
        label="Armas", required=False, widget=forms.CheckboxSelectMultiple)
    armor = forms.ModelChoiceField(
        Item.objects.filter(armor__isnull=False, template__isnull=True, bespoke=False, hidden=False).order_by("name"),
        label="Armadura", required=False, empty_label="Sin armadura", widget=forms.RadioSelect)

    def __init__(self, *args, npc=False, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        if npc:  # the master's own pieces made before can be chosen again
            self.fields["weapons"].queryset = Item.objects.filter(weapon__isnull=False, template__isnull=True).order_by("name")
            self.fields["armor"].queryset = Item.objects.filter(armor__isnull=False, template__isnull=True).order_by("name")
        if campaign is not None:  # the general catalog and this campaign's own pieces (game rule 27)
            for name in ("weapons", "armor"):
                self.fields[name].queryset = self.fields[name].queryset.for_campaign(campaign)
        if not npc:
            for name in list(self.fields):
                if name.startswith(("weapon_", "armor_")):
                    del self.fields[name]


def grouped_choices(none, queryset, group_of):
    """The choices of a select as <optgroup>s: an empty one first (`none`), then each object under its group's name."""
    groups = {}
    for obj in queryset:
        groups.setdefault(group_of(obj), []).append((obj.pk, obj.name))
    return [("", none), *groups.items()]


class CharacterMasterForm(forms.ModelForm):
    """Everything on a sheet, as the master wants it, whatever the rules say: level, hit
    points, AP, speed, scores up to 40... Only what keeps the data whole is checked (a subrace of
    its race, a subclass of its class). A race or class can also be written anew."""
    new_race = forms.CharField(label="O una raza nueva", required=False, max_length=100)
    new_race_speed = forms.IntegerField(label="Su velocidad (m)", required=False, min_value=0, max_value=200)
    new_class = forms.CharField(label="O una clase nueva", required=False, max_length=100)
    new_class_magic = forms.ChoiceField(label="Su magia", required=False, choices=CharacterClass.Magic.choices,
                                        initial=CharacterClass.Magic.NINGUNA)
    new_subrace = forms.CharField(label="O un linaje nuevo", required=False, max_length=100,
                                  help_text="De la raza elegida (o de la nueva).")
    new_subclass = forms.CharField(label="O una subclase nueva", required=False, max_length=100,
                                   help_text="De la clase elegida (o de la nueva).")

    class Meta:
        model = Character
        fields = ["name", "player", "status", "portrait", "background", "race", "subrace", "char_class", "subclass",
                  "level", "xp", "hp", "temp_hp", "ac", "own_speed", "temp_ap", "ap_bonus", "magic_ap_bonus", "inspiration",
                  "magic_points", "magic_points_bonus", *rules.ABILITY_KEYS, "dead", "acts_with", "in_party", "hidden",
                  "unique_person"]
        labels = {"name": "Nombre", "player": "Jugador", "status": "Estado", "portrait": "Retrato", "background": "Trasfondo",
                  "race": "Raza", "subrace": "Linaje", "char_class": "Clase", "subclass": "Subclase", "level": "Nivel",
                  "xp": "XP", "hp": "Vida máxima", "temp_hp": "Vida actual", "ac": "Clase de armadura",
                  "own_speed": "Velocidad propia (m)", "temp_ap": "AP actuales", "ap_bonus": "AP máximo extra",
                  "magic_ap_bonus": "AP mágico máximo extra",
                  "inspiration": "Inspiración", "magic_points": "Puntos de magia actuales",
                  "magic_points_bonus": "Ajuste de puntos de magia", "dead": "Muerto", "acts_with": "Actúa a la vez con",
                  "in_party": "En el grupo", "hidden": "Oculto a los jugadores", "unique_person": "Persona única",
                  **{key: rules.ABILITY_NAMES[key] for key in rules.ABILITY_KEYS}}
        help_texts = {"magic_points_bonus": "Se suma a lo que da la clase a su nivel (puede ser negativo).",
                      "own_speed": "Vacía: la de su raza. Para quien corre, vuela o se arrastra a otro paso.",
                      "temp_ap": "Puede pasar del máximo si tú lo quieres. El máximo sale de la armadura equipada (cámbiala "
                                 "abajo) más el AP máximo extra.",
                      "ap_bonus": "Se suma al máximo de AP de su armadura, o lo da sin armadura. Puede ser negativo.",
                      "magic_ap_bonus": "Se suma al AP mágico máximo de su armadura. Puede ser negativo.",
                      "level": "Cambiarlo aquí no aplica lo que da el nivel (subclase, mejoras): es tu decisión.",
                      "acts_with": "Una pareja que pelea como una sola (Shayne y Aurox): en los turnos, si van seguidos, "
                                   "tienen un único turno y entran juntos al combate. Vale para los dos.",
                      "in_party": "Un PNJ que acompaña al grupo por un tiempo o para siempre: sale en «El grupo», entra en "
                                  "los combates con él y los jugadores ven su ficha (no sus notas).",
                      "hidden": "Fuera de las listas que ven los jugadores, por si es un spoiler. Su jugador y los másteres "
                                "lo siguen viendo.",
                      "unique_person": "Una persona con nombre propio (Ausar el Vil): puede morir y guarda sus heridas de un "
                                       "combate a otro. Sin marcar, un PNJ genérico (Bandido): no muere y entra en cada "
                                       "combate a tope.",
                      # The model's own help is for developers; the editor shows these numbers beside their names.
                      "hp": "", "temp_hp": "", "ac": "", "portrait": ""}
        widgets = {"name": forms.TextInput(attrs={"class": "entrada-titulo", "autocomplete": "off"}),
                   "background": forms.Textarea(attrs={"rows": 4}),
                   "status": forms.RadioSelect, "in_party": forms.RadioSelect}

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["player"].queryset = campaign.players.order_by("username") if campaign else User.objects.none()
        self.fields["player"].required = False
        self.fields["player"].empty_label = "Sin jugador"
        self.fields["race"].required = self.fields["char_class"].required = False
        self.fields["race"].queryset = Race.objects.order_by("name")
        self.fields["race"].empty_label = "Elige una raza"
        self.fields["char_class"].queryset = CharacterClass.objects.order_by("name")
        self.fields["char_class"].empty_label = "Elige una clase"
        # Lineages and subclasses, grouped under their race and class: the editor shows only those of the one chosen.
        self.fields["subrace"].queryset = Subrace.objects.select_related("race").order_by("race__name", "name")
        self.fields["subrace"].label_from_instance = lambda s: f"{s.race} · {s.name}"
        self.fields["subrace"].widget.choices = grouped_choices(
            "Sin linaje", self.fields["subrace"].queryset, lambda s: s.race.name)
        self.fields["subrace"].widget.attrs["data-segun"] = "race"
        self.fields["subclass"].queryset = Subclass.objects.select_related("char_class").order_by("char_class__name", "name")
        self.fields["subclass"].label_from_instance = lambda s: f"{s.char_class} · {s.name}"
        self.fields["subclass"].widget.choices = grouped_choices(
            "Sin subclase", self.fields["subclass"].queryset, lambda s: s.char_class.name)
        self.fields["subclass"].widget.attrs["data-segun"] = "char_class"
        for key in rules.ABILITY_KEYS:
            self.fields[key] = forms.IntegerField(label=rules.ABILITY_NAMES[key], min_value=1, max_value=rules.MASTER_MAX_SCORE)
        self.fields["level"] = forms.IntegerField(label="Nivel", min_value=1, max_value=rules.MAX_LEVEL,
                                                  help_text=self.Meta.help_texts["level"])
        if self.instance.is_npc:
            del self.fields["player"], self.fields["status"]
            # Its partner: another NPC template of the campaign (a copy keeps its template's).
            key = self.instance.template_id or self.instance.pk
            self.fields["acts_with"].queryset = (npc_templates_for(campaign).exclude(pk=key).order_by("name")
                                                 if campaign else Character.objects.none())
            self.fields["acts_with"].empty_label = "Nadie: actúa solo"
        else:
            del self.fields["acts_with"], self.fields["in_party"], self.fields["unique_person"]

    def save(self, commit=True):
        """A pair goes both ways: its new partner acts with it too, and an old one stops."""
        before = Character.objects.filter(pk=self.instance.pk).values_list("acts_with_id", flat=True).first()
        character = super().save(commit)
        if commit and "acts_with" in self.fields and character.template_id is None:
            partner = character.acts_with_id
            if before and before != partner:
                Character.objects.filter(pk=before, acts_with=character).update(acts_with=None)
            if partner:
                Character.objects.filter(pk=partner).update(acts_with=character)
        return character

    def clean(self):
        cleaned = super().clean()
        if "unique_person" in self.fields and cleaned.get("dead") and not cleaned.get("unique_person"):
            self.add_error("dead", "Un PNJ genérico no muere: márcalo como persona única o quita «Muerto».")
        if (cleaned.get("new_race") or "").strip():
            cleaned["race"] = bespoke.race(cleaned["new_race"], cleaned.get("new_race_speed"))
            cleaned["subrace"] = None
        elif cleaned.get("race") is None:
            self.add_error("race", "Elige una raza o escribe una nueva.")
        if (cleaned.get("new_class") or "").strip():
            cleaned["char_class"] = bespoke.char_class(cleaned["new_class"], cleaned.get("new_class_magic"))
            cleaned["subclass"] = None
        elif cleaned.get("char_class") is None:
            self.add_error("char_class", "Elige una clase o escribe una nueva.")
        # A lineage or a subclass written anew, of the race and class it ends up with.
        if (cleaned.get("new_subrace") or "").strip() and cleaned.get("race"):
            cleaned["subrace"] = bespoke.subrace(cleaned["race"], cleaned["new_subrace"])
        if (cleaned.get("new_subclass") or "").strip() and cleaned.get("char_class"):
            cleaned["subclass"] = bespoke.subclass(cleaned["char_class"], cleaned["new_subclass"])
        race, subrace = cleaned.get("race"), cleaned.get("subrace")
        if race and subrace and subrace.race_id != race.pk:
            self.add_error("subrace", f"{subrace.name} es un linaje de {subrace.race}, no de {race}.")
        char_class, subclass = cleaned.get("char_class"), cleaned.get("subclass")
        if char_class and subclass and subclass.char_class_id != char_class.pk:
            self.add_error("subclass", f"{subclass.name} es una subclase de {subclass.char_class}, no de {char_class}.")
        if cleaned.get("magic_points") is not None and cleaned["magic_points"] < 0:
            self.add_error("magic_points", "No pueden ser negativos.")
        if char_class and cleaned.get("magic_points") is not None and cleaned.get("level"):
            top = max(0, rules.class_magic_points(char_class.magic, cleaned["level"]) + (cleaned.get("magic_points_bonus") or 0))
            if cleaned["magic_points"] > top:
                self.add_error("magic_points", f"Con su clase, nivel y ajuste el máximo es {top}: sube el ajuste si quieres más.")
        return cleaned


class EquippedArmorForm(forms.Form):
    """The armor the character wears, changed by the master: its type and its AP."""
    worn_type = forms.ChoiceField(label="Tipo", choices=[])
    worn_ap = forms.IntegerField(label="AP en total", min_value=0, max_value=200)
    worn_magic_ap = forms.IntegerField(label="AP mágico en total", min_value=0, max_value=200)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["worn_type"].choices = [(name, name) for name in bespoke.armor_type_names()]


class UniqueSkillForm(forms.Form):
    """A unique skill (or a boss's gimmick) as the player proposes it, or as a master writes or approves it, by its
    parts: the rule of the game it breaks, what it does, its steps, its small print, how to run it by hand at the table
    and how it is beaten (dynamics.compose joins them into one text, cleaned_data["description"]). Only the name and
    what it does (in a sentence or in steps) are needed; a form that sends a whole text in `description` keeps it."""
    name = forms.CharField(label="Nombre", max_length=100,
                           error_messages={"required": "Ponle un nombre a la habilidad única."})
    rule = forms.CharField(
        label="Regla del juego que rompe", max_length=200, required=False,
        help_text="La regla normal que en su combate deja de cumplirse, para que el combate sea único. "
                  "Ej.: «eliges a quién atacas», «moverse es seguro».")
    description = forms.CharField(label="Qué hace, en pocas palabras", max_length=3000, required=False,
                                  widget=forms.Textarea(attrs={"rows": 2}))
    steps = forms.CharField(
        label="Cómo funciona, paso a paso", max_length=3000, required=False, widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Un paso por línea, con números concretos (metros, CD, dados, PV). «Etiqueta: texto» resalta la etiqueta.")
    notes = forms.CharField(label="Usos, recarga y duración", max_length=300, required=False,
                            help_text="Ej.: «1 uso; se recarga con un descanso largo. Dura 3 rondas.»")
    table = forms.CharField(
        label="Cómo llevarlo en mesa, a mano", max_length=600, required=False, widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Qué se pone sobre la mesa para llevarlo sin la web: fichas, un dado como contador, una carta, un cordel…")
    counter = forms.CharField(
        label="Cómo se le gana", max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Lo que el grupo puede hacer con lo que ya tiene para darle la vuelta.")

    PARTS = ("rule", "description", "steps", "notes", "table", "counter")

    def clean(self):
        cleaned = super().clean()
        what = (cleaned.get("description") or "").strip() or (cleaned.get("steps") or "").strip()
        text = compose(*(cleaned.get(part, "") for part in self.PARTS))
        if len(text) > 6000:
            self.add_error("steps", "Es demasiado largo: déjalo en menos de 6000 caracteres.")
        cleaned["description"] = text
        cleaned["what"] = what
        if not what and self.fields["name"].required:
            self.add_error("description", "Describe qué hace la habilidad única: en una frase o paso a paso.")
        return cleaned


class UniqueSkillStepForm(UniqueSkillForm):
    """Creator step: optional, but a name needs what it does and the other way round."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = False

    def clean(self):
        cleaned = super().clean()
        name = (cleaned.get("name") or "").strip()
        if name and not cleaned.get("what"):
            self.add_error("description", "Describe qué hace la habilidad única, o deja también el nombre en blanco.")
        if cleaned.get("description") and not name:
            self.add_error("name", "Ponle un nombre a la habilidad única, o deja también lo demás en blanco.")
        return cleaned


# ---------------------------------------------------------------------------
# Subir de nivel: one level at a time. The view works out what the level gives
# (`plan`) and the form keeps only the fields that level needs.
# ---------------------------------------------------------------------------

class LevelUpForm(forms.Form):
    """Hit points, the subclass at level 3, at the feat levels the ability score
    improvement or a feat, and in the SRD new spells. Hit points: in Aegis the 1d4
    rolled at the table, in the SRD the class hit die (fixed or rolled), both +
    Constitution. The improvement is two +1: the same score twice is +2."""
    SCORES = [(key, ScoresStepForm.base_fields[key].label) for key in rules.ABILITY_KEYS]
    IMPROVEMENT = "caracteristica"
    HP_METHODS = [("fijo", "Valor fijo"), ("tirar", "Tirar el dado")]

    hp_roll = forms.IntegerField(
        min_value=1, max_value=rules.LEVEL_UP_HIT_DIE, label=f"Resultado del 1d{rules.LEVEL_UP_HIT_DIE}",
        error_messages={"required": f"Escribe el resultado del 1d{rules.LEVEL_UP_HIT_DIE}.",
                        "min_value": f"El 1d{rules.LEVEL_UP_HIT_DIE} da de 1 a {rules.LEVEL_UP_HIT_DIE}.",
                        "max_value": f"El 1d{rules.LEVEL_UP_HIT_DIE} da de 1 a {rules.LEVEL_UP_HIT_DIE}."})
    # SRD: the class hit die, fixed or rolled; typed when the class does not say which die it uses.
    hp_method = forms.ChoiceField(choices=HP_METHODS, initial="fijo", label="Puntos de golpe", widget=forms.RadioSelect)
    hp_gain = forms.IntegerField(min_value=1, max_value=99, label="Puntos de golpe ganados")
    subclass = forms.ModelChoiceField(Subclass.objects.none(), label="Subclase", widget=forms.RadioSelect, required=False)
    # «Otra subclase»: one not in the list, written by hand (its name can wait for the master).
    subclass_name = forms.CharField(label="Nombre de la subclase", required=False, max_length=100,
                                    help_text="Vacío: queda «Por concretar».")
    spells = forms.ModelMultipleChoiceField(Spell.objects.none(), required=False, label="Conjuros nuevos",
                                            widget=forms.CheckboxSelectMultiple)
    # At a feat level with feats to choose: "caracteristica" or the pk of a feat.
    choice = forms.ChoiceField(label="Mejora de característica o dote", widget=forms.RadioSelect,
                               error_messages={"required": "Elige la mejora de característica o una dote."})
    asi_first = forms.ChoiceField(choices=SCORES, label="+1 a", required=False)
    asi_second = forms.ChoiceField(choices=SCORES, label="+1 a", required=False)

    def __init__(self, *args, character, plan, **kwargs):
        super().__init__(*args, **kwargs)
        self.character, self.plan = character, plan
        if plan["aegis"]:
            del self.fields["hp_method"], self.fields["hp_gain"]
        else:
            del self.fields["hp_roll"]
            del self.fields["hp_method" if plan["die"] is None else "hp_gain"]
        if plan["spells"]:
            self.fields["spells"].queryset = Spell.objects.filter(pk__in=[spell.pk for spell in plan["spells"]])
        else:
            del self.fields["spells"]
        self.other = _take_other(self, "subclass")
        if plan["subclass_level"]:
            self.fields["subclass"].queryset = Subclass.objects.filter(pk__in=[s["subclass"].pk for s in plan["subclasses"]])
        else:
            del self.fields["subclass"], self.fields["subclass_name"]
        if not plan["feat_level"]:
            del self.fields["choice"], self.fields["asi_first"], self.fields["asi_second"]
        elif plan["feats"]:
            self.fields["choice"].choices = [(self.IMPROVEMENT, "Mejora de característica")] + [
                (str(feat.pk), feat.name) for feat in plan["feats"]]
        else:
            del self.fields["choice"]  # no feats to choose: the improvement it is

    def clean_spells(self):
        spells = self.cleaned_data["spells"]
        cantrips = sum(1 for spell in spells if spell.level == 0)
        if cantrips > self.plan["new_cantrips"]:
            n = self.plan["new_cantrips"]
            raise forms.ValidationError(f"Elige como mucho {n} {'truco nuevo' if n == 1 else 'trucos nuevos'}.")
        if len(spells) - cantrips > self.plan["new_spells"]:
            n = self.plan["new_spells"]
            raise forms.ValidationError(f"Elige como mucho {n} {'conjuro nuevo' if n == 1 else 'conjuros nuevos'} de nivel 1 o más.")
        return spells

    def feat(self):
        """The feat chosen instead of the ability score improvement, or None."""
        choice = self.cleaned_data.get("choice")
        if not choice or choice == self.IMPROVEMENT:
            return None
        return next(feat for feat in self.plan["feats"] if str(feat.pk) == choice)

    def increases(self):
        """{ability key: points} of the ability score improvement, {} if there is none."""
        if not self.plan["feat_level"] or self.feat() is not None:
            return {}
        points = {}
        for name in ("asi_first", "asi_second"):
            key = self.cleaned_data.get(name)
            if key:
                points[key] = points.get(key, 0) + 1
        return points

    def other_subclass(self):
        """«Otra subclase» chosen (or a name written with none of the list): the name, maybe empty; else None."""
        if "subclass" not in self.fields or self.cleaned_data.get("subclass") is not None:
            return None
        name = (self.cleaned_data.get("subclass_name") or "").strip()
        return name if ("subclass" in self.other or name) else None

    def clean(self):
        cleaned = super().clean()
        if "subclass" in self.fields and cleaned.get("subclass") is None and self.other_subclass() is None \
                and not self.has_error("subclass"):
            self.add_error("subclass", "Elige una subclase o «Otra subclase».")
        if not self.plan["feat_level"] or self.feat() is not None or self.errors.get("choice"):
            return cleaned
        for name in ("asi_first", "asi_second"):
            if not cleaned.get(name):
                self.add_error(name, "Elige a qué característica va este punto.")
        labels = dict(self.SCORES)
        for key, points in self.increases().items():
            if getattr(self.character, key) + points > rules.MAX_SCORE:
                self.add_error(None, f"{labels[key]} no puede pasar de {rules.MAX_SCORE}: "
                                     f"tiene {getattr(self.character, key)}.")
        return cleaned


# ---------------------------------------------------------------------------
# Asistente de campaña: one tab after another, from the basic data to the world,
# its places, factions, NPCs, lore, plots and the first session.
# ---------------------------------------------------------------------------

class CampaignBasicsForm(forms.ModelForm):
    """Tab 1: the least a campaign needs. Whoever creates it becomes its master."""

    class Meta:
        model = Campaign
        fields = ["name", "description", "start_date", "ruleset", "status"]
        labels = {"name": "Nombre de la campaña", "description": "De qué va", "start_date": "Fecha de inicio",
                  "ruleset": "Reglamento", "status": "Estado"}
        help_texts = {"description": "La premisa, en pocas líneas. La leen los jugadores.",
                      "ruleset": "Aegis es nuestra variante del SRD (vida 1d4 por nivel, habilidades únicas...). Se puede cambiar luego.",
                      "start_date": "El día en que empezó (o empezará) a jugarse."}
        widgets = {"description": forms.Textarea(attrs={"rows": 4, "placeholder": "Un mundo, un conflicto, un gancho para el grupo…"}),
                   "ruleset": forms.RadioSelect, "status": forms.RadioSelect,
                   "start_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   # As big as the title it will be (editores.css).
                   "name": forms.TextInput(attrs={"class": "entrada-titulo", "placeholder": "Nombre de la campaña",
                                                  "autocomplete": "off"})}


class CampaignConfigForm(forms.ModelForm):
    """«Configuración de la campaña», its general part: the first tab of the assistant (CampaignBasicsForm), its
    clock in the world and the master's notice, in one form."""

    class Meta:
        model = Campaign
        fields = ["name", "description", "start_date", "ruleset", "status", "notice", "world_year", "world_day", "time_zone"]
        labels = {**CampaignBasicsForm.Meta.labels, "notice": "Aviso del máster", "world_year": "Año en el mundo",
                  "world_day": "Día en el mundo", "time_zone": "Zona horaria"}
        help_texts = {**CampaignBasicsForm.Meta.help_texts,
                      "ruleset": "Aegis es nuestra variante del SRD (vida 1d4 por nivel, habilidades únicas...). "
                                 "Cuenta desde la próxima subida de nivel, personaje o habilidad única.",
                      "notice": "Sale en la portada de la campaña: la próxima sesión, qué traer...",
                      "world_year": "El año en curso dentro del mundo, como lo contéis: «2401-2402 dk».",
                      "world_day": "El día en el mundo, p. ej. «3 de Brumario». Vacío: no se dice.",
                      "time_zone": "El reloj que comparte todo el mundo de la campaña (la capa del tiempo del mapa lo muestra)."}
        widgets = {**CampaignBasicsForm.Meta.widgets, "notice": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["time_zone"].widget = forms.Select(choices=time_zone_choices())


class UserSettingsForm(forms.ModelForm):
    """«Configuración»: what each user sets for themselves (preferences.py)."""
    language = forms.ChoiceField(label=_l("Idioma"),
                                 help_text=_l("El de las páginas, entres desde donde entres. También está en el engranaje."))

    class Meta:
        model = User
        fields = ["avatar", "first_name", "bio", "email", "language", "text_size", "high_contrast", "motion",
                  "show_backdrop", "sheet_view", "login_notice"]
        labels = {"avatar": _l("Foto de perfil"), "bio": _l("Sobre ti"), "first_name": _l("Nombre que ven los demás"), "email": _l("Correo electrónico"),
                  "text_size": _l("Tamaño de la letra"), "high_contrast": _l("Contraste alto"),
                  "motion": _l("Animaciones y clima en movimiento"), "show_backdrop": _l("Fondo y clima de la campaña"),
                  "sheet_view": _l("Cómo abrir las fichas"), "login_notice": _l("Avisos al entrar")}
        help_texts = {"avatar": _l("Sube una (o arrástrala, o pega su enlace) y elige qué parte se ve. Sale en tu perfil, en el engranaje y donde aparezcas en las mesas."),
                      "bio": _l("Lo que quieras contar: quién eres, a qué te gusta jugar, tus personajes favoritos… Admite **negrita**, *cursiva*, _subrayado_ y -tachado-."),
                      "first_name": _l("En la cabecera, en los avisos y en la mesa. Vacío: tu usuario."),
                      "email": _l("Solo para ti y los administradores: no lo ve nadie más."),
                      "text_size": _l("Agranda o achica toda la página, letra y botones."),
                      "high_contrast": _l("Texto más oscuro y líneas más marcadas."),
                      "motion": _l("Reducido: sin animaciones, y la lluvia, la nieve o la niebla quietas."),
                      "show_backdrop": _l("La imagen difuminada detrás de las páginas y la lluvia, nieve… dibujadas encima."),
                      "sheet_view": _l("La vista con la que se abre cualquier ficha. Se cambia también en cada ficha."),
                      "login_notice": _l("Al entrar, te dice cuántos avisos tienes sin leer.")}
        widgets = {"text_size": forms.RadioSelect, "motion": forms.RadioSelect, "sheet_view": forms.RadioSelect,
                   "first_name": forms.TextInput(attrs={"autocomplete": "given-name", "maxlength": 150}),
                   "email": forms.EmailInput(attrs={"autocomplete": "email"}),
                   "bio": forms.Textarea(attrs={"rows": 6, "maxlength": User.BIO_MAX})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.conf import settings
        self.fields["language"].choices = list(settings.LANGUAGES)
        self.fields["avatar"].widget.nombre = self.instance.display_name  # the name on the preview of the framing
        for name in ("text_size", "motion", "sheet_view"):  # the model's labels, in the page's language
            self.fields[name].choices = [(value, gettext(label)) for value, label in self.fields[name].choices]
        if not self.instance.language:  # never chosen: the one the pages are in now
            self.initial["language"] = translation.get_language()


class CampaignTableForm(forms.ModelForm):
    """Tab 2: who sits at the table, and the master's notice on the home page."""

    class Meta:
        model = Campaign
        fields = ["masters", "players", "notice"]
        labels = {"masters": "Másters", "players": "Jugadores", "notice": "Aviso del máster"}
        help_texts = {"masters": "Quienes dirigen: ven y cambian todo, también los secretos.",
                      "players": "Ven lo que reveles. Cada uno creará su personaje desde «Personajes».",
                      "notice": "Sale en la portada de la campaña: la próxima sesión, qué traer..."}
        widgets = {"masters": forms.CheckboxSelectMultiple, "players": forms.CheckboxSelectMultiple,
                   "notice": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        users = User.objects.order_by("username")
        self.fields["masters"].queryset = users
        self.fields["players"].queryset = users
        self.fields["players"].required = False

    def clean(self):
        cleaned = super().clean()
        masters, players = cleaned.get("masters"), cleaned.get("players")
        if masters is not None and self.user is not None and self.user not in masters:
            self.add_error("masters", "Tú tienes que seguir siendo máster de la campaña.")
        if masters is not None and players is not None:
            both = sorted(u.username for u in set(masters) & set(players))
            if both:
                self.add_error("players", f"{', '.join(both)} no puede ser máster y jugador a la vez.")
        return cleaned


class CampaignWorldForm(forms.ModelForm):
    """Tab 3, the campaign's part: when it is in the world, and the cover of its home page."""

    class Meta:
        model = Campaign
        fields = ["world_year", "world_day", "time_zone", "cover"]
        labels = {"world_year": "Año en el mundo", "world_day": "Día en el mundo", "time_zone": "Zona horaria", "cover": "Portada"}
        help_texts = {"world_year": "Por ejemplo «2401 dk» o «año 1203».", "world_day": "Por ejemplo «Día 9 de Brumaluz».",
                      "cover": "La imagen de la portada de la campaña.",
                      "time_zone": "El reloj que comparte todo el mundo de la campaña (la capa del tiempo del mapa lo muestra)."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The list comes from the machine's time zone data, so it is built here and not in the model.
        self.fields["time_zone"].widget = forms.Select(choices=time_zone_choices())


class WorldPageForm(forms.Form):
    """Tab 3, the world itself: its page in «Mundo», at the top of every place."""
    title = forms.CharField(label="Nombre del mundo", max_length=200,
                            help_text="El continente, el reino o el plano donde pasa todo. Los lugares irán dentro.")
    summary = forms.CharField(label="Resumen", required=False, widget=forms.Textarea(attrs={"rows": 2}),
                              help_text="Una frase: sale al pasar el ratón por un enlace al mundo.")
    body = forms.CharField(label="Lo que sabe el grupo", required=False, widget=forms.Textarea(attrs={"rows": 7}),
                           help_text="Geografía, países, idiomas, religiones, cómo se cuentan los años... Escribe [[Nombre]] para enlazar otra página.")
    secret = forms.CharField(label="Secreto del máster", required=False, widget=forms.Textarea(attrs={"rows": 4}),
                             help_text="La verdad del mundo, que los jugadores no ven.")
    revealed = forms.BooleanField(label="Los jugadores ven esta página", required=False, initial=True)


class CampaignMapForm(forms.ModelForm):
    """Tab 4: a map with its image. Its places are put on it later, with a click."""

    class Meta:
        model = Map
        fields = ["name", "image"]
        labels = {"name": "Nombre del mapa", "image": "Imagen del mapa"}
        help_texts = {"image": "JPG, PNG o WebP. Los lugares se ponen encima desde «Mapa», pulsando donde están."}


class WorldEntryForm(forms.Form):
    """One page of a list tab (a place, a faction, an NPC, an object or a story)."""
    title = forms.CharField(label="Nombre", max_length=200)
    category = forms.ChoiceField(label="Tipo", choices=[])
    parent = forms.ModelChoiceField(Page.objects.none(), label="Dentro de", required=False,
                                    help_text="Un lugar o una facción a la que pertenece.")
    summary = forms.CharField(label="Resumen", required=False, max_length=500, help_text="Una frase.")
    body = forms.CharField(label="Lo que sabe el grupo", required=False, widget=forms.Textarea(attrs={"rows": 4}))
    secret = forms.CharField(label="Secreto del máster", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    revealed = forms.BooleanField(label="Los jugadores la ven", required=False,
                                  help_text="Sin marcar, solo existe para ti hasta que la reveles.")

    def __init__(self, *args, campaign=None, categories=(), default_parent=None, **kwargs):
        super().__init__(*args, **kwargs)
        if len(categories) == 1:
            self.fields["category"].widget = forms.HiddenInput()
        else:
            self.fields["category"].widget = forms.RadioSelect()  # one click: «Objeto» or «Historia»
        self.fields["category"].choices = [(key, label) for key, label in Page.Category.choices if key in categories]
        self.fields["category"].initial = categories[0] if categories else None
        self.fields["parent"].queryset = Page.objects.filter(
            campaign=campaign, category__in=Page.PARENT_CATEGORIES).order_by("title")
        self.fields["parent"].initial = default_parent
        self.fields["parent"].empty_label = "Ninguno"


WorldEntryFormSet = forms.formset_factory(WorldEntryForm, extra=3)


class PlotForm(forms.Form):
    """One plot of tab 9: an adventure (an arc) or one of its missions, with its objectives."""
    title = forms.CharField(label="Título", max_length=200)
    parent = forms.ModelChoiceField(Quest.objects.none(), label="Dentro de la aventura", required=False,
                                    empty_label="Ninguna: es una aventura",
                                    help_text="Elige una para que esta sea una de sus misiones.")
    status = forms.ChoiceField(label="Estado", choices=Quest.Status.choices, initial=Quest.Status.ACTIVA)
    description = forms.CharField(label="De qué va", required=False, widget=forms.Textarea(attrs={"rows": 3}),
                                  help_text="Los jugadores la leen.")
    objectives = forms.CharField(label="Objetivos", required=False, widget=forms.Textarea(attrs={"rows": 3}),
                                 help_text="Uno por línea.")
    hidden_objectives = forms.CharField(label="Objetivos ocultos", required=False, widget=forms.Textarea(attrs={"rows": 2}),
                                        help_text="Uno por línea. Los jugadores ven «Objetivo oculto» hasta que lo marques cumplido.")
    secret = forms.CharField(label="Secreto del máster", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    hidden = forms.BooleanField(label="Oculta: los jugadores no la ven", required=False)

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].queryset = Quest.objects.filter(campaign=campaign, parent__isnull=True).order_by("title")


PlotFormSet = forms.formset_factory(PlotForm, extra=2)


# ---------------------------------------------------------------------------
# Rumores
# ---------------------------------------------------------------------------

class RumourForm(CampaignFormMixin, forms.ModelForm):
    """A rumour, written by a master. Who said it: a page of the world (an NPC or a faction)
    or free text; where: a place of the world; when: a session."""

    class Meta:
        model = Rumour
        fields = ["category", "text", "source_page", "source", "place", "session", "truth", "published"]
        labels = {"category": "Categoría", "text": "Qué se dice", "source_page": "Quién lo dijo (del Mundo)",
                  "source": "Quién lo dijo (si no tiene página)", "place": "Dónde se oyó", "session": "En qué sesión",
                  "truth": "Qué hay de verdad (solo lo ves tú)", "published": "Publicado: los jugadores lo ven"}
        help_texts = {"text": "Escribe [[Nombre]] para enlazar una página del Mundo.",
                      "source_page": "Un PNJ o una facción de «Mundo». Los jugadores solo ven el enlace si la página está revelada.",
                      "source": "Por ejemplo «Una tabernera de Puerto Gris» o «Un pregonero».",
                      "place": "Un lugar de «Mundo».", "session": "", "category": "",
                      "truth": "Los jugadores nunca lo ven.", "published": "Si no, solo lo ven los másters."}
        widgets = {"text": forms.Textarea(attrs={"rows": 4}), "truth": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        pages = Page.objects.filter(campaign=self.campaign).order_by("title")
        fields = self.fields
        fields["category"].queryset = RumourCategory.objects.filter(campaign=self.campaign)
        fields["source_page"].queryset = pages.filter(category__in=[Page.Category.PNJ, Page.Category.FACCION])
        fields["place"].queryset = pages.filter(category=Page.Category.LUGAR)
        fields["session"].queryset = Session.objects.filter(campaign=self.campaign).order_by("-number")
        fields["session"].label_from_instance = lambda session: f"Sesión {session.number}: {session.title}"
        for name, empty in (("category", "— Sin categoría —"), ("source_page", "— Nadie del Mundo —"),
                            ("place", "— Ningún lugar —"), ("session", "— Ninguna —")):
            fields[name].empty_label = empty


class RumourCategoryForm(forms.ModelForm):
    class Meta:
        model = RumourCategory
        fields = ["name", "color"]
        labels = {"name": "Nombre", "color": "Color"}
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        if campaign is not None:
            self.instance.campaign = campaign

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        others = RumourCategory.objects.filter(campaign=self.campaign, name__iexact=name).exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError("Ya hay una categoría con ese nombre.")
        return name


# ---------------------------------------------------------------------------
# Ajustes de la mesa: the master's counters (counters.py)
# ---------------------------------------------------------------------------

class CounterForm(forms.ModelForm):
    """A counter of the campaign: what it measures, how it is drawn, on which sheets, its range and its thresholds."""

    class Meta:
        model = Counter
        fields = ["name", "icon", "kind", "scope", "chosen", "minimum", "maximum", "start", "color", "description", "levels",
                  "players_see", "players_edit", "in_combat", "active"]
        labels = {"name": "Nombre", "icon": "Icono (un emoji, opcional)", "kind": "Cómo se dibuja", "scope": "En qué fichas",
                  "chosen": "Las fichas elegidas", "minimum": "Mínimo", "maximum": "Máximo", "start": "Empieza en",
                  "color": "Color", "description": "Qué mide y cuándo sube o baja",
                  "levels": "Umbrales: qué pasa al llegar a cada valor",
                  "players_see": "Los jugadores lo ven", "players_edit": "Los jugadores lo cambian en sus personajes",
                  "in_combat": "Sale en las cartas del combate", "active": "Activo ahora"}
        help_texts = {
            "levels": "Uno por línea: «≤3: Asustado: desventaja en ataques», «≥8: …», «5: …» o «3-5: …». "
                      "En una escala, «0: Calmado», «1: Inquieto»… dan nombre a cada paso.",
            "chosen": "Solo si eliges «Solo las fichas que elija»: por ejemplo, quienes bajan a la cripta.",
            "active": "Apágalo al acabar el evento: se guarda con sus valores, sin verse.",
            "start": "Con un reloj, las partes llenas al empezar (normalmente 0).",
        }
        widgets = {"kind": forms.RadioSelect, "scope": forms.RadioSelect, "chosen": forms.CheckboxSelectMultiple,
                   "description": forms.Textarea(attrs={"rows": 2}), "levels": forms.Textarea(attrs={"rows": 4}),
                   "color": ColorPaletteWidget(attrs={"aria-label": "Color"}),
                   "icon": forms.TextInput(attrs={"size": 4, "maxlength": 8})}

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        if campaign is not None:
            self.instance.campaign = campaign
            self.fields["chosen"].queryset = (Character.objects.filter(campaigns=campaign)
                                              .order_by("is_npc", "name").only("id", "name", "is_npc"))
        self.fields["chosen"].required = False
        self.fields["color"].required = True

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("scope") == Counter.Scope.ELEGIDOS and not cleaned.get("chosen"):
            self.add_error("chosen", "Elige al menos una ficha.")
        return cleaned


# ---------------------------------------------------------------------------
# Mapa: capa del tiempo
# ---------------------------------------------------------------------------

class WeatherRegionForm(forms.Form):
    """A region of the map linked to a real place. The region: a location of the map, or a
    polygon drawn on it (x,y in % of the image). The place: what the master typed, found with
    Open-Meteo's geocoding (or coordinates), unless a suggestion already set latitude/longitude."""
    name = forms.CharField(label="Nombre de la región", max_length=100)
    location = forms.ModelChoiceField(MapLocation.objects.none(), label="Un lugar del mapa", required=False,
                                      empty_label="— Dibujarla en el mapa —")
    points = forms.CharField(label="Puntos del dibujo", required=False, widget=forms.HiddenInput)
    place = forms.CharField(label="Lugar real", max_length=200,
                            help_text="Un país, una ciudad («Bilbao, España») o coordenadas («43.26, -2.93»).")
    latitude = forms.FloatField(required=False, min_value=-90, max_value=90, widget=forms.HiddenInput)
    longitude = forms.FloatField(required=False, min_value=-180, max_value=180, widget=forms.HiddenInput)

    def __init__(self, *args, map=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.map = map
        if map is not None:
            self.fields["location"].queryset = map.locations.order_by("name")

    def clean_points(self):
        if not self.cleaned_data.get("points"):
            return []
        points = parse_path(self.cleaned_data["points"])
        if points is None:
            raise forms.ValidationError("El dibujo no es válido: vuelve a dibujar la región.")
        return points

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("location") and len(cleaned.get("points") or []) < 3:
            self.add_error(None, "Elige un lugar del mapa o dibuja la región con al menos 3 puntos.")
        text = (cleaned.get("place") or "").strip()
        if not text:
            return cleaned
        lat, lon = cleaned.get("latitude"), cleaned.get("longitude")
        if lat is not None and lon is not None:  # a suggestion was chosen
            cleaned["place_name"] = text
            return cleaned
        try:
            found = weather.search_places(text, limit=1)
        except weather.WeatherUnavailable:
            self.add_error("place", "Ahora no se puede buscar el lugar. Escribe sus coordenadas («43.26, -2.93»).")
            return cleaned
        if not found:
            self.add_error("place", "No encuentro ese lugar. Prueba con «Ciudad, País» o con coordenadas.")
            return cleaned
        cleaned.update(place_name=found[0]["name"], latitude=found[0]["latitude"], longitude=found[0]["longitude"])
        return cleaned


# ---------------------------------------------------------------------------
# El catálogo del máster (game rule 27): weapons, armor, items and spells, made, changed and deleted by the masters.
# A piece made in a campaign is that campaign's. Changing a weapon template changes every copy (game rule 26).
# ---------------------------------------------------------------------------

class PieceForm(forms.ModelForm):
    """What every piece has: name, text, price, whether it is used up, whether the players see it (game rule 28), and
    its picture."""

    class Meta:
        model = Item
        fields = ["name", "description", "price", "weight", "consumable", "hidden", "image"]
        labels = {"name": "Nombre", "description": "Descripción", "price": "Precio (po)", "weight": "Peso (kg)",
                  "consumable": "Se gasta al usarlo", "hidden": "Oculta a los jugadores", "image": "Imagen"}
        help_texts = {"weight": "Para las campañas que cuentan la carga. Vacío: sin pesar.",
                      "consumable": "Un consumible sale en «Objetos» › «Consumibles».",
                      "hidden": "Solo la ven los másteres hasta que la publiques."}
        widgets = {"description": forms.Textarea(attrs={"rows": 4}), "image": SelectorImagen(encuadre="objeto")}


class WeaponPieceForm(forms.Form):
    """A weapon's own numbers: its category, its to hit and what each damage upgrade adds (game rules 14 and 26)."""
    category = forms.ChoiceField(label="Categoría", choices=Weapon.Category.choices,
                                 help_text="Dónde sale en el catálogo: a distancia, o cuerpo a cuerpo por su peso.")
    to_hit = forms.CharField(label="Golpe", max_length=50, validators=[validate_to_hit],
                             help_text="Un entero opcional, «str» o «dex» y un multiplicador opcional: «dex», «2 + str», "
                                       "«-3 + dex x2».")
    damage_per_upgrade = forms.IntegerField(
        label="Daño por mejora (▲)", min_value=0, max_value=20,
        help_text="Lo que suma cada mejora de daño a todos sus ataques: 2 las ligeras, 3 las medias, 4 las pesadas, 5 la "
                  "más grande. 0: su daño no se mejora.")


class ArmorPieceForm(forms.Form):
    """An armor's type and the AP it gives in total (its own and its type's)."""
    armor_type = forms.ChoiceField(label="Tipo", choices=[])
    ap = forms.IntegerField(label="AP en total", min_value=0, max_value=200)
    magic_ap = forms.IntegerField(label="AP mágico en total", min_value=0, max_value=200)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["armor_type"].choices = [(name, name) for name in bespoke.armor_type_names()]


class AttackForm(forms.Form):
    """One attack of a weapon or a spell. `attack` is the row it changes (empty: a new attack)."""
    attack = forms.IntegerField(required=False, widget=forms.HiddenInput)
    name = forms.CharField(label="Ataque", max_length=100, required=False)
    dice = forms.CharField(label="Dados", max_length=60, required=False, help_text="«2d8» o «1d10 + 1d4»")
    scaling = forms.CharField(label="Dados por nivel extra", max_length=60, required=False,
                              help_text="Solo conjuros: los que suma cada nivel de espacio por encima del suyo")
    extra = forms.IntegerField(label="Daño fijo", required=False, min_value=-50, max_value=500, initial=0)
    stat_bonus = forms.ChoiceField(label="Suma al daño", required=False, choices=[("", "Nada"), *Stat.choices])
    range = forms.IntegerField(label="Alcance (m)", required=False, min_value=0, max_value=5000)
    area = forms.IntegerField(label="Área (m)", required=False, min_value=0, max_value=1000, initial=0)
    cooldown = forms.IntegerField(label="Enfriamiento (rondas)", required=False, min_value=0, max_value=99, initial=0)
    pierce = forms.IntegerField(label="Penetrante", required=False, min_value=0, max_value=50)
    shred = forms.IntegerField(label="Triturante", required=False, min_value=0, max_value=50)

    def _dice(self, field):
        text = self.cleaned_data.get(field, "")
        try:
            bespoke.parse_dice(text)
        except ValueError as error:
            raise forms.ValidationError(f"«{error}» no son dados: escribe por ejemplo 2d6 o 1d10 + 1d4.")
        return text

    def clean_dice(self):
        return self._dice("dice")

    def clean_scaling(self):
        return self._dice("scaling")

    def attack_data(self):
        """None for an empty row (or one marked to delete); else what bespoke.save_attack() needs."""
        data = self.cleaned_data
        name = (data.get("name") or "").strip()
        if not name or data.get("DELETE"):
            return None
        return {"pk": data.get("attack"), "name": name, "dice": bespoke.parse_dice(data.get("dice")),
                "scaling": bespoke.parse_dice(data.get("scaling")), "extra": data.get("extra") or 0,
                "stat_bonus": data.get("stat_bonus") or None, "range": data.get("range"), "area": data.get("area") or 0,
                "cooldown": data.get("cooldown") or 0, "pierce": data.get("pierce") or 0, "shred": data.get("shred") or 0}


AttackFormSet = forms.formset_factory(AttackForm, extra=1, can_delete=True)


class TraitForm(forms.Form):
    """A trait of a weapon or armor (SANGRADO 3, BARRIDO...): an Effect written in capitals, with its value."""
    effect = forms.ModelChoiceField(Effect.objects.none(), label="Rasgo", required=False, empty_label="—")
    value = forms.IntegerField(label="Valor", required=False, min_value=-99, max_value=999,
                               help_text="La X del rasgo (SANGRADO 3). Vacío si no tiene")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["effect"].queryset = Effect.objects.traits()


TraitFormSet = forms.formset_factory(TraitForm, extra=2, can_delete=True)


class SpellPieceForm(forms.ModelForm):
    """A spell: its numbers, its components and the classes that cast it."""
    classes = forms.ModelMultipleChoiceField(CharacterClass.objects.none(), required=False, label="Clases que lo lanzan",
                                             widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Spell
        fields = ["name", "level", "casting_time", "range", "duration", "description", "image", "components"]
        labels = {"name": "Nombre", "level": "Nivel", "casting_time": "Tiempo de lanzamiento", "range": "Alcance (m)",
                  "duration": "Duración", "description": "Descripción", "image": "Imagen", "components": "Componentes"}
        help_texts = {"range": "0: lanzador o toque. Vacío: Vista, Ilimitado o Especial."}
        widgets = {"description": forms.Textarea(attrs={"rows": 6}), "image": SelectorImagen(encuadre="objeto"),
                   "components": forms.CheckboxSelectMultiple}

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["level"] = forms.IntegerField(label="Nivel", min_value=0, max_value=9, help_text="0 es un truco.")
        classes = CharacterClass.objects.order_by("name")
        if campaign is not None and not campaign.is_aegis:
            classes = classes.filter(aegis_only=False)
        self.fields["classes"].queryset = classes
        if self.instance.pk:
            self.fields["classes"].initial = list(self.instance.characterclass_set.values_list("pk", flat=True))

