from django.contrib import admin

from .models import Building, Floor, QRCode, Zone


class FloorInline(admin.TabularInline):
    model = Floor
    extra = 0


@admin.register(Building)
class BuildingAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_demo", "is_reconstruction")
    inlines = [FloorInline]


class ZoneInline(admin.TabularInline):
    model = Zone
    extra = 0
    fields = ("name", "short_label", "kind", "accuracy", "x", "y", "width", "height")


@admin.register(Floor)
class FloorAdmin(admin.ModelAdmin):
    list_display = ("__str__", "building", "number", "plan_width", "plan_height")
    list_filter = ("building",)
    inlines = [ZoneInline]


@admin.register(Zone)
class ZoneAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "accuracy", "floor")
    list_filter = ("kind", "accuracy", "floor__building", "floor")
    search_fields = ("name", "short_label")


@admin.register(QRCode)
class QRCodeAdmin(admin.ModelAdmin):
    list_display = ("token", "zone", "label", "is_active", "scan_count", "created_at")
    list_filter = ("is_active", "zone__floor")
    search_fields = ("token", "zone__name", "label")
    readonly_fields = ("token", "scan_count", "created_at", "created_by")
