"""Analytics over recorded incidents. Only measured values: no estimates or invented effectiveness."""

import statistics
from collections import Counter, defaultdict
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone

from apps.emergency.models import EmergencyEvent, SafetyCheckin
from apps.incidents.models import CLOSED_STATUSES, Category, Incident, Status
from apps.iot.models import Device, DeviceAlert

PERIODS = {"1": 1, "7": 7, "30": 30, "90": 90}
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def period_bounds(days: int):
    """24 h is a rolling window; longer periods are whole local days ending today."""
    end = timezone.now()
    if days == 1:
        return end - timedelta(days=1), end
    today = timezone.localtime(end).replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=days - 1), end


def incidents_in(start, end, include_demo=True):
    qs = Incident.objects.filter(created_at__gte=start, created_at__lt=end).select_related("zone__floor", "assigned_to")
    if not include_demo:
        qs = qs.filter(is_demo=False)
    return qs


def _stats(values):
    if not values:
        return {"mean": None, "median": None, "n": 0}
    return {"mean": statistics.fmean(values), "median": statistics.median(values), "n": len(values)}


def reaction_seconds(i):
    return (i.accepted_at - i.created_at).total_seconds() if i.accepted_at else None


def processing_seconds(i):
    return (i.closed_at - i.created_at).total_seconds() if i.closed_at and i.status == Status.RESOLVED else None


def is_overdue(i, now) -> bool:
    deadline = settings.ACCEPT_DEADLINE_SECONDS
    if i.accepted_at:
        return (i.accepted_at - i.created_at).total_seconds() > deadline
    if i.status == Status.NEW:
        return (now - i.created_at).total_seconds() > deadline
    return False


def build(days: int, include_demo: bool = True) -> dict:
    start, end = period_bounds(days)
    now = timezone.now()
    incidents = list(incidents_in(start, end, include_demo))
    reactions = [r for r in map(reaction_seconds, incidents) if r is not None]
    processing = [p for p in map(processing_seconds, incidents) if p is not None]

    by_category = Counter(i.category for i in incidents)
    by_floor = Counter(i.zone.floor.label if i.zone_id else "Без зоны" for i in incidents)
    by_zone = Counter(f"{i.zone.floor.label} · {i.zone.name}" for i in incidents if i.zone_id)

    # Daily dynamics: one column per day (or per hour for a one-day period).
    buckets = []
    if days == 1:
        for h in range(24):
            b_start = (start + timedelta(hours=h)).replace(minute=0, second=0, microsecond=0)
            buckets.append((b_start, b_start + timedelta(hours=1), timezone.localtime(b_start).strftime("%H:00")))
    else:
        first = timezone.localtime(start)
        for d in range(days):
            b_start = first + timedelta(days=d)
            buckets.append((b_start, b_start + timedelta(days=1), b_start.strftime("%d.%m")))
    dynamics = [
        {"label": label, "value": sum(1 for i in incidents if b0 <= i.created_at < b1)} for b0, b1, label in buckets
    ]

    heat = defaultdict(int)
    for i in incidents:
        local = timezone.localtime(i.created_at)
        heat[local.weekday(), local.hour] += 1

    staff = defaultdict(list)
    for i in incidents:
        if i.assigned_to_id:
            staff[i.assigned_to].append(i)
    staff_load = sorted(
        (
            {
                "label": str(person),
                "role": person.get_role_display(),
                "value": len(items),
                "active": sum(1 for i in items if i.is_active),
                "median_reaction": _stats([r for r in map(reaction_seconds, items) if r is not None])["median"],
            }
            for person, items in staff.items()
        ),
        key=lambda row: -row["value"],
    )

    events = EmergencyEvent.objects.filter(started_at__gte=start, started_at__lt=end)
    if not include_demo:
        events = events.filter(is_demo=False)
    checkins = SafetyCheckin.objects.filter(event__in=events)
    alerts = DeviceAlert.objects.filter(created_at__gte=start, created_at__lt=end)
    devices = list(Device.objects.filter(is_active=True))

    return {
        "days": days,
        "start": start,
        "end": end,
        "total": len(incidents),
        "demo_count": sum(1 for i in incidents if i.is_demo),
        "guest_count": sum(1 for i in incidents if i.is_guest),
        "active": sum(1 for i in incidents if i.is_active),
        "resolved": sum(1 for i in incidents if i.status == Status.RESOLVED),
        "cancelled": sum(1 for i in incidents if i.status == Status.CANCELLED),
        "overdue": sum(1 for i in incidents if is_overdue(i, now)),
        "reaction": _stats(reactions),
        "processing": _stats(processing),
        "by_category": [
            {"label": str(Category(c).label), "value": by_category.get(c, 0)} for c in Category.values
        ],
        "by_floor": sorted(({"label": k, "value": v} for k, v in by_floor.items()), key=lambda r: -r["value"]),
        "top_zones": [{"label": k, "value": v} for k, v in by_zone.most_common(8)],
        "dynamics": dynamics,
        "heat": heat,
        "staff_load": staff_load,
        "emergency": {
            "events": events.count(),
            "drills": events.filter(is_drill=True).count(),
            "real": events.filter(is_drill=False).count(),
            "safe": checkins.filter(status=SafetyCheckin.Status.SAFE).count(),
            "need_help": checkins.filter(status=SafetyCheckin.Status.NEED_HELP).count(),
        },
        "iot": {
            "devices": len(devices),
            "online": sum(1 for d in devices if d.is_online),
            "simulated": sum(1 for d in devices if d.is_simulated),
            "alerts": alerts.count(),
            "alarms": alerts.filter(level=DeviceAlert.Level.ALARM).count(),
            "by_kind": list(alerts.values("kind").annotate(n=Count("pk")).order_by("-n")),
        },
        "incidents": incidents,
    }
