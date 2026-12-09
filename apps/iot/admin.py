from django.contrib import admin, messages
from django.utils.translation import gettext_lazy as _

from apps.core.audit import log_action

from .models import Device, DeviceAlert


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "zone", "is_active", "is_simulated", "last_seen_at", "battery")
    list_filter = ("kind", "is_active", "is_simulated", "zone__floor")
    search_fields = ("name", "key_id")
    readonly_fields = ("key_id", "last_seen_at", "battery", "created_at")
    autocomplete_fields = ()
    actions = ["rotate_key"]

    def save_model(self, request, obj, form, change):
        key = None
        if not change:
            key = obj.issue_key()
        super().save_model(request, obj, form, change)
        if key:
            log_action("iot.device_created", request=request, target=f"device:{obj.pk}")
            messages.warning(
                request,
                _("Ключ устройства «%(name)s»: %(key)s — скопируйте сейчас, он больше не будет показан.")
                % {"name": obj.name, "key": key},
            )

    @admin.action(description=_("Выпустить новый ключ (старый перестанет работать)"))
    def rotate_key(self, request, queryset):
        for device in queryset:
            key = device.issue_key()
            device.save(update_fields=["key_id", "key_hash"])
            log_action("iot.key_rotated", request=request, target=f"device:{device.pk}")
            messages.warning(
                request,
                _("Новый ключ «%(name)s»: %(key)s — скопируйте сейчас, он больше не будет показан.")
                % {"name": device.name, "key": key},
            )


@admin.register(DeviceAlert)
class DeviceAlertAdmin(admin.ModelAdmin):
    list_display = ("created_at", "device", "kind", "level", "value", "acknowledged_at")
    list_filter = ("kind", "level")
    readonly_fields = [f.name for f in DeviceAlert._meta.fields]

    def has_add_permission(self, request):
        return False
