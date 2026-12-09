from django.contrib import admin, messages
from django.utils.translation import gettext_lazy as _

from apps.core.audit import log_action

from .models import Robot


@admin.register(Robot)
class RobotAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_simulated", "is_active", "battery", "base_zone", "last_seen_at")
    readonly_fields = ("key_id", "last_seen_at", "reported_status")
    actions = ["issue_api_key"]

    @admin.action(description=_("Выпустить ключ API для физического робота"))
    def issue_api_key(self, request, queryset):
        for robot in queryset:
            key = robot.issue_key()
            robot.save(update_fields=["key_id", "key_hash"])
            log_action("robot.key_issued", request=request, target=f"robot:{robot.pk}")
            messages.warning(request, _("Ключ «%(name)s»: %(key)s — скопируйте сейчас, он больше не будет показан.") % {"name": robot.name, "key": key})
