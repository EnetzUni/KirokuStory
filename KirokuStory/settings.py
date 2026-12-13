"""
Django settings for KirokuStory («Kiroku Story»).

Sensitive values come from environment variables. The defaults are only for
development: in production set DJANGO_SECRET_KEY, DJANGO_DEBUG=0 and
DJANGO_ALLOWED_HOSTS.
"""
import os
from pathlib import Path

from django.utils.translation import gettext_lazy as _

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default):
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Set DJANGO_SECRET_KEY when DJANGO_DEBUG is off.")
    SECRET_KEY = "django-insecure-dev-only-yb(5s#hbhk6rzqse1*96$qni_404-#nam06d"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]" if DEBUG else "")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "almacen",
    "CampaignManager",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # The user's own language (Configuración), over the browser's (CampaignManager/preferences.py).
    "CampaignManager.preferences.UserLanguageMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # A master looking at the table as a player (CampaignManager/player_view.py).
    "CampaignManager.player_view.PlayerViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "KirokuStory.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "CampaignManager.context_processors.campaign_nav",
            ],
        },
    },
]

WSGI_APPLICATION = "KirokuStory.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_USER_MODEL = "CampaignManager.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "start"
LOGOUT_REDIRECT_URL = "login"

# Spanish by default; English for the fixed texts (navigation, buttons, labels).
LANGUAGE_CODE = "es"
LANGUAGES = [("es", _("Español")), ("en", _("English"))]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Europe/Madrid"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Uploaded images no longer go to media/ but to the image store (app «almacen», below). MEDIA_ROOT is
# only read by `migrar_imagenes_al_almacen`, which moves the images of the old ImageFields there.
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Kiroku Almacén (app «almacen»): the original images, untouched, each with its own URL ---
ALMACEN_DATA_DIR = Path(os.environ.get("ALMACEN_DATA_DIR") or BASE_DIR / "datos_almacen")
ALMACEN_OBJETOS_DIR = ALMACEN_DATA_DIR / "objetos"
ALMACEN_TMP_DIR = ALMACEN_DATA_DIR / "tmp"  # on the same disk as objetos/, so moving a finished upload is atomic
# The address the users' BROWSERS reach this site with: it goes inside every image URL saved in the
# database. Never «localhost» in production (for another user that is their own computer).
ALMACEN_URL_PUBLICA = os.environ.get("ALMACEN_URL_PUBLICA", "http://127.0.0.1:8000" if DEBUG else "").rstrip("/")
ALMACEN_MAX_BYTES = int(os.environ.get("ALMACEN_MAX_BYTES", 100 * 1024 * 1024))  # 100 MB per image
ALMACEN_MAX_PIXELES = 400_000_000  # 400 MP: against «decompression bombs»
ALMACEN_MIN_ESPACIO_LIBRE = int(os.environ.get("ALMACEN_MIN_ESPACIO_LIBRE", 2 * 1024**3))  # 2 GB
# An image taken out of its field, or whose row is deleted, goes from the store at once when nothing else uses it
# (almacen/signals.py). One uploaded and never saved is deleted by `limpiar_almacen` after this long: a week,
# since the character creator keeps its draft in the session.
ALMACEN_TTL_SIN_USO_HORAS = int(os.environ.get("ALMACEN_TTL_SIN_USO_HORAS", 24 * 7))

# Production security (python manage.py check --deploy, with DJANGO_DEBUG=0).
if not DEBUG:
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", True)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"
