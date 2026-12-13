"""Notices («avisos») between a campaign's players and masters, in the bell of the header.

A master learns that a player proposed something to review: a unique skill, or a race, lineage, class or subclass
written by hand («Otra…»), in the creator, on levelling up or on correcting a sheet. The player plays with it in the
meantime; the master accepts it (the sheet is final) or rejects it, and the player learns which, and that they must
update the sheet.
"""
from django.contrib import messages
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import ngettext

from .models import Character, Notification

# What a sheet can have written by hand: the Character field and how it is called.
ANSWER_PARTS = [("race", "raza"), ("subrace", "linaje"), ("char_class", "clase"), ("subclass", "subclase")]


def notify(campaign, users, text, url=""):
    """One notice for each of `users` (each once; None is no one)."""
    rows, seen = [], set()
    for user in users:
        if user is None or user.pk in seen:
            continue
        seen.add(user.pk)
        rows.append(Notification(campaign=campaign, recipient=user, text=text[:400], url=url[:300]))
    Notification.objects.bulk_create(rows)


def notify_masters(campaign, text, url="", but=None):
    """A notice for the campaign's masters (not `but`, who did it)."""
    notify(campaign, [m for m in campaign.masters.all() if but is None or m.pk != but.pk], text, url)


def notify_player(campaign, character, text, url=""):
    """A notice for the character's player, if it has one."""
    if character.player_id:
        notify(campaign, [character.player], text, url)


def sheet_url(campaign, character, anchor=""):
    return reverse("sheet", args=[campaign.pk, character.pk]) + (f"#{anchor}" if anchor else "")


def own_answers(character):
    """What the character has written by hand (the bespoke race, lineage, class or subclass): [(«raza», «Por
    concretar»), …], in that order."""
    answers = []
    for field, label in ANSWER_PARTS:
        part = getattr(character, field)
        if part is not None and part.bespoke:
            answers.append((label, part.name))
    return answers


def answers_text(answers):
    """[("raza", "Hijo del cielo"), ("subclase", "Velo")] -> 'raza «Hijo del cielo» y subclase «Velo»'."""
    parts = [f"{label} «{name}»" for label, name in answers]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " y " + parts[-1]


def ask_review_of_answers(campaign, character, by, what):
    """A player wrote some of the character's race, lineage, class or subclass by hand (`what`: where, «al crearlo»…):
    it is provisional until a master reviews it, and the masters are told."""
    answers = own_answers(character)
    if not answers:
        return
    character.answers_review, character.answers_note = Character.AnswersReview.PENDIENTE, ""
    character.save(update_fields=["answers_review", "answers_note"])
    who = by.get_short_name() or by.username
    notify_masters(campaign, f"{who} ha escrito a mano {answers_text(answers)} para {character.name} {what}. "
                             "Acéptalo o recházalo en su ficha.", sheet_url(campaign, character, "respuestas-propias"), but=by)


def unread_count(user):
    return Notification.objects.filter(recipient=user, read=False).count()


def latest(user, n=12):
    return list(Notification.objects.filter(recipient=user).select_related("campaign")[:n])


@receiver(user_logged_in, dispatch_uid="notices_on_login")
def tell_unread_on_login(sender, request, user, **kwargs):
    """What happened while one was away (a player upgraded a weapon, proposed a skill…): said on coming in, besides
    the bell's count."""
    if request is None or not user.login_notice:
        return
    count = unread_count(user)
    if count:
        text = ngettext("Tienes %(n)s aviso sin leer: míralo en la campana.",
                        "Tienes %(n)s avisos sin leer: míralos en la campana.", count) % {"n": count}
        messages.info(request, text, fail_silently=True)
