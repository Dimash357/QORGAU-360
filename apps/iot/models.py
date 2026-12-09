"""IoT devices: sensors and SOS buttons registered to campus zones.

A sensor reading never switches emergency mode on and never declares an
earthquake or a fire: it raises an alert that a person reviews.
"""

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class DeviceKind(models.TextChoices):
    ESP32 = "esp32", _("ESP32 (многодатчиковый узел)")
    VIBRATION = "vibration", _("Датчик вибрации")
    SMOKE = "smoke", _("Датчик дыма")
    TEMPERATURE = "temperature", _("Датчик температуры")
    SOS = "sos", _("Кнопка SOS")


class Metric(models.TextChoices):
    VIBRATION = "vibration", _("Вибрация, g")
    SMOKE = "smoke", _("Дым, % затемнения/м")
    TEMPERATURE = "temperature", _("Температура, °C")
    BUTTON = "button", _("Кнопка SOS")


METRIC_UNITS = {Metric.VIBRATION: "g", Metric.SMOKE: "%/м", Metric.TEMPERATURE: "°C", Metric.BUTTON: ""}

# Which metrics each device kind may send.
KIND_METRICS = {
    DeviceKind.ESP32: {Metric.VIBRATION, Metric.SMOKE, Metric.TEMPERATURE, Metric.BUTTON},
    DeviceKind.VIBRATION: {Metric.VIBRATION},
    DeviceKind.SMOKE: {Metric.SMOKE},
    DeviceKind.TEMPERATURE: {Metric.TEMPERATURE},
    DeviceKind.SOS: {Metric.BUTTON},
}

# Default thresholds (warning, alarm). Configurable per device. They are starting
# values for a demo, not certified alarm settings.
DEFAULT_THRESHOLDS = {
    Metric.VIBRATION: (0.05, 0.15),
    Metric.SMOKE: (2.0, 4.0),
    Metric.TEMPERATURE: (45.0, 60.0),
    Metric.BUTTON: (1.0, 1.0),
}

# Readings that are physically impossible for the sensor are rejected.
METRIC_RANGES = {
    Metric.VIBRATION: (0.0, 20.0),
    Metric.SMOKE: (0.0, 100.0),
    Metric.TEMPERATURE: (-40.0, 150.0),
    Metric.BUTTON: (0.0, 1.0),
}


def hash_key(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class Device(models.Model):
    name = models.CharField(_("название"), max_length=80)
    kind = models.CharField(_("тип"), max_length=12, choices=DeviceKind.choices)
    zone = models.ForeignKey("campus.Zone", on_delete=models.PROTECT, related_name="devices", verbose_name=_("зона"))
    # Public part of the device key, sent in clear: "<key_id>.<secret>".
    key_id = models.CharField(max_length=12, unique=True, editable=False)
    key_hash = models.CharField(max_length=64, editable=False)
    is_active = models.BooleanField(_("включено"), default=True)
    is_simulated = models.BooleanField(
        _("симулятор"), default=False, help_text=_("Данные приходят из симулятора, а не от реального устройства.")
    )
    warn_threshold = models.FloatField(_("порог предупреждения"), null=True, blank=True)
    alarm_threshold = models.FloatField(_("порог тревоги"), null=True, blank=True)
    last_seen_at = models.DateTimeField(_("последняя связь"), null=True, blank=True)
    battery = models.PositiveSmallIntegerField(_("заряд, %"), null=True, blank=True)
    offline_alerted_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["zone__floor__number", "name"]
        verbose_name = _("устройство")
        verbose_name_plural = _("устройства")

    def __str__(self):
        return self.name

    def issue_key(self) -> str:
        """Create a new key. The full key is shown once and only its hash is stored."""
        self.key_id = self.key_id or secrets.token_hex(5)
        secret = secrets.token_urlsafe(24)
        self.key_hash = hash_key(secret)
        return f"{self.key_id}.{secret}"

    @property
    def metrics(self) -> list[str]:
        return [m for m in Metric.values if m in KIND_METRICS[self.kind]]

    @property
    def primary_metric(self) -> str:
        return {
            DeviceKind.ESP32: Metric.VIBRATION,
            DeviceKind.VIBRATION: Metric.VIBRATION,
            DeviceKind.SMOKE: Metric.SMOKE,
            DeviceKind.TEMPERATURE: Metric.TEMPERATURE,
            DeviceKind.SOS: Metric.BUTTON,
        }[self.kind]

    def thresholds(self, metric: str) -> tuple[float, float]:
        warn, alarm = DEFAULT_THRESHOLDS[metric]
        if metric == self.primary_metric:
            warn = self.warn_threshold if self.warn_threshold is not None else warn
            alarm = self.alarm_threshold if self.alarm_threshold is not None else alarm
        return warn, alarm

    @property
    def is_online(self) -> bool:
        if not self.last_seen_at:
            return False
        return timezone.now() - self.last_seen_at < timedelta(seconds=settings.IOT_OFFLINE_SECONDS)

    @property
    def state(self) -> str:
        if not self.is_active:
            return "disabled"
        if not self.is_online:
            return "offline"
        if self.alerts.filter(acknowledged_at__isnull=True, level=DeviceAlert.Level.ALARM).exists():
            return "alarm"
        if self.alerts.filter(acknowledged_at__isnull=True).exclude(kind=DeviceAlert.Kind.OFFLINE).exists():
            return "warning"
        return "ok"


class Reading(models.Model):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="readings")
    metric = models.CharField(max_length=12, choices=Metric.choices)
    value = models.FloatField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["device", "metric", "-created_at"])]


class DeviceAlert(models.Model):
    class Kind(models.TextChoices):
        THRESHOLD = "threshold", _("Превышен порог")
        SOS = "sos", _("Нажата кнопка SOS")
        OFFLINE = "offline", _("Нет связи")

    class Level(models.TextChoices):
        WARNING = "warning", _("Предупреждение")
        ALARM = "alarm", _("Тревога")

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="alerts")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    level = models.CharField(max_length=8, choices=Level.choices)
    metric = models.CharField(max_length=12, choices=Metric.choices, blank=True)
    value = models.FloatField(null=True, blank=True)
    text = models.CharField(max_length=200)
    incident = models.ForeignKey("incidents.Incident", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["acknowledged_at", "-created_at"])]
        verbose_name = _("событие датчика")
        verbose_name_plural = _("события датчиков")
