from django.urls import path

from . import views

app_name = "almacen"

urlpatterns = [
    path("subir/", views.subir, name="subir"),
    path("o/<uuid:pk>.<str:ext>", views.servir, name="servir"),
]
