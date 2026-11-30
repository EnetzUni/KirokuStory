import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotModified, JsonResponse
from django.views.decorators.http import require_http_methods, require_POST

from .models import Objeto
from .servicios import EspacioInsuficiente, guardar_subida

log = logging.getLogger(__name__)

CABECERAS_SEGURIDAD = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "cross-origin",  # una imagen normal de la web: se puede enseñar desde cualquier página
}


def error(mensaje, status):
    return JsonResponse({"error": mensaje}, status=status)


@require_POST
def subir(request):
    """El navegador sube aquí un archivo (campo «archivo») con la sesión del usuario y su token CSRF.
    Se guarda tal cual y se devuelve su URL. Es el mismo origen que la web: no hace falta CORS."""
    if not request.user.is_authenticated:
        return error("Tu sesión ha caducado: vuelve a entrar para subir imágenes.", 401)
    if not settings.ALMACEN_URL_PUBLICA:
        return error("El almacén de imágenes no está configurado (falta ALMACEN_URL_PUBLICA).", 503)
    # Rechazo temprano por Content-Length, antes de que Django lea el cuerpo
    try:
        longitud = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        longitud = 0
    if longitud > settings.ALMACEN_MAX_BYTES + 1024 * 1024:
        return error(f"La imagen supera el máximo de {settings.ALMACEN_MAX_BYTES // (1024 * 1024)} MB.", 413)

    archivo = request.FILES.get("archivo")
    if archivo is None:
        return error("Falta el campo «archivo».", 400)
    try:
        obj = guardar_subida(archivo, subido_por=request.user)
    except EspacioInsuficiente as e:
        log.error("Subida rechazada por falta de espacio")
        return error(str(e), 507)
    except ValidationError as e:
        return error(" ".join(e.messages), 400)

    log.info("Objeto guardado %s (%s bytes, usuario=%s)", obj.id, obj.tamano, request.user.pk)
    return JsonResponse(obj.a_json(), status=201)


@require_http_methods(["GET", "HEAD"])
def servir(request, pk, ext):
    """URL pública del objeto, como un objeto público de S3. Sirve el ORIGINAL intacto.
    No lleva firma ni caduca: su id es un UUID4 aleatorio (122 bits), imposible de adivinar."""
    obj = Objeto.objects.filter(pk=pk, ext=ext.lower()).first()
    if obj is None:
        raise Http404
    ruta = obj.ruta_absoluta
    if not ruta.exists():
        log.error("Objeto %s en BD pero sin archivo en disco", obj.id)
        raise Http404

    etag = f'"{obj.sha256}"'
    cabeceras = {
        **CABECERAS_SEGURIDAD,
        "ETag": etag,
        "Cache-Control": "public, max-age=31536000, immutable",  # el contenido de un UUID nunca cambia
    }

    if etag in request.headers.get("If-None-Match", ""):
        respuesta = HttpResponseNotModified()
    elif request.method == "HEAD":
        respuesta = HttpResponse(content_type=obj.mime)
        respuesta["Content-Length"] = str(obj.tamano)
    else:
        # inline (se ve en el navegador) o, con ?descargar=1, como descarga; siempre con su nombre original.
        respuesta = FileResponse(
            open(ruta, "rb"),
            content_type=obj.mime,
            as_attachment=request.GET.get("descargar") == "1",
            filename=obj.nombre_original or obj.nombre_archivo,
        )
    for clave, valor in cabeceras.items():
        respuesta[clave] = valor
    return respuesta
