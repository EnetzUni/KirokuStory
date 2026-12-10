"""Inicio: the campaign's front page."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Case, IntegerField, When
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from . import player_view
from .mapping import map_data, party_location
from .ajax import respond
from .models import Campaign, Character, Post, Quest, Session, TimelineEvent
from .permissions import CampaignMemberMixin, campaign_member, master_only, user_campaigns
from .services import active_encounter, current_combatant, scenes_awaiting
from .views_diary import post_card
from .wiki import WikiResolver


@login_required
def start(request):
    """Open the user's first campaign (active ones first)."""
    campaigns = user_campaigns(request.user).annotate(
        rank=Case(When(status="activa", then=0), When(status="pausada", then=1), default=2, output_field=IntegerField())
    ).order_by("rank", "name")
    first = campaigns.first()
    if first is None:
        return render(request, "no_campaigns.html")
    return redirect("home", campaign_id=first.pk)


class HomeView(CampaignMemberMixin, TemplateView):
    template_name = "home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        campaign, user, is_master = self.campaign, self.request.user, self.is_master
        last = Session.objects.visible_for(user, campaign).filter(published=True).order_by("-number").first()
        encounter = active_encounter(campaign)
        actor = current_combatant(encounter)
        quests = []
        visible = list(Quest.objects.visible_for(user, campaign).select_related("parent").prefetch_related("objectives"))
        with_missions = {q.parent_id for q in visible if q.parent_id}
        # What the party is doing now: the missions in progress, and adventures without missions.
        for quest in [q for q in visible if q.status == Quest.Status.ACTIVA and q.pk not in with_missions]:
            # Only the objectives this reader can see count.
            objectives = [o for o in quest.objectives.all() if is_master or not o.hidden]
            done = sum(1 for o in objectives if o.done)
            quests.append({"quest": quest, "done": done, "total": len(objectives)})
        # Those of the same adventure together (the page names it once, over them), in the order they came.
        first_of = {}
        for i, q in enumerate(quests):
            first_of.setdefault(q["quest"].parent_id or -q["quest"].pk, i)
        quests.sort(key=lambda q: first_of[q["quest"].parent_id or -q["quest"].pk])
        # The last message of the scenes the reader can see (whispers to others never): who wrote it, with their picture.
        last_post = (Post.objects.visible_for(user, campaign).select_related("author", "as_character", "whisper_to", "scene")
                     .prefetch_related("images").order_by("-created_at", "-id").first())
        masters = set(campaign.masters.values_list("pk", flat=True))
        awaiting = scenes_awaiting(user, campaign, is_master)
        first_map = next((m for m in campaign.maps.all() if m.moves.exists()), campaign.maps.first())
        context.update(
            wiki=WikiResolver(campaign, user, is_master),
            last_session=last,
            last_post=post_card(last_post, masters) if last_post else None,
            # The scenes where the reader is to answer, the one of the last message apart (it has its own button).
            awaiting=[scene for scene, _ in awaiting if not last_post or scene.pk != last_post.scene_id],
            my_turn=bool(last_post) and any(scene.pk == last_post.scene_id for scene, _ in awaiting),
            events=list(TimelineEvent.objects.of(campaign).filter(hidden=False)
                        .select_related("session").order_by("-session__number", "-id")[:4]),
            encounter=encounter,
            actor=actor,
            party=campaign.party_for(user).select_related("race", "char_class"),
            quests=quests,
            where=party_location(campaign),
            md=map_data(first_map, is_master) if first_map else None,
        )
        return context


@require_POST
@campaign_member
def campaign_ruleset(request, campaign):
    """The master chooses the campaign's rules: Aegis (ours) or the standard SRD 5.2.1.
    It applies from the next level up, character or unique skill on."""
    master_only(request)
    ruleset = request.POST.get("reglamento")
    back = reverse("home", args=[campaign.pk])
    if ruleset not in Campaign.Ruleset.values:
        return respond(request, redirect_to=back, error=True, msg="Elige Aegis o SRD 5.2.1.")
    campaign.ruleset = ruleset
    campaign.save(update_fields=["ruleset"])
    return respond(request, redirect_to=back, msg=f"{campaign.name} juega ahora con {campaign.get_ruleset_display()}.")


@require_POST
@campaign_member
def player_view_toggle(request, campaign):
    """The master's switch «Vista de jugador» (player_view.py): on, the table as its players see it; off, as its master.
    It says which (`ver`), so a second tab never undoes the first one. Back to the page it was pressed on."""
    if not campaign.directs(request.user):
        raise PermissionDenied("Solo el máster puede mirar la mesa como un jugador.")
    player_view.switch(request.session, campaign.pk, request.POST.get("ver") == "jugador")
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = reverse("home", args=[campaign.pk])
    return redirect(back)

