"""Campus structure and QR code management for administrators."""

from django import forms
from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import admin_required
from apps.core.audit import log_action

from .maps import build_floor_map
from .models import Building, Floor, QRCode, Zone
from .qr import render_qr_png


class BuildingForm(forms.ModelForm):
    class Meta:
        model = Building
        fields = ["name", "code", "address"]


class FloorForm(forms.ModelForm):
    class Meta:
        model = Floor
        fields = ["building", "number", "name"]


class ZoneForm(forms.ModelForm):
    class Meta:
        model = Zone
        fields = ["name", "short_label", "kind", "x", "y", "width", "height"]

    def __init__(self, *args, floor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.floor = floor

    def clean(self):
        data = super().clean()
        if self.floor and all(k in data for k in ("x", "y", "width", "height")):
            if data["x"] + data["width"] > self.floor.plan_width or data["y"] + data["height"] > self.floor.plan_height:
                raise forms.ValidationError(
                    _("Зона выходит за границы плана этажа (%(w)s × %(h)s).")
                    % {"w": self.floor.plan_width, "h": self.floor.plan_height}
                )
        return data


class QRForm(forms.Form):
    label = forms.CharField(max_length=120, required=False)


@admin_required
def overview(request):
    building_form = BuildingForm(prefix="b")
    floor_form = FloorForm(prefix="f")
    if request.method == "POST":
        if "add_building" in request.POST:
            building_form = BuildingForm(request.POST, prefix="b")
            if building_form.is_valid():
                building = building_form.save()
                log_action("campus.building_created", request=request, target=f"building:{building.pk}")
                messages.success(request, _("Корпус «%(name)s» добавлен.") % {"name": building.name})
                return redirect("campus:overview")
        elif "add_floor" in request.POST:
            floor_form = FloorForm(request.POST, prefix="f")
            if floor_form.is_valid():
                floor = floor_form.save()
                log_action("campus.floor_created", request=request, target=f"floor:{floor.pk}")
                messages.success(request, _("Этаж добавлен."))
                return redirect("campus:floor", pk=floor.pk)

    buildings = Building.objects.prefetch_related("floors").annotate(
        zone_count=Count("floors__zones", distinct=True),
        qr_active=Count("floors__zones__qr_codes", filter=Q(floors__zones__qr_codes__is_active=True), distinct=True),
    )
    floors = Floor.objects.select_related("building").annotate(
        zone_count=Count("zones", distinct=True),
        qr_total=Count("zones__qr_codes", distinct=True),
        qr_active=Count("zones__qr_codes", filter=Q(zones__qr_codes__is_active=True), distinct=True),
    )
    return render(
        request,
        "campus/overview.html",
        {"buildings": buildings, "floors": floors, "building_form": building_form, "floor_form": floor_form},
    )


@admin_required
def floor_detail(request, pk):
    floor = get_object_or_404(Floor.objects.select_related("building"), pk=pk)
    zone_form = ZoneForm(floor=floor, prefix="z")
    if request.method == "POST":
        zone_form = ZoneForm(request.POST, floor=floor, prefix="z")
        if zone_form.is_valid():
            zone = zone_form.save(commit=False)
            zone.floor = floor
            zone.save()
            log_action("campus.zone_created", request=request, target=f"zone:{zone.pk}")
            messages.success(request, _("Зона «%(name)s» добавлена.") % {"name": zone.name})
            return redirect("campus:floor", pk=floor.pk)

    selected = request.GET.get("zone")
    zones = floor.zones.prefetch_related("qr_codes").order_by("kind", "name")
    return render(
        request,
        "campus/floor.html",
        {
            "floor": floor,
            "zones": zones,
            "zone_form": zone_form,
            "floor_map": build_floor_map(floor, selected_zone_id=int(selected) if selected and selected.isdigit() else None),
            "floors": Floor.objects.select_related("building").order_by("building__code", "number"),
        },
    )


@admin_required
@require_POST
def create_qr(request, zone_pk):
    zone = get_object_or_404(Zone, pk=zone_pk)
    form = QRForm(request.POST)
    label = form.cleaned_data["label"] if form.is_valid() else ""
    qr = QRCode.objects.create(zone=zone, label=label, created_by=request.user)
    log_action("qr.created", request=request, target=f"qr:{qr.pk}", details=f"zone={zone.pk}")
    messages.success(request, _("QR-код для зоны «%(zone)s» создан.") % {"zone": zone.name})
    return redirect(f"{_floor_url(zone.floor_id)}?zone={zone.pk}#zone-{zone.pk}")


@admin_required
@require_POST
def toggle_qr(request, pk):
    qr = get_object_or_404(QRCode.objects.select_related("zone"), pk=pk)
    qr.is_active = not qr.is_active
    qr.save(update_fields=["is_active"])
    log_action("qr.activated" if qr.is_active else "qr.deactivated", request=request, target=f"qr:{qr.pk}")
    if qr.is_active:
        messages.success(request, _("QR-код активирован."))
    else:
        messages.success(request, _("QR-код деактивирован: по нему больше нельзя отправить обращение."))
    return redirect(f"{_floor_url(qr.zone.floor_id)}?zone={qr.zone_id}#zone-{qr.zone_id}")


@admin_required
@require_GET
def qr_png(request, pk):
    qr = get_object_or_404(QRCode.objects.select_related("zone"), pk=pk)
    response = HttpResponse(render_qr_png(qr), content_type="image/png")
    if request.GET.get("download"):
        response["Content-Disposition"] = f'attachment; filename="qorgau-qr-{qr.zone_id}-{qr.token}.png"'
    response["Cache-Control"] = "private, max-age=300"
    return response


@admin_required
@require_GET
def print_sheet(request, floor_pk):
    floor = get_object_or_404(Floor.objects.select_related("building"), pk=floor_pk)
    codes = QRCode.objects.filter(zone__floor=floor, is_active=True).select_related("zone")
    return render(request, "campus/print.html", {"floor": floor, "codes": codes})


def _floor_url(floor_id) -> str:
    return reverse("campus:floor", kwargs={"pk": floor_id})
