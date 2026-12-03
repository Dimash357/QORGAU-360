from django.contrib import admin

from .models import Incident, IncidentEvent


class IncidentEventInline(admin.TabularInline):
    model = IncidentEvent
    extra = 0
    can_delete = False
    readonly_fields = ("created_at", "kind", "actor", "from_status", "to_status", "text")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Incident)
class IncidentAdmin(admin.ModelAdmin):
    """Read-mostly view: status changes go through the dispatcher panel to keep history consistent."""

    list_display = ("code", "category", "priority", "status", "zone", "assigned_to", "created_at", "is_demo")
    list_filter = ("status", "category", "priority", "source", "is_demo")
    search_fields = ("code", "zone__name", "location_note")
    date_hierarchy = "created_at"
    inlines = [IncidentEventInline]
    readonly_fields = [f.name for f in Incident._meta.fields if f.name not in ("is_demo",)]

    def has_add_permission(self, request):
        return False
