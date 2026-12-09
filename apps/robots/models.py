"""Robot registry. Missions live in apps.incidents (RobotMission); movement is simulated
until a physical robot reports its own state through the robot API."""

import secrets

from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.iot.models import hash_key


class Robot(models.Model):
    name = models.CharField(_("название"), max_length=60)
    code = models.SlugField(_("код"), max_length=20, unique=True)
    is_simulated = models.BooleanField(_("симулятор"), default=True)
    is_active = models.BooleanField(_("в работе"), default=True)
    base_zone = models.ForeignKey(
        "campus.Zone", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("база")
    )
    battery = models.PositiveSmallIntegerField(_("заряд, %"), default=100)
    last_seen_at = models.DateTimeField(_("последняя связь"), null=True, blank=True)
    # Set when a mission ends; the robot is "returning to base" for the travel time.
    returning_since = models.DateTimeField(null=True, blank=True, editable=False)
    returning_from = models.ForeignKey(
        "campus.Zone", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", editable=False
    )
    # Physical robots only: status reported by the robot itself.
    reported_status = models.CharField(max_length=20, blank=True, editable=False)
    key_id = models.CharField(max_length=12, unique=True, null=True, blank=True, editable=False)
    key_hash = models.CharField(max_length=64, blank=True, editable=False)

    class Meta:
        ordering = ["code"]
        verbose_name = _("робот")
        verbose_name_plural = _("роботы")

    def __str__(self):
        return self.name

    def issue_key(self) -> str:
        self.key_id = self.key_id or secrets.token_hex(5)
        secret = secrets.token_urlsafe(24)
        self.key_hash = hash_key(secret)
        return f"{self.key_id}.{secret}"
