"""«Configuración»: what each user sets for themselves (User.language, text_size, motion, high_contrast, show_backdrop,
login_notice, sheet_view), kept on the user so it follows them to any device.

- The language: it is in the address (Spanish at the root, English under /en/); UserLanguageMiddleware sends a page
  asked for in another language to the same page in the user's. Empty (never chosen): the address decides.
- The rest is classes on <html> (base.html, mesa.css): the size of the text (a zoom of the page: its sizes are in
  pixels), high contrast, and the motion (reduced: no animations and the weather still).
"""
from django.conf import settings
from django.http import HttpResponseRedirect
from django.urls import translate_url
from django.utils import translation

# The size of the text: the zoom of the whole page (mesa.css: html.letra-*).
TEXT_SIZES = ["pequena", "normal", "grande", "enorme"]
TEXT_ZOOM = {"pequena": "0.9", "normal": "1", "grande": "1.125", "enorme": "1.25"}


def languages():
    return dict(settings.LANGUAGES)


def html_classes(user):
    """The classes on <html> for the user's settings ("" for an anonymous visitor)."""
    if user is None or not user.is_authenticated:
        return ""
    classes = []
    if user.text_size in TEXT_ZOOM and user.text_size != "normal":
        classes.append(f"letra-{user.text_size}")
    if user.high_contrast:
        classes.append("contraste-alto")
    # The weather in motion follows the system unless the user chose (mesa.js reads the same classes).
    if user.motion == "si":
        classes.append("clima-mov-si")
    elif user.motion == "no":
        classes += ["clima-mov-no", "menos-movimiento"]
    return " ".join(classes)


def text_size_step(current, step):
    """The size one step smaller (-1) or bigger (1) than `current`, within the list."""
    i = TEXT_SIZES.index(current) if current in TEXT_SIZES else 1
    return TEXT_SIZES[max(0, min(len(TEXT_SIZES) - 1, i + step))]


class UserLanguageMiddleware:
    """The user's own language (User.language). The language is in the address (KirokuStory/urls.py: Spanish at the
    root, English under /en/), so a page asked for in another one is sent to the same page in theirs: only a normal
    GET (never a form sent nor AJAX), and only a page that exists in both. After AuthenticationMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        wanted = user.language if user is not None and user.is_authenticated else ""
        if wanted in languages() and request.method == "GET" and request.headers.get("x-requested-with") != "XMLHttpRequest":
            here = translation.get_language_from_path(request.path_info) or settings.LANGUAGE_CODE
            if here != wanted:
                path = request.get_full_path()
                target = translate_url(path, wanted)
                if target != path:
                    return HttpResponseRedirect(target)
        return self.get_response(request)
