"""URLs of «Kiroku Story». Spanish at the root, English under /en/."""
from django.conf.urls.i18n import i18n_patterns
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("i18n/", include("django.conf.urls.i18n")),  # set_language, for the footer selector
    # The image store: outside i18n_patterns, so an image has the same URL in every language.
    path("almacen/", include("almacen.urls")),
]
urlpatterns += i18n_patterns(
    path("admin/", admin.site.urls),
    path("", include("CampaignManager.urls")),
    prefix_default_language=False,
)
