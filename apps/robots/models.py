"""Robot registry, manual control sessions and the command queue.

Missions live in apps.incidents (RobotMission). A physical robot is driven by a
bridge program (robot_bridge/) that runs next to it, polls the robot API and
translates commands into the vendor SDK. The platform never talks to the robot
directly."""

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
    # Manual control (teleoperation) through the bridge.
    model_name = models.CharField(_("модель"), max_length=60, blank=True, help_text=_("Например, Unitree Go2"))
    has_camera = models.BooleanField(_("есть камера"), default=True)
    has_speaker = models.BooleanField(_("есть динамик"), default=True)
    max_speed = models.FloatField(
        _("макс. скорость, м/с"), default=0.5, help_text=_("Предел скорости при ручном управлении; мост тоже его соблюдает.")
    )
    # Reported by the bridge.
    link_ok = models.BooleanField(default=False, editable=False)
    bridge_info = models.CharField(max_length=100, blank=True, editable=False)
    last_error = models.CharField(max_length=200, blank=True, editable=False)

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


class ControlSession(models.Model):
    """One operator drives a robot at a time. A session ends when released, taken
    over, or when the operator's page stops sending heartbeats."""

    robot = models.ForeignKey(Robot, on_delete=models.CASCADE, related_name="control_sessions")
    operator = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")
    incident = models.ForeignKey(
        "incidents.Incident", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=40, blank=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = _("сессия управления")
        verbose_name_plural = _("сессии управления")
        constraints = [
            models.UniqueConstraint(
                fields=["robot"], condition=models.Q(ended_at__isnull=True), name="one_open_control_session_per_robot"
            )
        ]


class RobotCommand(models.Model):
    """A discrete command for the bridge (stand up, emergency stop, play a clip...).
    Continuous movement is not queued: it lives in the cache with a short lifetime."""

    class Kind(models.TextChoices):
        ESTOP = "estop", _("Аварийная остановка")
        STOP = "stop", _("Стоп")
        STAND_UP = "stand_up", _("Встать")
        STAND_DOWN = "stand_down", _("Лечь")
        RECOVER = "recover", _("Подняться после падения")
        PLAY_CLIP = "play_clip", _("Объявление")

    robot = models.ForeignKey(Robot, on_delete=models.CASCADE, related_name="commands")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    payload = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    ok = models.BooleanField(null=True)
    error = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("команда робота")
        verbose_name_plural = _("команды робота")
        indexes = [models.Index(fields=["robot", "delivered_at"])]
