from django import forms
from django.conf import settings
from django.urls import reverse

from .validacion import TIPOS_ACEPTADOS


class SelectorImagen(forms.URLInput):
    """El campo de una imagen: elegir un archivo (o arrastrarlo, o pegarlo), que se sube TAL CUAL al almacén
    con una barra de progreso, o pegar el enlace de una imagen de internet. Lo que se envía con el
    formulario es solo la URL: el campo <input type="url"> con el nombre del campo. El archivo nunca
    viaja con el formulario (su <input type="file"> no tiene nombre).

    Sin JavaScript queda el campo de la URL, para pegar un enlace a mano.

    Opciones:
    - vista: enseña la imagen aquí mismo (False si la página ya la enseña en otro sitio: el mapa, la ficha).
    - enlace: deja pegar un enlace (si no, el campo de la URL solo se ve sin JavaScript).
    - quitar: botón «Quitar» para dejar el campo vacío.
    - autoenviar: envía el formulario en cuanto la imagen está subida.
    - etiqueta: el texto del botón (por defecto «Elegir imagen» o «Cambiar imagen»).
    - encuadre: "personaje", "objeto" o "perfil". Al poner una imagen se abre el encuadre (qué parte se ve y con qué
      zoom; almacen/encuadre.py), con la vista de cómo queda: en la carta de turnos, la tarjeta de
      «Personajes» y el avatar, o en la miniatura del objeto. «Encuadrar» lo vuelve a abrir.
    - nombre: el nombre que sale en la carta de la vista previa (si no, el del campo «name» del formulario).
    """

    template_name = "almacen/widgets/selector.html"

    class Media:
        css = {"all": ["almacen/imagenes.css"]}
        js = ["almacen/imagenes.js"]

    def __init__(self, attrs=None, *, vista=True, enlace=True, quitar=True, autoenviar=False, etiqueta="", encuadre="",
                 nombre=""):
        self.vista, self.enlace, self.quitar, self.autoenviar, self.etiqueta = vista, enlace, quitar, autoenviar, etiqueta
        self.encuadre, self.nombre = encuadre, nombre
        super().__init__({"maxlength": 1000, "autocomplete": "off", **(attrs or {})})

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        w = context["widget"]
        w["attrs"]["class"] = " ".join(filter(None, [w["attrs"].get("class"), "entrada selector-imagen-url"]))
        w["attrs"]["data-selector-url"] = ""
        if self.enlace:
            w["attrs"].setdefault("placeholder", "o pega el enlace de una imagen (https://…)")
        w.update({
            "vista": self.vista, "enlace": self.enlace, "quitar": self.quitar and not self.is_required,
            "autoenviar": self.autoenviar, "etiqueta": self.etiqueta, "encuadre": self.encuadre, "nombre": self.nombre,
            "subir": reverse("almacen:subir"), "max_bytes": settings.ALMACEN_MAX_BYTES,
            "accept": ",".join(TIPOS_ACEPTADOS),
        })
        return context
