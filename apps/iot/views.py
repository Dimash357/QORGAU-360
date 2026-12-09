from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import coordinator_required, role_required, staff_required
from apps.core.audit import log_action
from apps.core.charts import line_chart

from . import services
from .forms import ThresholdForm
from .models import METRIC_UNITS, Device, DeviceAlert, Metric

alert_handlers_required = role_required(Role.ADMIN, Role.DISPATCHER, Role.SECURITY)


@staff_required
@require_GET
def dashboard(request):
    devices = list(Device.objects.select_related("zone__floor").order_by("zone__floor__number", "name"))
    latest = {}
    for device in devices:
        reading = device.readings.filter(metric=device.primary_metric).first()
        latest[device.pk] = reading
        device.latest = reading
        device.unit = METRIC_UNITS[device.primary_metric]
    states = [d.state for d in devices]
    context = {
        "devices": devices,
        "alerts": services.open_alerts()[:50],
        "counts": {
            "total": len(devices),
            "online": sum(1 for d in devices if d.is_online),
            "alarm": states.count("alarm"),
            "offline": states.count("offline"),
        },
        "has_simulated": any(d.is_simulated for d in devices),
        "can_ack": request.user.role in (Role.ADMIN, Role.DISPATCHER, Role.SECURITY),
    }
    template = "iot/_dashboard_body.html" if request.headers.get("HX-Request") else "iot/dashboard.html"
    return render(request, template, context)


@staff_required
@require_GET
def device_detail(request, pk):
    device = get_object_or_404(Device.objects.select_related("zone__floor__building"), pk=pk)
    hours = int(request.GET["hours"]) if request.GET.get("hours") in ("1", "6", "24") else 6
    charts = []
    for metric in device.metrics:
        if metric == Metric.BUTTON:
            continue
        warn, alarm = device.thresholds(metric)
        rows = services.series(device, metric, hours=hours)
        charts.append({
            "metric": Metric(metric).label,
            "unit": METRIC_UNITS[metric],
            "chart": line_chart(
                rows,
                thresholds=[(warn, _("предупреждение"), "warn"), (alarm, _("тревога"), "alarm")],
                fmt="{:.1f}" if metric == Metric.TEMPERATURE else "{:.2f}",
            ),
            "rows": rows[-20:][::-1],
        })
    warn, alarm = device.thresholds(device.primary_metric)
    return render(request, "iot/device.html", {
        "device": device,
        "hours": hours,
        "charts": charts,
        "alerts": device.alerts.select_related("incident", "acknowledged_by")[:30],
        "threshold_form": ThresholdForm(initial={"warn_threshold": warn, "alarm_threshold": alarm}),
        "can_configure": request.user.is_coordinator and device.primary_metric != Metric.BUTTON,
        "can_ack": request.user.role in (Role.ADMIN, Role.DISPATCHER, Role.SECURITY),
    })


@alert_handlers_required
@require_POST
def acknowledge(request, pk):
    alert = get_object_or_404(DeviceAlert, pk=pk)
    services.acknowledge(alert, request.user, request=request)
    messages.success(request, _("Событие отмечено как проверенное."))
    if request.POST.get("next") == "device":
        return redirect("iot:device", pk=alert.device_id)
    return redirect("iot:dashboard")


@coordinator_required
@require_POST
def thresholds(request, pk):
    device = get_object_or_404(Device, pk=pk)
    form = ThresholdForm(request.POST)
    if form.is_valid():
        device.warn_threshold = form.cleaned_data["warn_threshold"]
        device.alarm_threshold = form.cleaned_data["alarm_threshold"]
        device.save(update_fields=["warn_threshold", "alarm_threshold"])
        log_action("iot.thresholds", request=request, target=f"device:{device.pk}",
                   details=f"{device.warn_threshold}/{device.alarm_threshold}")
        messages.success(request, _("Пороги сохранены."))
    else:
        for error in form.errors.values():
            messages.error(request, error[0])
    return redirect("iot:device", pk=device.pk)
