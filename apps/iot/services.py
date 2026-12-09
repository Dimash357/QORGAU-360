"""Telemetry intake and alert rules for IoT devices."""

import hmac
import math
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.audit import log_action
from apps.incidents.models import Category, Incident

from .models import KIND_METRICS, METRIC_RANGES, Device, DeviceAlert, DeviceKind, Metric, Reading, hash_key

MAX_READINGS_PER_REQUEST = 20


class TelemetryError(Exception):
    """Invalid request from a device; the message is safe to return to it."""


def authenticate(header: str) -> Device | None:
    """Device key from "Authorization: Device <key_id>.<secret>"."""
    scheme, _sep, token = (header or "").partition(" ")
    if scheme != "Device" or "." not in token or len(token) > 100:
        return None
    key_id, secret = token.split(".", 1)
    device = Device.objects.select_related("zone__floor__building").filter(key_id=key_id, is_active=True).first()
    if device is None or not device.key_hash:
        hash_key(secret)  # keep timing similar for unknown keys
        return None
    if not hmac.compare_digest(device.key_hash, hash_key(secret)):
        return None
    return device


def parse_readings(device: Device, payload) -> list[tuple[str, float]]:
    if not isinstance(payload, dict):
        raise TelemetryError("payload must be a JSON object")
    raw = payload.get("readings", [])
    if not isinstance(raw, list) or len(raw) > MAX_READINGS_PER_REQUEST:
        raise TelemetryError(f"readings must be a list of at most {MAX_READINGS_PER_REQUEST} items")
    allowed = KIND_METRICS[device.kind]
    readings = []
    for item in raw:
        if not isinstance(item, dict):
            raise TelemetryError("each reading must be an object")
        metric = item.get("metric")
        value = item.get("value")
        if metric not in allowed:
            raise TelemetryError(f"metric not allowed for this device: {str(metric)[:20]}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise TelemetryError("value must be a finite number")
        low, high = METRIC_RANGES[metric]
        if not low <= value <= high:
            raise TelemetryError(f"value out of range for {metric}")
        readings.append((metric, float(value)))
    return readings


def parse_battery(payload) -> int | None:
    battery = payload.get("battery") if isinstance(payload, dict) else None
    if battery is None:
        return None
    if isinstance(battery, bool) or not isinstance(battery, (int, float)) or not 0 <= battery <= 100:
        raise TelemetryError("battery must be 0..100")
    return int(battery)


def mark_seen(device: Device, battery: int | None = None) -> None:
    now = timezone.now()
    fields = {"last_seen_at": now, "offline_alerted_at": None}
    if battery is not None:
        fields["battery"] = battery
    Device.objects.filter(pk=device.pk).update(**fields)
    for name, value in fields.items():
        setattr(device, name, value)
    # Connection restored: close the open "no connection" alert.
    device.alerts.filter(kind=DeviceAlert.Kind.OFFLINE, acknowledged_at__isnull=True).update(acknowledged_at=now)


@transaction.atomic
def ingest(device: Device, readings: list[tuple[str, float]], battery: int | None = None) -> list[DeviceAlert]:
    now = timezone.now()
    mark_seen(device, battery)
    Reading.objects.bulk_create(Reading(device=device, metric=m, value=v, created_at=now) for m, v in readings)
    alerts = []
    for metric, value in readings:
        alert = evaluate(device, metric, value)
        if alert:
            alerts.append(alert)
    return alerts


ALERT_TEXT = {
    Metric.VIBRATION: _("Аномальная вибрация. Проверьте на месте. Это не объявление землетрясения: режим ЧС включает только диспетчер."),
    Metric.SMOKE: _("Сработал датчик дыма. Нужна проверка на месте."),
    Metric.TEMPERATURE: _("Высокая температура. Нужна проверка на месте."),
}


def evaluate(device: Device, metric: str, value: float) -> DeviceAlert | None:
    """Turn a reading into an alert for people to review. One open alert per device and metric."""
    warn, alarm = device.thresholds(metric)
    if metric == Metric.BUTTON:
        if value < 1:
            return None
        level, kind = DeviceAlert.Level.ALARM, DeviceAlert.Kind.SOS
        text = _("Нажата кнопка SOS")
    elif value >= alarm:
        level, kind, text = DeviceAlert.Level.ALARM, DeviceAlert.Kind.THRESHOLD, ALERT_TEXT[metric]
    elif value >= warn:
        level, kind, text = DeviceAlert.Level.WARNING, DeviceAlert.Kind.THRESHOLD, ALERT_TEXT[metric]
    else:
        return None

    open_alert = (
        DeviceAlert.objects.select_for_update()
        .filter(device=device, metric=metric, acknowledged_at__isnull=True)
        .exclude(kind=DeviceAlert.Kind.OFFLINE)
        .first()
    )
    if open_alert is not None:
        if open_alert.level == DeviceAlert.Level.WARNING and level == DeviceAlert.Level.ALARM:
            open_alert.level = level
            open_alert.value = value
            open_alert.save(update_fields=["level", "value"])
            _after_alarm(open_alert)
            return open_alert
        if value > (open_alert.value or 0):
            DeviceAlert.objects.filter(pk=open_alert.pk).update(value=value)
        return None

    alert = DeviceAlert.objects.create(device=device, kind=kind, level=level, metric=metric, value=value, text=text)
    log_action("iot.alert", target=f"device:{device.pk}", details=f"{metric}={value} {level}")
    if level == DeviceAlert.Level.ALARM:
        _after_alarm(alert)
    return alert


def _after_alarm(alert: DeviceAlert) -> None:
    """Smoke and SOS open an incident for the dispatcher; vibration and heat only alert."""
    from apps.incidents.services import create_incident
    from apps.notifications.services import notify_device_alert

    device = alert.device
    category = {Metric.SMOKE: Category.FIRE, Metric.BUTTON: Category.SECURITY}.get(alert.metric)
    if category and alert.incident_id is None:
        prefix = _("[Симуляция] ") if device.is_simulated else ""
        alert.incident = create_incident(
            category=category,
            zone=device.zone,
            location_confirmed=True,
            description=prefix + _("Сигнал устройства «%(name)s»: %(text)s") % {"name": device.name, "text": alert.text},
            source=Incident.Source.SENSOR,
        ).incident
        if device.is_simulated:
            Incident.objects.filter(pk=alert.incident.pk).update(is_demo=True)
        alert.save(update_fields=["incident"])
    else:
        transaction.on_commit(lambda: notify_device_alert(alert.pk))


def acknowledge(alert: DeviceAlert, actor, request=None) -> None:
    updated = DeviceAlert.objects.filter(pk=alert.pk, acknowledged_at__isnull=True).update(
        acknowledged_at=timezone.now(), acknowledged_by=actor
    )
    if updated:
        log_action("iot.alert_ack", request=request, actor=actor, target=f"alert:{alert.pk}")


def detect_offline_devices() -> int:
    """Background job: one "no connection" alert per outage."""
    cutoff = timezone.now() - timedelta(seconds=settings.IOT_OFFLINE_SECONDS)
    stale = Device.objects.filter(is_active=True, offline_alerted_at__isnull=True, last_seen_at__lt=cutoff)
    count = 0
    for device in stale:
        claimed = Device.objects.filter(pk=device.pk, offline_alerted_at__isnull=True, last_seen_at__lt=cutoff).update(
            offline_alerted_at=timezone.now()
        )
        if claimed:
            DeviceAlert.objects.create(
                device=device, kind=DeviceAlert.Kind.OFFLINE, level=DeviceAlert.Level.WARNING,
                text=_("Устройство не выходит на связь"),
            )
            count += 1
    return count


def open_alerts():
    return DeviceAlert.objects.filter(acknowledged_at__isnull=True).select_related("device__zone__floor", "incident")


def floor_devices(floor) -> list[Device]:
    return list(Device.objects.filter(zone__floor=floor, is_active=True).select_related("zone"))


def series(device: Device, metric: str, hours: int = 6, limit: int = 300) -> list[tuple]:
    since = timezone.now() - timedelta(hours=hours)
    rows = list(
        device.readings.filter(metric=metric, created_at__gte=since)
        .order_by("-created_at")
        .values_list("created_at", "value")[:limit]
    )
    rows.reverse()
    return rows


def is_sos_kind(device: Device) -> bool:
    return device.kind == DeviceKind.SOS
