from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class EmergencyEventQuerySet(models.QuerySet):
    def active(self):
        return self.filter(ended_at__isnull=True)


class EmergencyEvent(models.Model):
    """Campus-wide emergency mode, switched on manually by a coordinator."""

    class Kind(models.TextChoices):
        EARTHQUAKE = "earthquake", _("Землетрясение")
        FIRE = "fire", _("Пожар")
        OTHER = "other", _("Другая ЧС")

    kind = models.CharField(_("тип"), max_length=16, choices=Kind.choices, default=Kind.EARTHQUAKE)
    is_drill = models.BooleanField(_("учебная тревога"), default=False)
    note = models.CharField(_("сообщение для студентов"), max_length=300, blank=True)
    started_at = models.DateTimeField(_("начало"), default=timezone.now)
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+", verbose_name=_("включил")
    )
    ended_at = models.DateTimeField(_("окончание"), null=True, blank=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    conclusion = models.TextField(_("итог"), max_length=1000, blank=True)
    is_demo = models.BooleanField(_("демонстрационные данные"), default=False)

    objects = EmergencyEventQuerySet.as_manager()

    class Meta:
        ordering = ["-started_at"]
        verbose_name = _("режим ЧС")
        verbose_name_plural = _("режимы ЧС")

    def __str__(self):
        prefix = _("Учения") if self.is_drill else self.get_kind_display()
        return f"{prefix} · {timezone.localtime(self.started_at):%d.%m.%Y %H:%M}"

    @property
    def is_active(self) -> bool:
        return self.ended_at is None

    @property
    def title(self) -> str:
        """Always says whether this is a drill, so a drill is never mistaken for a real event."""
        if self.is_drill:
            return _("Учебная тревога: %(kind)s") % {"kind": self.get_kind_display().lower()}
        return _("Режим ЧС: %(kind)s") % {"kind": self.get_kind_display().lower()}

    @property
    def duration(self):
        return (self.ended_at or timezone.now()) - self.started_at


class EmergencyLogEntry(models.Model):
    """Append-only timeline of an emergency event, for the final report."""

    event = models.ForeignKey(EmergencyEvent, on_delete=models.CASCADE, related_name="log")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    text = models.CharField(max_length=300)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = _("запись журнала ЧС")
        verbose_name_plural = _("журнал ЧС")


class SafetyCheckin(models.Model):
    class Status(models.TextChoices):
        SAFE = "safe", _("В безопасности")
        NEED_HELP = "need_help", _("Нужна помощь")

    event = models.ForeignKey(EmergencyEvent, on_delete=models.CASCADE, related_name="checkins")
    zone = models.ForeignKey("campus.Zone", on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_("зона"))
    status = models.CharField(_("статус"), max_length=10, choices=Status.choices)
    # Hash of a random per-device token, used only to avoid double counting.
    device_hash = models.CharField(max_length=64)
    incident = models.ForeignKey("incidents.Incident", on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        unique_together = [("event", "device_hash")]
        verbose_name = _("отметка безопасности")
        verbose_name_plural = _("отметки безопасности")


class BlockedPassage(models.Model):
    """A passage confirmed by staff as impassable during an emergency."""

    event = models.ForeignKey(EmergencyEvent, on_delete=models.CASCADE, related_name="blocked_passages")
    zone = models.ForeignKey("campus.Zone", on_delete=models.CASCADE, verbose_name=_("зона"))
    note = models.CharField(_("комментарий"), max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("event", "zone")]
        verbose_name = _("недоступный проход")
        verbose_name_plural = _("недоступные проходы")

    def __str__(self):
        return str(self.zone)
