"""Guardar imágenes en el almacén y saber cuáles se usan."""
import hashlib
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File

from .models import Objeto
from .validacion import identificar

TAM_BLOQUE = 1024 * 1024

# El id de un objeto del almacén dentro de una URL guardada: …/almacen/o/<uuid>.<ext>
# Se busca solo el id, así que sigue valiendo aunque cambie ALMACEN_URL_PUBLICA.
PATRON_URL = re.compile(r"/almacen/o/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.[A-Za-z0-9]+")


class EspacioInsuficiente(Exception):
    pass


def comprobar_espacio(bytes_necesarios: int):
    libre = shutil.disk_usage(settings.ALMACEN_DATA_DIR).free
    if libre - bytes_necesarios < settings.ALMACEN_MIN_ESPACIO_LIBRE:
        raise EspacioInsuficiente("El servidor no tiene espacio suficiente para guardar la imagen.")


def guardar_subida(archivo, *, subido_por=None, max_bytes: int | None = None) -> Objeto:
    """Copia el archivo subido BYTE A BYTE (sin modificar), calcula SHA-256, valida el formato
    y lo mueve de forma atómica a su ubicación definitiva."""
    max_bytes = min(max_bytes or settings.ALMACEN_MAX_BYTES, settings.ALMACEN_MAX_BYTES)
    if archivo.size is not None and archivo.size > max_bytes:
        raise ValidationError(f"La imagen supera el máximo de {max_bytes // (1024 * 1024)} MB.")
    comprobar_espacio(archivo.size or 0)

    fd, tmp = tempfile.mkstemp(dir=settings.ALMACEN_TMP_DIR, suffix=".part")
    tmp = Path(tmp)
    try:
        h = hashlib.sha256()
        total = 0
        with os.fdopen(fd, "wb") as salida:
            for bloque in archivo.chunks(TAM_BLOQUE):
                total += len(bloque)
                if total > max_bytes:
                    raise ValidationError(f"La imagen supera el máximo de {max_bytes // (1024 * 1024)} MB.")
                h.update(bloque)
                salida.write(bloque)
            salida.flush()
            os.fsync(salida.fileno())

        if total == 0:
            raise ValidationError("El archivo está vacío.")
        mime, ext, ancho, alto = identificar(tmp)

        obj = Objeto(
            id=uuid.uuid4(),
            ext=ext,
            mime=mime,
            tamano=total,
            sha256=h.hexdigest(),
            ancho=ancho,
            alto=alto,
            nombre_original=os.path.basename(archivo.name or "")[:255],
            subido_por=subido_por,
        )
        destino = obj.ruta_absoluta
        destino.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, destino)  # atómico (tmp/ y objetos/ están en el mismo disco): nunca queda un archivo a medias
        try:
            obj.save(force_insert=True)
        except Exception:
            destino.unlink(missing_ok=True)
            raise
        return obj
    finally:
        tmp.unlink(missing_ok=True)


def guardar_archivo(ruta, *, subido_por=None) -> Objeto:
    """Guarda un archivo del propio servidor (cargar la demo, migrar media/...). Si ya hay un objeto
    con los mismos bytes, devuelve ese: así se puede volver a ejecutar sin duplicar imágenes."""
    ruta = Path(ruta)
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(TAM_BLOQUE), b""):
            h.update(bloque)
    tamano = ruta.stat().st_size
    for existente in Objeto.objects.filter(sha256=h.hexdigest(), tamano=tamano):
        if existente.ruta_absoluta.exists():
            return existente
    with open(ruta, "rb") as f:
        return guardar_subida(File(f, name=ruta.name), subido_por=subido_por)


# ---- Qué imágenes se usan ----

def id_de_url(url):
    """El id del objeto del almacén al que apunta una URL, o None si es de otra web."""
    m = PATRON_URL.search(url or "")
    return uuid.UUID(m.group(1)) if m else None


def campos_de_imagen():
    """Cada (modelo, nombre del campo) declarado con ImagenURLField en cualquier app."""
    from .fields import ImagenURLField

    for modelo in apps.get_models():
        for campo in modelo._meta.get_fields():
            if isinstance(campo, ImagenURLField):
                yield modelo, campo.name


def subir_rutas(carpeta, *, simular=False):
    """Cada ImagenURLField cuyo valor es la ruta de un archivo («retratos/aria.png», de cuando eran
    ImageField, o de una fixture) en vez de una URL: sube ese archivo de `carpeta` al almacén, tal cual,
    y guarda su URL. Devuelve (hechas, fallidas): listas de (modelo, campo, pk, valor, url o motivo)."""
    carpeta = Path(carpeta).resolve()
    hechas, fallidas = [], []
    for modelo, campo in campos_de_imagen():
        filas = (modelo._default_manager.exclude(**{campo: ""})
                 .exclude(**{f"{campo}__istartswith": "http://"}).exclude(**{f"{campo}__istartswith": "https://"}))
        for pk, valor in filas.values_list("pk", campo):
            ruta = (carpeta / valor).resolve()
            if not ruta.is_relative_to(carpeta) or not ruta.is_file():
                fallidas.append((modelo, campo, pk, valor, f"no existe {ruta}"))
                continue
            if simular:
                hechas.append((modelo, campo, pk, valor, ""))
                continue
            try:
                obj = guardar_archivo(ruta)
            except ValidationError as e:
                fallidas.append((modelo, campo, pk, valor, " ".join(e.messages)))
                continue
            modelo._default_manager.filter(pk=pk).update(**{campo: obj.url})
            hechas.append((modelo, campo, pk, valor, obj.url))
    return hechas, fallidas


def en_uso(objeto_id) -> bool:
    """¿Alguna URL guardada apunta a este objeto? (en cualquier ImagenURLField, con o sin encuadre)."""
    texto = str(objeto_id)
    return any(modelo._default_manager.filter(**{f"{campo}__contains": texto}).exists()
               for modelo, campo in campos_de_imagen())


def liberar(ids):
    """Borra del almacén (archivo y fila) los objetos de `ids` que ya no usa nada de la web."""
    borrados = 0
    for obj in Objeto.objects.filter(pk__in=list(ids)):
        if not en_uso(obj.id):
            obj.borrar()
            borrados += 1
    return borrados


def ids_en_uso() -> set:
    """Los ids de los objetos a los que apunta alguna URL guardada en la base de datos."""
    usados = set()
    for modelo, nombre in campos_de_imagen():
        for url in modelo._default_manager.exclude(**{nombre: ""}).values_list(nombre, flat=True).iterator():
            objeto_id = id_de_url(url)
            if objeto_id:
                usados.add(objeto_id)
    return usados
