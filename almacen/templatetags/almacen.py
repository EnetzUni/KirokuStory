from django import template

from ..widgets import SelectorImagen

register = template.Library()


@register.simple_tag
def selector_imagen(nombre, valor="", id="", **opciones):
    """El selector de imágenes en un formulario escrito a mano, por ejemplo:
    {% selector_imagen "retrato" character.portrait id="retrato" vista=False autoenviar=True %}"""
    return SelectorImagen(**opciones).render(nombre, valor or "", attrs={"id": id or f"id_{nombre}"})
