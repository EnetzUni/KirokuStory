from django.contrib import admin
from django.template.defaultfilters import filesizeformat
from django.utils.html import format_html

from .fields import ImagenURLField
from .models import Objeto
from .servicios import ids_en_uso


class ImagenesAdminMixin:
    """Para los ModelAdmin con un ImagenURLField: el admin pondría su caja de URL de siempre
    (AdminURLFieldWidget, por ser un URLField); así sale el selector que sube al almacén, con su encuadre."""

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if isinstance(db_field, ImagenURLField):
            return db_field.formfield()
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class EnUsoFilter(admin.SimpleListFilter):
    title = "en uso"
    parameter_name = "en_uso"

    def lookups(self, request, model_admin):
        return [("si", "Sí"), ("no", "No (se borrará con limpiar_almacen)")]

    def queryset(self, request, queryset):
        if self.value() == "si":
            return queryset.filter(pk__in=ids_en_uso())
        if self.value() == "no":
            return queryset.exclude(pk__in=ids_en_uso())
        return queryset


@admin.register(Objeto)
class ObjetoAdmin(admin.ModelAdmin):
    list_display = ("miniatura", "nombre_original", "mime", "dimensiones", "peso", "subido_por", "creado")
    list_filter = (EnUsoFilter, "mime")
    search_fields = ["nombre_original", "sha256", "id"]
    list_select_related = ["subido_por"]
    readonly_fields = ("vista", "enlace", "id", "ext", "mime", "tamano", "sha256", "ancho", "alto",
                       "nombre_original", "subido_por", "creado")
    fields = readonly_fields

    def has_add_permission(self, request):
        return False  # se sube desde la web (o con los comandos), nunca a mano aquí

    def has_change_permission(self, request, obj=None):
        return False  # el original no se toca

    def delete_model(self, request, obj):
        obj.borrar()

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            obj.borrar()

    @admin.display(description="")
    def miniatura(self, obj):
        return format_html('<img src="{}" alt="" style="height:48px;width:auto" loading="lazy">', obj.url)

    @admin.display(description="Imagen")
    def vista(self, obj):
        return format_html('<img src="{}" alt="" style="max-height:320px;max-width:100%">', obj.url)

    @admin.display(description="URL")
    def enlace(self, obj):
        return format_html('<a href="{0}" target="_blank" rel="noopener">{0}</a> · <a href="{0}?descargar=1">Descargar el original</a>', obj.url)

    @admin.display(description="Tamaño", ordering="ancho")
    def dimensiones(self, obj):
        return f"{obj.ancho} × {obj.alto}" if obj.ancho else "—"

    @admin.display(description="Peso", ordering="tamano")
    def peso(self, obj):
        return filesizeformat(obj.tamano)
