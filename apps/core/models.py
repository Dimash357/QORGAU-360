from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class AuditLog(models.Model):
    """Security-relevant actions. Rows are never edited or deleted from the UI."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_("пользователь")
    )
    action = models.CharField(_("действие"), max_length=48, db_index=True)
    target = models.CharField(_("объект"), max_length=80, blank=True)
    details = models.CharField(_("подробности"), max_length=300, blank=True)
    ip_address = models.GenericIPAddressField(_("IP-адрес"), null=True, blank=True)
    created_at = models.DateTimeField(_("время"), auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("запись журнала аудита")
        verbose_name_plural = _("журнал аудита")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.target}"
