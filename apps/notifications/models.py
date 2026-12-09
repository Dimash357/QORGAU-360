from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Notification(models.Model):
    class Channel(models.TextChoices):
        TELEGRAM = "telegram", "Telegram"

    class Status(models.TextChoices):
        PENDING = "pending", _("В очереди")
        SENT = "sent", _("Отправлено")
        FAILED = "failed", _("Ошибка")
        SKIPPED = "skipped", _("Не настроено")

    incident = models.ForeignKey(
        "incidents.Incident", on_delete=models.CASCADE, related_name="notifications", null=True, blank=True
    )
    emergency_event = models.ForeignKey(
        "emergency.EmergencyEvent", on_delete=models.CASCADE, related_name="notifications", null=True, blank=True
    )
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.TELEGRAM)
    status = models.CharField(_("статус"), max_length=10, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(_("ошибка"), max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # Kept so that a failed delivery can be retried by the background worker.
    # Operational data only, never descriptions or phone numbers.
    text = models.TextField(blank=True, editable=False)
    attempts = models.PositiveSmallIntegerField(_("попыток"), default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("уведомление")
        verbose_name_plural = _("уведомления")

    def __str__(self):
        subject = self.incident.code if self.incident_id else str(self.emergency_event or "")
        return f"{subject} → {self.recipient} ({self.get_status_display()})"
