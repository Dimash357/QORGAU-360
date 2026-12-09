import csv

from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.accounts.permissions import coordinator_required
from apps.core.audit import log_action
from apps.core.charts import column_chart, hbar_rows, heatmap

from . import services


def _params(request):
    days = services.PERIODS.get(request.GET.get("days", "7"), 7)
    include_demo = request.GET.get("demo", "1") != "0"
    return days, include_demo


@coordinator_required
@require_GET
def dashboard(request):
    days, include_demo = _params(request)
    data = services.build(days, include_demo)
    context = {
        **data,
        "include_demo": include_demo,
        "periods": [("1", "24 ч"), ("7", "7 дней"), ("30", "30 дней"), ("90", "90 дней")],
        "dynamics_chart": column_chart(data["dynamics"]),
        "category_rows": hbar_rows(data["by_category"]),
        "floor_rows": hbar_rows(data["by_floor"][:10]),
        "staff_rows": hbar_rows(data["staff_load"][:10]),
        "heat": heatmap(data["heat"], services.WEEKDAYS),
    }
    return render(request, "analytics/dashboard.html", context)


@coordinator_required
@require_GET
def export_csv(request):
    """Anonymised export: no description, phone, names or tracking data."""
    days, include_demo = _params(request)
    start, end = services.period_bounds(days)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="qorgau-incidents-{timezone.localdate():%Y%m%d}-{days}d.csv"'
    response.write("﻿")  # Excel opens UTF-8 correctly with a BOM
    writer = csv.writer(response)
    writer.writerow([
        "code", "category", "priority", "status", "source", "floor", "zone", "created_at",
        "reaction_seconds", "processing_seconds", "responder_role", "guest", "demo",
    ])
    for i in services.incidents_in(start, end, include_demo).order_by("created_at"):
        reaction = services.reaction_seconds(i)
        processing = services.processing_seconds(i)
        writer.writerow([
            i.code, i.category, i.priority, i.status, i.source,
            i.zone.floor.number if i.zone_id else "", _safe(i.zone.name) if i.zone_id else "",
            timezone.localtime(i.created_at).isoformat(timespec="seconds"),
            int(reaction) if reaction is not None else "", int(processing) if processing is not None else "",
            i.assigned_to.role if i.assigned_to_id else "", int(i.is_guest), int(i.is_demo),
        ])
    log_action("analytics.export", request=request, details=f"days={days} demo={int(include_demo)}")
    return response


def _safe(value: str) -> str:
    """Spreadsheet formula injection guard."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value
