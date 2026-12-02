"""Una imagen del almacén que deja de usarse en toda la web se borra en el momento, sin esperar a
`limpiar_almacen`: al cambiar o quitar la imagen de un campo (ImagenURLField) y al borrar lo que la
tenía (una ficha, un mapa, una campaña entera...). Antes de borrarla se mira que ningún otro campo
la use: la copia de un PNJ comparte el retrato de su plantilla, por ejemplo.

Se comprueba al confirmar la transacción (on_commit): si el cambio se deshace, la imagen sigue.
Los QuerySet.update() no avisan; lo que se escape así lo recoge `limpiar_almacen`.
"""
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save

from .servicios import campos_de_imagen, id_de_url, liberar

CAMPOS = {}  # modelo → nombres de sus ImagenURLField; se llena al arrancar (apps.ready)


def conectar():
    CAMPOS.clear()
    for modelo, campo in campos_de_imagen():
        CAMPOS.setdefault(modelo, []).append(campo)
    pre_save.connect(antes_de_guardar, dispatch_uid="almacen-antes-de-guardar")
    post_save.connect(despues_de_guardar, dispatch_uid="almacen-despues-de-guardar")
    post_delete.connect(despues_de_borrar, dispatch_uid="almacen-despues-de-borrar")


def _ids(valores):
    return {i for i in map(id_de_url, valores) if i}


def _liberar_al_confirmar(ids):
    if ids:
        transaction.on_commit(lambda: liberar(ids))


def antes_de_guardar(sender, instance, raw=False, update_fields=None, **kwargs):
    """Apunta las imágenes que este guardado quita de sus campos."""
    campos = CAMPOS.get(sender)
    if not campos or raw or instance.pk is None or instance._state.adding:
        return
    if update_fields is not None:
        campos = [c for c in campos if c in update_fields]
        if not campos:
            return
    antes = sender._default_manager.filter(pk=instance.pk).values(*campos).first()
    if antes:
        ahora = [getattr(instance, c) for c in CAMPOS[sender]]
        instance._almacen_quitadas = _ids(antes.values()) - _ids(ahora)


def despues_de_guardar(sender, instance, **kwargs):
    _liberar_al_confirmar(instance.__dict__.pop("_almacen_quitadas", None))


def despues_de_borrar(sender, instance, **kwargs):
    campos = CAMPOS.get(sender)
    if campos:
        _liberar_al_confirmar(_ids(getattr(instance, c) for c in campos))
