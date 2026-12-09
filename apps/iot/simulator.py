"""IoT simulator for demos and tests. It feeds the same intake code as real devices,
only for devices marked is_simulated, and never touches real ones."""

import random

from django.conf import settings

from . import services
from .models import KIND_METRICS, Device, DeviceKind, Metric

NORMAL = {
    Metric.VIBRATION: (0.004, 0.02),
    Metric.SMOKE: (0.0, 0.4),
    Metric.TEMPERATURE: (21.0, 25.0),
}

ANOMALY = {
    "vibration": (Metric.VIBRATION, 0.22),
    "smoke": (Metric.SMOKE, 6.5),
    "temperature": (Metric.TEMPERATURE, 63.0),
    "sos": (Metric.BUTTON, 1.0),
}


def normal_readings(device: Device, rng=random) -> list[tuple[str, float]]:
    return [
        (metric, round(rng.uniform(*NORMAL[metric]), 3))
        for metric in device.metrics
        if metric in NORMAL
    ]


def tick(rng=random) -> int:
    """Background job: one normal reading (or heartbeat) per simulated device. Demo mode only."""
    if not settings.DEMO_MODE:
        return 0
    count = 0
    for device in Device.objects.filter(is_simulated=True, is_active=True).select_related("zone"):
        readings = normal_readings(device, rng)
        if readings:
            services.ingest(device, readings, battery=device.battery or 100)
        else:
            services.mark_seen(device, device.battery or 100)
        count += 1
    return count


def trigger_anomaly(kind: str, device: Device | None = None) -> Device:
    """Send one abnormal reading from a simulated device (vibration, smoke, temperature, sos)."""
    metric, value = ANOMALY[kind]
    if device is None:
        kinds = [k for k in DeviceKind.values if metric in KIND_METRICS[k]]
        candidates = Device.objects.filter(is_simulated=True, is_active=True, kind__in=kinds)
        # Prefer the dedicated sensor over a multi-sensor ESP32 node.
        device = candidates.exclude(kind=DeviceKind.ESP32).order_by("pk").first() or candidates.order_by("pk").first()
    if device is None or not device.is_simulated:
        raise ValueError("no simulated device for this anomaly")
    services.ingest(device, [(metric, value)])
    return device
