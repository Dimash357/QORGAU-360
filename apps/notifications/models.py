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

    incident = models.ForeignKey("incidents.Incident", on_delete=models.CASCADE, related_name="notifications")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.TELEGRAM)
    status = models.CharField(_("статус"), max_length=10, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(_("ошибка"), max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("уведомление")
        verbose_name_plural = _("уведомления")

    def __str__(self):
        return f"{self.incident.code} → {self.recipient} ({self.get_status_display()})"
