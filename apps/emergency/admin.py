from django.contrib import admin

from .models import BlockedPassage, EmergencyEvent, SafetyCheckin


@admin.register(EmergencyEvent)
class EmergencyEventAdmin(admin.ModelAdmin):
    list_display = ("__str__", "is_drill", "started_by", "started_at", "ended_at")
    readonly_fields = ("started_at", "started_by", "ended_at", "ended_by")


@admin.register(SafetyCheckin)
class SafetyCheckinAdmin(admin.ModelAdmin):
    list_display = ("event", "status", "zone", "created_at")
    list_filter = ("status", "event")
    exclude = ("device_hash",)


@admin.register(BlockedPassage)
class BlockedPassageAdmin(admin.ModelAdmin):
    list_display = ("zone", "event", "note", "created_by", "created_at")
