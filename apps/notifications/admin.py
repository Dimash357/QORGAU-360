from django.contrib import admin

from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("incident", "recipient", "channel", "status", "created_at", "sent_at")
    list_filter = ("status", "channel")
    readonly_fields = ("incident", "recipient", "channel", "status", "error", "created_at", "sent_at")

    def has_add_permission(self, request):
        return False
