import hashlib
import io
import os
import tempfile
import time
from collections import namedtuple
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from CampaignManager.models import Campaign, Item

from .fields import ImagenURLFormField
from .models import Objeto
from .servicios import guardar_archivo, id_de_url, ids_en_uso
from .widgets import SelectorImagen

SUBIR = "/almacen/subir/"


def almacen_temporal(**extra):
    """override_settings con un almacén vacío en una carpeta temporal (para los tests)."""
    base = Path(tempfile.mkdtemp(prefix="kiroku-test-almacen-"))
    (base / "objetos").mkdir()
    (base / "tmp").mkdir()
    return override_settings(ALMACEN_DATA_DIR=base, ALMACEN_OBJETOS_DIR=base / "objetos", ALMACEN_TMP_DIR=base / "tmp",
                             ALMACEN_MIN_ESPACIO_LIBRE=0, ALMACEN_URL_PUBLICA="http://testserver", **extra)


def png_bytes(size=(40, 30), color="#884422"):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def jpeg_bytes(size=(60, 20), orientation=None):
    """Un JPEG real; con `orientation`, con EXIF (orientación, cámara y una posición GPS)."""
    buffer = io.BytesIO()
    img = Image.new("RGB", size, "#336699")
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation
        exif[0x010F] = "Kiroku Cam"
        exif[0x8825] = {1: "N", 2: (43.0, 15.0, 30.0), 3: "W", 4: (2.0, 56.0, 10.0)}  # GPS
        img.save(buffer, "JPEG", quality=91, exif=exif.tobytes())
    else:
        img.save(buffer, "JPEG", quality=91)
    return buffer.getvalue()


class AlmacenTestCase(TestCase):
    def setUp(self):
        ajustes = almacen_temporal()
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        from django.conf import settings
        self.objetos_dir = settings.ALMACEN_OBJETOS_DIR
        self.tmp_dir = settings.ALMACEN_TMP_DIR
        self.usuario = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(self.usuario)

    def subir(self, datos, nombre="foto.png", tipo="image/png", **kwargs):
        return self.client.post(SUBIR, {"archivo": SimpleUploadedFile(nombre, datos, content_type=tipo)}, **kwargs)

    def subido(self, datos=None, nombre="foto.png"):
        respuesta = self.subir(datos or png_bytes(), nombre)
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        return Objeto.objects.get(pk=respuesta.json()["id"])


class SubidaTests(AlmacenTestCase):
    def test_guarda_los_bytes_originales_intactos(self):
        datos = jpeg_bytes((300, 200))
        respuesta = self.subir(datos, "Mi Foto.JPG", "image/jpeg")
        self.assertEqual(respuesta.status_code, 201)
        json = respuesta.json()
        obj = Objeto.objects.get(pk=json["id"])
        self.assertEqual(obj.ruta_absoluta.read_bytes(), datos)  # idéntico bit a bit
        self.assertEqual(json["sha256"], hashlib.sha256(datos).hexdigest())
        self.assertEqual((obj.mime, obj.ext, obj.ancho, obj.alto, obj.tamano), ("image/jpeg", "jpg", 300, 200, len(datos)))
        self.assertEqual((obj.nombre_original, obj.subido_por), ("Mi Foto.JPG", self.usuario))
        self.assertEqual(json["url"], f"http://testserver/almacen/o/{obj.id}.jpg")
        self.assertTrue(obj.ruta_absoluta.is_relative_to(self.objetos_dir))
        self.assertEqual(list(self.tmp_dir.iterdir()), [])  # no deja temporales

    def test_conserva_el_exif_y_gira_las_dimensiones(self):
        datos = jpeg_bytes((60, 20), orientation=6)
        obj = self.subido(datos, "movil.jpg")
        self.assertEqual(obj.ruta_absoluta.read_bytes(), datos)
        with Image.open(obj.ruta_absoluta) as img:
            exif = img.getexif()
            self.assertEqual((exif[0x0112], exif[0x010F]), (6, "Kiroku Cam"))
            self.assertIn(0x8825, exif)  # la ubicación GPS sigue ahí
        self.assertEqual((obj.ancho, obj.alto), (20, 60))  # rotada 90º: así la enseña el navegador

    def test_el_formato_sale_del_contenido(self):
        obj = self.subido(png_bytes(), "foto.jpg")  # un PNG con nombre de JPEG
        self.assertEqual((obj.ext, obj.mime), ("png", "image/png"))

    def test_otros_formatos_que_ven_los_navegadores(self):
        for formato, ext in [("WEBP", "webp"), ("GIF", "gif")]:
            buffer = io.BytesIO()
            Image.new("RGB", (10, 10), "red").save(buffer, formato)
            self.assertEqual(self.subido(buffer.getvalue(), f"x.{ext}").ext, ext)

    def test_rechaza_lo_que_no_es_una_imagen_valida(self):
        jpeg, png = jpeg_bytes((400, 300)), png_bytes((200, 200))
        casos = {
            "texto.jpg": b"esto no es una imagen",
            "dibujo.svg": b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "vacia.png": b"",
            "cortada.jpg": jpeg[: len(jpeg) // 2],
            "cortada.png": png[: len(png) - 30],
        }
        buffer = io.BytesIO()
        Image.new("RGB", (10, 10)).save(buffer, "BMP")
        casos["mapa.bmp"] = buffer.getvalue()
        for nombre, datos in casos.items():
            with self.subTest(nombre):
                respuesta = self.subir(datos, nombre)
                self.assertEqual(respuesta.status_code, 400)
                self.assertTrue(respuesta.json()["error"])
        self.assertFalse(Objeto.objects.exists())
        self.assertEqual(list(self.objetos_dir.rglob("*.*")), [])
        self.assertEqual(list(self.tmp_dir.iterdir()), [])

    def test_hace_falta_haber_entrado(self):
        self.client.logout()
        respuesta = self.subir(png_bytes())
        self.assertEqual(respuesta.status_code, 401)
        self.assertFalse(Objeto.objects.exists())

    def test_hace_falta_el_token_csrf(self):
        from django.test import Client
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.usuario)
        respuesta = cliente.post(SUBIR, {"archivo": SimpleUploadedFile("a.png", png_bytes())})
        self.assertEqual(respuesta.status_code, 403)

    def test_falta_el_archivo(self):
        self.assertEqual(self.client.post(SUBIR, {}).status_code, 400)

    def test_tamano_maximo(self):
        with override_settings(ALMACEN_MAX_BYTES=100):
            # Más que el máximo, pero dentro del margen del Content-Length: se corta al copiarlo.
            respuesta = self.subir(png_bytes((300, 300), "#123456") + b"\0" * 200)
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn("máximo", respuesta.json()["error"])
            # Muy por encima: rechazado por el Content-Length, sin leer el cuerpo.
            respuesta = self.subir(b"\0" * (1024 * 1024 + 2048))
            self.assertEqual(respuesta.status_code, 413)
        self.assertFalse(Objeto.objects.exists())

    def test_sin_espacio_en_el_disco(self):
        Uso = namedtuple("Uso", "total used free")
        with override_settings(ALMACEN_MIN_ESPACIO_LIBRE=2 * 1024**3), \
                mock.patch("almacen.servicios.shutil.disk_usage", return_value=Uso(10**12, 10**12, 1024**3)):
            respuesta = self.subir(png_bytes())
        self.assertEqual(respuesta.status_code, 507)
        self.assertFalse(Objeto.objects.exists())

    def test_sin_url_publica_no_se_sube(self):
        with override_settings(ALMACEN_URL_PUBLICA=""):
            self.assertEqual(self.subir(png_bytes()).status_code, 503)

    def test_guardar_archivo_del_servidor_no_duplica(self):
        ruta = self.tmp_dir.parent / "retrato.png"
        ruta.write_bytes(png_bytes())
        primero, segundo = guardar_archivo(ruta), guardar_archivo(ruta)
        self.assertEqual(primero.pk, segundo.pk)
        self.assertEqual(Objeto.objects.count(), 1)


class ServirTests(AlmacenTestCase):
    def test_sirve_el_original_con_su_cache(self):
        datos = png_bytes()
        obj = self.subido(datos)
        self.client.logout()  # una URL pública: basta con tenerla
        respuesta = self.client.get(obj.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(b"".join(respuesta.streaming_content), datos)
        self.assertEqual(respuesta["Content-Type"], "image/png")
        self.assertEqual(respuesta["ETag"], f'"{obj.sha256}"')
        self.assertEqual(respuesta["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", respuesta["Content-Security-Policy"])
        self.assertEqual(respuesta["Content-Disposition"], 'inline; filename="foto.png"')  # se ve, no se descarga

    def test_304_y_head(self):
        obj = self.subido()
        self.assertEqual(self.client.get(obj.url, headers={"If-None-Match": f'"{obj.sha256}"'}).status_code, 304)
        respuesta = self.client.head(obj.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Length"], str(obj.tamano))
        self.assertEqual(respuesta.content, b"")

    def test_descargar_con_su_nombre(self):
        obj = self.subido(nombre="Mapa de Alforge.png")
        respuesta = self.client.get(obj.url + "?descargar=1")
        self.assertTrue(respuesta["Content-Disposition"].startswith("attachment"))
        self.assertIn("Mapa de Alforge.png", respuesta["Content-Disposition"])

    def test_otra_extension_o_id_no_existen(self):
        obj = self.subido()
        self.assertEqual(self.client.get(f"/almacen/o/{obj.id}.jpg").status_code, 404)
        self.assertEqual(self.client.get("/almacen/o/3f2a0000-0000-4000-8000-000000000000.png").status_code, 404)
        obj.ruta_absoluta.unlink()
        self.assertEqual(self.client.get(obj.url).status_code, 404)

    def test_borrar_quita_el_archivo(self):
        obj = self.subido()
        ruta = obj.ruta_absoluta
        obj.borrar()
        self.assertFalse(ruta.exists())
        self.assertFalse(ruta.parent.exists())  # y sus carpetas vacías
        self.assertFalse(Objeto.objects.exists())


class CampoImagenTests(AlmacenTestCase):
    def test_solo_urls_http(self):
        campo = ImagenURLFormField(required=False)
        for bueno in ["https://ejemplo.org/mapa.png", "http://127.0.0.1:8000/almacen/o/a.png",
                      # el portátil servidor por su nombre en Tailscale, sin dominio
                      "http://kiroku-server:8000/almacen/o/3f2a0000-0000-4000-8000-000000000000.jpg",
                      "http://localhost:8000/almacen/o/a.png"]:
            self.assertEqual(campo.clean(bueno), bueno)
        self.assertEqual(campo.clean(""), "")
        from django.core.exceptions import ValidationError
        for malo in ["javascript:alert(1)", "file:///C:/fotos/a.png", "blob:http://127.0.0.1:8000/abc",
                     "data:image/png;base64,AAAA", "C:\\fotos\\a.png", "/home/ana/a.png", "ftp://ejemplo.org/a.png",
                     "http://kiroku server/a.png", "http://kiroku-server:puerto/a.png", "http://-mal-/a.png"]:
            with self.subTest(malo), self.assertRaises(ValidationError):
                campo.clean(malo)

    def test_el_modelo_tambien_lo_valida(self):
        from django.core.exceptions import ValidationError
        item = Item(name="Espada", image="file:///C:/espada.png")
        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_el_selector(self):
        html = SelectorImagen().render("image", "https://ejemplo.org/a.png", attrs={"id": "id_image"})
        self.assertIn('name="image"', html)
        self.assertIn('type="url"', html)
        self.assertIn('value="https://ejemplo.org/a.png"', html)
        self.assertIn('data-subir="/almacen/subir/"', html)
        self.assertIn('<input type="file"', html)
        self.assertNotIn('type="file" name=', html)  # el archivo nunca viaja con el formulario
        self.assertIn('accept="image/avif,image/gif,image/jpeg,image/png,image/webp"', html)

    def test_ids_en_uso(self):
        usada, libre = self.subido(), self.subido(png_bytes(color="#000000"))
        Item.objects.create(name="Espada", image=usada.url)
        Item.objects.create(name="Escudo", image="https://ejemplo.org/escudo.png")
        self.assertEqual(ids_en_uso(), {usada.id})
        self.assertIsNone(id_de_url("https://ejemplo.org/escudo.png"))
        self.assertEqual(id_de_url(f"http://otro-nombre:8000/almacen/o/{libre.id}.png"), libre.id)


class ComandosTests(AlmacenTestCase):
    def envejecer(self, obj, horas):
        Objeto.objects.filter(pk=obj.pk).update(creado=timezone.now() - timedelta(hours=horas))

    def test_limpiar_almacen(self):
        usada, vieja, nueva = self.subido(), self.subido(png_bytes(color="#111111")), self.subido(png_bytes(color="#222222"))
        Campaign.objects.create(name="Alforge", start_date="2026-01-01", cover=usada.url)
        self.envejecer(usada, 24 * 30)
        self.envejecer(vieja, 24 * 30)
        tmp_viejo, tmp_nuevo = self.tmp_dir / "a.part", self.tmp_dir / "b.part"
        tmp_viejo.write_bytes(b"x")
        tmp_nuevo.write_bytes(b"x")
        hace_dos_dias = time.time() - 2 * 86400
        os.utime(tmp_viejo, (hace_dos_dias, hace_dos_dias))

        call_command("limpiar_almacen", "--simular", stdout=io.StringIO())
        self.assertEqual(Objeto.objects.count(), 3)
        self.assertTrue(tmp_viejo.exists())

        salida = io.StringIO()
        call_command("limpiar_almacen", stdout=salida)
        self.assertIn("1 imágenes sin usar", salida.getvalue())
        self.assertEqual(set(Objeto.objects.values_list("pk", flat=True)), {usada.pk, nueva.pk})
        self.assertFalse(vieja.ruta_absoluta.exists())
        self.assertFalse(tmp_viejo.exists())
        self.assertTrue(tmp_nuevo.exists())

    def test_verificar_integridad(self):
        bien, falta, cambiada = self.subido(), self.subido(png_bytes(color="#111111")), self.subido(png_bytes(color="#222222"))
        falta.ruta_absoluta.unlink()
        datos = bytearray(cambiada.ruta_absoluta.read_bytes())
        datos[-5] ^= 0xFF  # mismo tamaño, otros bytes
        cambiada.ruta_absoluta.write_bytes(bytes(datos))
        huerfano = self.objetos_dir / "aa" / "bb" / "huerfano.png"
        huerfano.parent.mkdir(parents=True)
        huerfano.write_bytes(b"x")

        salida = io.StringIO()
        call_command("verificar_integridad", stdout=salida)
        texto = salida.getvalue()
        self.assertIn(f"FALTA archivo: {falta.id}", texto)
        self.assertNotIn("HASH distinto", texto)
        self.assertIn("huerfano.png", texto)
        salida = io.StringIO()
        call_command("verificar_integridad", "--hash", stdout=salida)
        self.assertIn(f"HASH distinto (archivo alterado): {cambiada.id}", salida.getvalue())
        self.assertNotIn(str(bien.id), salida.getvalue())
        self.assertIn("Problemas encontrados: 3", salida.getvalue())

    def test_migrar_imagenes_de_media(self):
        media = Path(tempfile.mkdtemp(prefix="kiroku-test-media-"))
        (media / "portadas").mkdir()
        (media / "portadas" / "alforge.png").write_bytes(png_bytes())
        (media / "portadas" / "mapa.svg").write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        con_png = Campaign.objects.create(name="A", start_date="2026-01-01", cover="portadas/alforge.png")
        otra_igual = Campaign.objects.create(name="B", start_date="2026-01-01", cover="portadas/alforge.png")
        con_svg = Campaign.objects.create(name="C", start_date="2026-01-01", cover="portadas/mapa.svg")
        sin_archivo = Campaign.objects.create(name="D", start_date="2026-01-01", cover="portadas/no-esta.jpg")
        externa = Campaign.objects.create(name="E", start_date="2026-01-01", cover="https://ejemplo.org/e.png")

        with override_settings(MEDIA_ROOT=media):
            call_command("migrar_imagenes_al_almacen", "--simular", stdout=io.StringIO())
            self.assertFalse(Objeto.objects.exists())
            salida = io.StringIO()
            call_command("migrar_imagenes_al_almacen", stdout=salida)
            call_command("migrar_imagenes_al_almacen", stdout=io.StringIO())  # otra vez: nada nuevo

        obj = Objeto.objects.get()  # la misma imagen en dos campañas: una sola vez
        for campana in (con_png, otra_igual):
            campana.refresh_from_db()
            self.assertEqual(campana.cover, obj.url)
        self.assertEqual(obj.ruta_absoluta.read_bytes(), (media / "portadas" / "alforge.png").read_bytes())
        self.assertTrue((media / "portadas" / "alforge.png").exists())  # media/ no se toca
        self.assertIn("con problemas: 2", salida.getvalue())
        for campana, valor in [(con_svg, "portadas/mapa.svg"), (sin_archivo, "portadas/no-esta.jpg"),
                               (externa, "https://ejemplo.org/e.png")]:
            campana.refresh_from_db()
            self.assertEqual(campana.cover, valor)

        with override_settings(MEDIA_ROOT=media):
            call_command("migrar_imagenes_al_almacen", "--vaciar-fallidas", stdout=io.StringIO())
        con_svg.refresh_from_db()
        self.assertEqual(con_svg.cover, "")

    def test_cambiar_url_almacen(self):
        obj = self.subido()
        item = Item.objects.create(name="Espada", image=obj.url)
        externo = Item.objects.create(name="Escudo", image="http://testserver/otra/cosa.png")
        call_command("cambiar_url_almacen", "--de", "http://testserver", "--a", "http://kiroku-server:8000",
                     stdout=io.StringIO())
        item.refresh_from_db()
        self.assertEqual(item.image, obj.url)
        call_command("cambiar_url_almacen", "--de", "http://testserver/", "--a", "http://kiroku-server:8000",
                     "--aplicar", stdout=io.StringIO())
        item.refresh_from_db()
        externo.refresh_from_db()
        self.assertEqual(item.image, f"http://kiroku-server:8000/almacen/o/{obj.id}.png")
        self.assertEqual(externo.image, "http://testserver/otra/cosa.png")

    def test_estado_almacen(self):
        self.subido()
        salida = io.StringIO()
        call_command("estado_almacen", stdout=salida)
        self.assertIn("Imágenes:       1 (1 sin usar)", salida.getvalue())


class AdminTests(AlmacenTestCase):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser("jefa", password="x")
        self.client.force_login(self.admin)

    def test_lista_y_detalle(self):
        obj = self.subido()
        self.assertContains(self.client.get(reverse("admin:almacen_objeto_changelist")), obj.url)
        self.assertContains(self.client.get(reverse("admin:almacen_objeto_changelist") + "?en_uso=no"), obj.url)
        self.assertContains(self.client.get(reverse("admin:almacen_objeto_change", args=[obj.pk])), "?descargar=1")

    def test_borrar_desde_el_admin_quita_el_archivo(self):
        obj = self.subido()
        self.client.post(reverse("admin:almacen_objeto_delete", args=[obj.pk]), {"post": "yes"})
        self.assertFalse(Objeto.objects.exists())
        self.assertFalse(obj.ruta_absoluta.exists())

    def test_los_modelos_con_imagen_usan_el_selector(self):
        pagina = self.client.get(reverse("admin:CampaignManager_item_add")).content.decode()
        self.assertIn("data-selector-imagen", pagina)
        self.assertIn("almacen/imagenes.js", pagina)


class BorradoAutomaticoTests(AlmacenTestCase):
    """Una imagen que deja de usarse en toda la web se borra del almacén en el momento (signals.py)."""

    def setUp(self):
        super().setUp()
        self.a, self.b = self.subido(), self.subido(png_bytes(color="#123456"))

    def guardar(self, obj, **cambios):
        with self.captureOnCommitCallbacks(execute=True):
            for campo, valor in cambios.items():
                setattr(obj, campo, valor)
            obj.save()

    def sigue(self, objeto):
        return Objeto.objects.filter(pk=objeto.pk).exists() and objeto.ruta_absoluta.exists()

    def test_cambiar_o_quitar_la_imagen(self):
        espada = Item.objects.create(name="Espada", image=self.a.url)
        self.guardar(espada, image=self.b.url)
        self.assertFalse(self.sigue(self.a))  # fila y archivo
        self.assertTrue(self.sigue(self.b))
        self.guardar(espada, image="")
        self.assertFalse(self.sigue(self.b))

    def test_una_imagen_que_usa_otro_campo_se_queda(self):
        espada = Item.objects.create(name="Espada", image=self.a.url)
        copia = Item.objects.create(name="Espada (copia)", image=self.a.url + "#encuadre=50,30,1.5", template=espada)
        Campaign.objects.create(name="Alforge", start_date="2026-01-01", cover=self.b.url)
        self.guardar(espada, image="")
        self.assertTrue(self.sigue(self.a))  # la copia la usa (con otro encuadre)
        with self.captureOnCommitCallbacks(execute=True):
            copia.delete()
        self.assertFalse(self.sigue(self.a))
        self.assertTrue(self.sigue(self.b))

    def test_cambiar_solo_el_encuadre_o_otro_campo_no_borra(self):
        espada = Item.objects.create(name="Espada", image=self.a.url)
        self.guardar(espada, image=self.a.url + "#encuadre=40,10,2")
        self.guardar(espada, name="Espada larga")
        with self.captureOnCommitCallbacks(execute=True):
            espada.save(update_fields=["name"])
        self.assertTrue(self.sigue(self.a))

    def test_borrar_lo_que_la_tenia(self):
        campana = Campaign.objects.create(name="Alforge", start_date="2026-01-01", cover=self.a.url)
        campana.maps.create(name="Mapa", image=self.b.url)
        with self.captureOnCommitCallbacks(execute=True):
            campana.delete()  # el mapa se va en cascada
        self.assertFalse(self.sigue(self.a))
        self.assertFalse(self.sigue(self.b))

    def test_si_el_cambio_se_deshace_la_imagen_sigue(self):
        from django.db import transaction
        espada = Item.objects.create(name="Espada", image=self.a.url)
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    espada.image = ""
                    espada.save()
                    raise RuntimeError
            except RuntimeError:
                pass
        self.assertTrue(self.sigue(self.a))

    def test_enlaces_externos(self):
        escudo = Item.objects.create(name="Escudo", image="https://ejemplo.org/escudo.png")
        self.guardar(escudo, image=self.a.url)
        self.guardar(escudo, image="https://ejemplo.org/otro.png")
        self.assertFalse(self.sigue(self.a))
        self.assertTrue(self.sigue(self.b))  # lo que nadie ha quitado de un campo no se toca aquí


class EncuadreTests(AlmacenTestCase):
    """El encuadre va en la URL (#encuadre=x,y,zoom) y lo aplica el CSS: el archivo no se toca."""

    def test_estilo(self):
        from .encuadre import estilo
        url = "http://testserver/almacen/o/3f2a0000-0000-4000-8000-000000000000.jpg"
        self.assertEqual(estilo(url), "")
        self.assertEqual(estilo(url + "#encuadre=40,12.5,1.75"),
                         "object-position:40% 12.5%;scale:1.75;transform-origin:40% 12.5%")
        self.assertEqual(estilo(url + "#encuadre=300,50,9"), "object-position:100% 50%;scale:4;transform-origin:100% 50%")
        for malo in ["#encuadre=a,b,c", "#encuadre=50,50", "#encuadre=50,50,1;color:red", "#otra"]:
            self.assertEqual(estilo(url + malo), "", malo)

    def test_la_url_con_encuadre_vale_y_sigue_siendo_la_misma_imagen(self):
        obj = self.subido()
        url = obj.url + "#encuadre=50,30,1.4"
        self.assertEqual(ImagenURLFormField().clean(url), url)
        self.assertEqual(id_de_url(url), obj.id)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_el_selector_con_encuadre(self):
        html = SelectorImagen(encuadre="personaje", nombre="Aria").render(
            "portrait", "https://ejemplo.org/a.png#encuadre=50,30,1.4", attrs={"id": "id_portrait"})
        self.assertIn('data-encuadre="personaje"', html)
        self.assertIn('data-nombre="Aria"', html)
        self.assertIn("data-selector-encuadrar", html)
        self.assertIn('style="object-position:50% 30%;scale:1.4;transform-origin:50% 30%"', html)
        self.assertNotIn("data-encuadre", SelectorImagen().render("image", "", attrs={"id": "id_image"}))

    def test_los_campos_de_personajes_y_objetos_se_encuadran(self):
        from CampaignManager.models import Character
        self.assertEqual(Character._meta.get_field("portrait").formfield().widget.encuadre, "personaje")
        self.assertEqual(Item._meta.get_field("image").formfield().widget.encuadre, "objeto")
        self.assertEqual(Campaign._meta.get_field("cover").formfield().widget.encuadre, "")
        admin = get_user_model().objects.create_superuser("jefa", password="x")
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("admin:CampaignManager_item_add")), 'data-encuadre="objeto"')
