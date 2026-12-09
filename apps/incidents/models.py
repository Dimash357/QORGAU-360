import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Role


class Category(models.TextChoices):
    MEDICAL = "medical", _("Медицинская помощь")
    SECURITY = "security", _("Угроза безопасности")
    FIRE = "fire", _("Пожар или задымление")
    EARTHQUAKE = "earthquake", _("Землетрясение")
    BULLYING = "bullying", _("Буллинг или домогательства")
    OTHER = "other", _("Другая проблема")


class Priority(models.TextChoices):
    CRITICAL = "critical", _("Критический")
    HIGH = "high", _("Высокий")
    NORMAL = "normal", _("Обычный")


PRIORITY_ORDER = {Priority.CRITICAL: 0, Priority.HIGH: 1, Priority.NORMAL: 2}

DEFAULT_PRIORITY = {
    Category.MEDICAL: Priority.HIGH,
    Category.SECURITY: Priority.CRITICAL,
    Category.FIRE: Priority.CRITICAL,
    Category.EARTHQUAKE: Priority.CRITICAL,
    Category.BULLYING: Priority.HIGH,
    Category.OTHER: Priority.NORMAL,
}

# Which responder team handles a category.
RESPONSIBLE_ROLE = {
    Category.MEDICAL: Role.MEDICAL,
    Category.SECURITY: Role.SECURITY,
    Category.FIRE: Role.SECURITY,
    Category.EARTHQUAKE: Role.SECURITY,
    Category.BULLYING: Role.SECURITY,
    Category.OTHER: Role.SECURITY,
}

CATEGORY_ICONS = {
    Category.MEDICAL: "heart-pulse",
    Category.SECURITY: "shield-alert",
    Category.FIRE: "flame",
    Category.EARTHQUAKE: "activity",
    Category.BULLYING: "user-round-x",
    Category.OTHER: "circle-help",
}


class Status(models.TextChoices):
    NEW = "new", _("Новое")
    ACCEPTED = "accepted", _("Принято")
    EN_ROUTE = "en_route", _("В пути")
    RESOLVED = "resolved", _("Завершено")
    CANCELLED = "cancelled", _("Закрыто без выезда")


# Wording shown to the person who reported the incident.
REPORTER_STATUS_LABELS = {
    Status.NEW: _("Обращение отправлено"),
    Status.ACCEPTED: _("Обращение принято"),
    Status.EN_ROUTE: _("Помощь организуется"),
    Status.RESOLVED: _("Обращение завершено"),
    Status.CANCELLED: _("Обращение закрыто"),
}

ACTIVE_STATUSES = (Status.NEW, Status.ACCEPTED, Status.EN_ROUTE)
CLOSED_STATUSES = (Status.RESOLVED, Status.CANCELLED)


def generate_incident_code() -> str:
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "Q-" + "".join(secrets.choice(alphabet) for _ in range(6))


def hash_tracking_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Incident(models.Model):
    class Source(models.TextChoices):
        QR = "qr", _("QR-код")
        WEB = "web", _("Веб-форма")
        CHECKIN = "checkin", _("Отметка в режиме ЧС")
        SENSOR = "sensor", _("Датчик IoT")

    code = models.CharField(_("номер"), max_length=12, unique=True, default=generate_incident_code, editable=False)
    tracking_token_hash = models.CharField(max_length=64, unique=True, editable=False)
    submission_key = models.UUIDField(unique=True, null=True, blank=True, editable=False)

    category = models.CharField(_("категория"), max_length=16, choices=Category.choices)
    priority = models.CharField(_("приоритет"), max_length=10, choices=Priority.choices)
    status = models.CharField(_("статус"), max_length=12, choices=Status.choices, default=Status.NEW)
    ai_priority = models.CharField(_("оценка ИИ"), max_length=10, choices=Priority.choices, blank=True, editable=False)
    ai_reason = models.CharField(max_length=200, blank=True, editable=False)
    # Suggestions for the dispatcher (rules or local model): category, service, summary, reasons.
    ai_analysis = models.JSONField(default=dict, blank=True, editable=False)
    source = models.CharField(_("источник"), max_length=10, choices=Source.choices, default=Source.QR)

    zone = models.ForeignKey(
        "campus.Zone", on_delete=models.SET_NULL, null=True, blank=True, related_name="incidents", verbose_name=_("зона")
    )
    qr_code = models.ForeignKey("campus.QRCode", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    location_confirmed = models.BooleanField(_("зона подтверждена заявителем"), default=False)
    location_note = models.CharField(_("уточнение места"), max_length=200, blank=True)
    description = models.TextField(_("описание"), max_length=1000, blank=True)
    contact_phone = models.CharField(_("телефон для связи"), max_length=20, blank=True)

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reported_incidents"
    )
    # Snapshot of the account's name at the time of the report; never typed by the reporter.
    reporter_name = models.CharField(_("фамилия и имя заявителя"), max_length=310, blank=True, editable=False)
    police_requested_at = models.DateTimeField(_("передано участковому"), null=True, blank=True)
    police_ack_at = models.DateTimeField(_("участковый подтвердил"), null=True, blank=True)
    police_escalated_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Set once by the background worker when a new incident was not accepted in time.
    overdue_escalated_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Reported without an account: identity is not confirmed, the dispatcher checks it first.
    is_guest = models.BooleanField(_("гость без входа"), default=False, editable=False)
    # A possible repeat of an earlier active report (same place, category and time window).
    related_to = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="related_reports",
        verbose_name=_("возможный повтор обращения"),
    )
    police_officer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_incidents",
        verbose_name=_("ответственный"),
    )
    emergency_event = models.ForeignKey(
        "emergency.EmergencyEvent", on_delete=models.SET_NULL, null=True, blank=True, related_name="incidents"
    )

    created_at = models.DateTimeField(_("поступило"), default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    accepted_at = models.DateTimeField(_("принято"), null=True, blank=True)
    en_route_at = models.DateTimeField(_("помощь в пути"), null=True, blank=True)
    closed_at = models.DateTimeField(_("закрыто"), null=True, blank=True)
    is_demo = models.BooleanField(_("демонстрационные данные"), default=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["zone", "category", "status"]),
        ]
        verbose_name = _("обращение")
        verbose_name_plural = _("обращения")

    def __str__(self):
        return f"{self.code} · {self.get_category_display()}"

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def responsible_role(self) -> str:
        return RESPONSIBLE_ROLE[self.category]

    @property
    def icon(self) -> str:
        return CATEGORY_ICONS[self.category]

    @property
    def reporter_status_label(self) -> str:
        return REPORTER_STATUS_LABELS[self.status]

    @property
    def location_label(self) -> str:
        if self.zone_id:
            return self.zone.full_location
        return self.location_note or str(_("Место не указано"))

    @property
    def is_overdue(self) -> bool:
        """New incident not accepted within the agreed reaction time."""
        if self.status != Status.NEW:
            return False
        elapsed = (timezone.now() - self.created_at).total_seconds()
        return elapsed > settings.ACCEPT_DEADLINE_SECONDS


class IncidentEvent(models.Model):
    """Append-only processing history of an incident."""

    class Kind(models.TextChoices):
        CREATED = "created", _("Создано")
        STATUS = "status", _("Смена статуса")
        ASSIGNED = "assigned", _("Назначение")
        PRIORITY = "priority", _("Смена приоритета")
        COMMENT = "comment", _("Комментарий")
        POLICE = "police", _("Участковый")
        ROBOT = "robot", _("Робот")
        ESCALATED = "escalated", _("Эскалация")

    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    from_status = models.CharField(max_length=12, choices=Status.choices, blank=True)
    to_status = models.CharField(max_length=12, choices=Status.choices, blank=True)
    text = models.TextField(max_length=1000, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = _("событие обращения")
        verbose_name_plural = _("история обращений")

    def __str__(self):
        return f"{self.incident.code}: {self.get_kind_display()}"


class RobotMission(models.Model):
    """A robot sent to an incident. Movement is simulated until real hardware is connected."""

    incident = models.ForeignKey(Incident, on_delete=models.CASCADE, related_name="robot_missions")
    robot = models.ForeignKey(
        "robots.Robot", on_delete=models.SET_NULL, null=True, blank=True, related_name="missions"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    stopped_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def status_label(self) -> str:
        if self.stopped_at:
            return str(_("Отозван"))
        if (timezone.now() - self.created_at).total_seconds() < settings.ROBOT_SIM_TRAVEL_SECONDS:
            return str(_("Выехал"))
        return str(_("На месте"))
