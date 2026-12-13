"""ImagenURLField: la imagen de un modelo de Kiroku. Es un URLField: en la base de datos solo
hay la URL de la imagen, sea del almacén (/almacen/o/<uuid>.<ext>) o de otra web.
Nunca una ruta local (C:\\…, /home/…, blob:…, file://…): solo se aceptan http y https."""
import re
from urllib.parse import urlsplit

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models

from .widgets import SelectorImagen

ESQUEMAS = ["http", "https"]
MENSAJE = "Pon el enlace completo de una imagen (https://…)."
_url_completa = URLValidator(schemes=ESQUEMAS)
_nombre_de_maquina = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)


def validar_url_imagen(valor):
    """Una URL http(s) completa, como pide URLValidator, que además acepta un nombre de máquina sin
    dominio: «http://kiroku-server:8000/almacen/o/…» (el portátil servidor en Tailscale) o «localhost»."""
    try:
        _url_completa(valor)
        return
    except ValidationError:
        pass
    partes = urlsplit(valor)
    try:
        partes.port  # un puerto que no es un número
    except ValueError:
        raise ValidationError(MENSAJE, code="invalid")
    if (partes.scheme.lower() not in ESQUEMAS or not partes.hostname or not _nombre_de_maquina.match(partes.hostname)
            or re.search(r"\s", valor)):
        raise ValidationError(MENSAJE, code="invalid")


class ImagenURLFormField(forms.URLField):
    default_validators = [validar_url_imagen]
    widget = SelectorImagen
    default_error_messages = {"invalid": MENSAJE}

    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 1000)
        kwargs.setdefault("assume_scheme", "https")
        super().__init__(**kwargs)


class ImagenURLField(models.URLField):
    """La URL de una imagen. Los campos de este tipo son los que el almacén mira para saber
    qué imágenes se usan (servicios.ids_en_uso) y para borrar las que dejan de usarse (signals.py).

    encuadre: "personaje", "objeto" o "perfil" (la foto de un usuario) para que, al poner la imagen, se elija qué parte se ve y con qué
    zoom. El encuadre va en la propia URL («…/uuid.jpg#encuadre=50,30,1.4», ver encuadre.py) y lo aplica
    el CSS al enseñarla: el archivo original no se recorta nunca."""

    default_validators = [validar_url_imagen]
    description = "URL de una imagen"

    def __init__(self, *args, encuadre="", **kwargs):
        self.encuadre = encuadre
        kwargs.setdefault("max_length", 1000)
        kwargs.setdefault("blank", True)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.encuadre:
            kwargs["encuadre"] = self.encuadre
        return name, path, args, kwargs

    def formfield(self, **kwargs):
        return super().formfield(**{"form_class": ImagenURLFormField,
                                    "widget": SelectorImagen(encuadre=self.encuadre), **kwargs})
