from django import template

from .. import encuadre as _encuadre
from ..widgets import SelectorImagen

register = template.Library()


@register.simple_tag
def selector_imagen(campo, valor="", id="", **opciones):
    """El selector de imágenes en un formulario escrito a mano, por ejemplo:
    {% selector_imagen "retrato" character.portrait id="retrato" encuadre="personaje" nombre=character.name %}"""
    return SelectorImagen(**opciones).render(campo, valor or "", attrs={"id": id or f"id_{campo}"})


@register.filter
def encuadre(url):
    """El estilo de una imagen encuadrada (almacen/encuadre.py): <img src="{{ x }}" style="{{ x|encuadre }}">.
    Su caja tiene que recortarla: overflow hidden y la imagen con object-fit: cover."""
    return _encuadre.estilo(url)
