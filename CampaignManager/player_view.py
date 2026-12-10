"""«Vista de jugador»: a master looks at their table as the players see it.

A switch in the header, for the masters of the campaign being read (views_home.player_view_toggle). While it is on,
that master is one more player of that campaign in everything: `Campaign.is_master()` says no, so every page, every
refresh and every JSON hides what a player does not see (the enemies' hit points, hidden characters, hidden lore,
secrets, unrevealed notes) and the master's tools are not there. The pages only the master opens answer as they
would to a player, with a note that says so and a button to look as the master again (`PlayerViewMiddleware`).

It is kept in the session, campaign by campaign: it lasts until the master turns it off or logs out, and the master's
other campaigns are not touched. It never gives anyone more than they have: it only turns a master into a player.
"""
from contextvars import ContextVar

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render

SESSION_KEY = "vista_de_jugador"

# The request being answered, set by the middleware. Its session is read only when a master's role is asked: an image
# or a file served by the app never touches it.
_request = ContextVar("vista_de_jugador", default=None)


def campaigns_in(session):
    """The campaigns (their pks) where this session looks as a player."""
    try:
        return {int(pk) for pk in session.get(SESSION_KEY, [])}
    except (TypeError, ValueError):
        return set()


def switch(session, campaign_pk, on):
    chosen = campaigns_in(session)
    (chosen.add if on else chosen.discard)(campaign_pk)
    session[SESSION_KEY] = sorted(chosen)


def is_on(user, campaign_pk):
    """Whether `user` looks at this campaign as a player in the request being answered (only its own user does)."""
    request = _request.get()
    if request is None or not hasattr(request, "session"):
        return False
    if getattr(getattr(request, "user", None), "pk", None) != getattr(user, "pk", None):
        return False
    if not hasattr(request, "_vista_de_jugador"):
        request._vista_de_jugador = campaigns_in(request.session)
    return campaign_pk in request._vista_de_jugador


class PlayerViewMiddleware:
    """Keeps the request at hand for `is_on()`, and answers a page the players cannot open with what it is: «solo es
    del máster» or «está oculto», and the way back to the master's view."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request.set(request)
        try:
            return self.get_response(request)
        finally:
            _request.reset(token)

    def process_exception(self, request, exception):
        from .ajax import is_ajax  # here: ajax.py loads the template machinery
        if not isinstance(exception, (PermissionDenied, Http404)) or request.method != "GET" or is_ajax(request):
            return None
        match = getattr(request, "resolver_match", None)
        campaign_pk = match.kwargs.get("campaign_id") if match else None
        if campaign_pk is None or not is_on(request.user, campaign_pk):
            return None
        master_only = isinstance(exception, PermissionDenied)
        return render(request, "player_view_blocked.html", {"master_only": master_only}, status=403 if master_only else 404)
