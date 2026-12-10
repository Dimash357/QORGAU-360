"""Incident business logic. Views call these functions; they never change incidents directly."""

import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Case, F, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import RESPONDER_ROLES, Role
from apps.core.audit import log_action

from . import ai, policies
from .models import (
    ACTIVE_STATUSES,
    DEFAULT_PRIORITY,
    Incident,
    Category,
    IncidentEvent,
    Priority,
    RobotMission,
    Status,
    hash_tracking_token,
)

# Allowed status transitions. Closed incidents are final.
TRANSITIONS = {
    Status.NEW: {Status.ACCEPTED, Status.CANCELLED},
    Status.ACCEPTED: {Status.EN_ROUTE, Status.RESOLVED, Status.CANCELLED},
    Status.EN_ROUTE: {Status.RESOLVED},
    Status.RESOLVED: set(),
    Status.CANCELLED: set(),
}

STATUS_TIMESTAMP = {
    Status.ACCEPTED: "accepted_at",
    Status.EN_ROUTE: "en_route_at",
    Status.RESOLVED: "closed_at",
    Status.CANCELLED: "closed_at",
}


class WorkflowError(Exception):
    """An action that is not allowed for this incident or user."""


@dataclass
class CreatedIncident:
    incident: Incident
    tracking_token: str


def create_incident(
    *,
    category: str,
    zone=None,
    qr_code=None,
    location_confirmed: bool = False,
    location_note: str = "",
    description: str = "",
    contact_phone: str = "",
    reporter=None,
    source: str = Incident.Source.QR,
    emergency_event=None,
    submission_key=None,
    tracking_token: str | None = None,
    is_guest: bool = False,
    request=None,
) -> CreatedIncident:
    tracking_token = tracking_token or secrets.token_urlsafe(24)
    if reporter is not None and not reporter.is_authenticated:
        reporter = None
    incident = Incident(
        category=category,
        priority=DEFAULT_PRIORITY[category],
        zone=zone,
        qr_code=qr_code,
        location_confirmed=location_confirmed,
        location_note=location_note,
        description=description,
        contact_phone=contact_phone,
        reporter=reporter,
        reporter_name=f"{reporter.last_name} {reporter.first_name}".strip() if reporter else "",
        source=source,
        emergency_event=emergency_event,
        submission_key=submission_key,
        tracking_token_hash=hash_tracking_token(tracking_token),
        is_guest=is_guest and reporter is None,
        related_to=find_related(category, zone, qr_code),
    )
    for _attempt in range(3):  # retry on the rare incident code collision
        try:
            with transaction.atomic():
                incident.save()
                IncidentEvent.objects.create(
                    incident=incident, kind=IncidentEvent.Kind.CREATED, to_status=Status.NEW, created_at=incident.created_at
                )
            break
        except IntegrityError:
            if submission_key and Incident.objects.filter(submission_key=submission_key).exists():
                raise
            incident.pk = None
            incident.code = Incident._meta.get_field("code").default()
    else:
        raise IntegrityError("Could not allocate a unique incident code")

    log_action("incident.created", request=request, target=incident.code, details=f"category={category}")

    from apps.notifications.services import notify_new_incident

    ai.apply_rules(incident)
    transaction.on_commit(lambda: notify_new_incident(incident.pk))
    ai.schedule(incident)
    return CreatedIncident(incident=incident, tracking_token=tracking_token)


def find_related(category: str, zone=None, qr_code=None):
    """An earlier active report of the same kind from the same place, if any.

    Repeats are only marked for the dispatcher: they are never rejected or merged,
    because a second report may be the one with the important detail."""
    place = zone or (qr_code.zone if qr_code is not None else None)
    if place is None:
        return None
    since = timezone.now() - timedelta(seconds=settings.RELATED_WINDOW_SECONDS)
    return (
        Incident.objects.filter(status__in=ACTIVE_STATUSES, category=category, zone=place, created_at__gte=since)
        .order_by("created_at")
        .first()
    )


def allowed_transitions(user, incident: Incident) -> list[str]:
    if not policies.can_work_on(user, incident):
        return []
    options = TRANSITIONS[incident.status]
    if not policies.can_manage(user, incident):
        options = options - {Status.CANCELLED}
    return [status for status in Status.values if status in options]


@transaction.atomic
def change_status(incident: Incident, new_status: str, actor, comment: str = "", request=None) -> Incident:
    incident = Incident.objects.select_for_update().get(pk=incident.pk)
    if new_status not in Status.values:
        raise WorkflowError(_("Неизвестный статус."))
    if new_status not in allowed_transitions(actor, incident):
        raise WorkflowError(
            _("Нельзя перевести обращение из статуса «%(from)s» в «%(to)s».")
            % {"from": incident.get_status_display(), "to": Status(new_status).label}
        )
    if new_status == Status.CANCELLED and not comment.strip():
        raise WorkflowError(_("Укажите причину закрытия без выезда."))

    previous = incident.status
    now = timezone.now()
    updates = {"status": new_status, STATUS_TIMESTAMP[new_status]: now, "updated_at": now}
    if new_status == Status.ACCEPTED:
        # Keep an assignee chosen by the dispatcher, otherwise the person accepting takes it.
        updates["assigned_to"] = Coalesce(F("assigned_to"), Value(actor.pk))
    # Conditional update: of two people pressing "Принять" at once only one succeeds,
    # also on databases without row locks (SQLite).
    claimed = Incident.objects.filter(pk=incident.pk, status=previous).update(**updates)
    if not claimed:
        raise WorkflowError(_("Обращение уже обработал другой сотрудник. Обновите страницу."))
    incident.refresh_from_db()
    if not incident.is_active:
        from apps.robots.services import release

        release(incident, actor)

    IncidentEvent.objects.create(
        incident=incident,
        actor=actor,
        kind=IncidentEvent.Kind.STATUS,
        from_status=previous,
        to_status=new_status,
        text=comment.strip(),
        created_at=now,
    )
    log_action("incident.status", request=request, actor=actor, target=incident.code, details=f"{previous}->{new_status}")
    return incident


def assignable_staff(incident: Incident):
    """Responders who can take the incident; the responsible team is listed first."""
    User = get_user_model()
    return (
        User.objects.filter(is_active=True, role__in=RESPONDER_ROLES)
        .annotate(is_team=Case(When(role=incident.responsible_role, then=0), default=1))
        .order_by("is_team", "-on_duty", "last_name", "first_name")
    )


@transaction.atomic
def assign(incident: Incident, assignee, actor, request=None) -> Incident:
    incident = Incident.objects.select_for_update().get(pk=incident.pk)
    if not policies.can_manage(actor, incident):
        raise WorkflowError(_("Назначать ответственных может только диспетчер."))
    if not incident.is_active:
        raise WorkflowError(_("Обращение уже закрыто."))
    if not assignable_staff(incident).filter(pk=assignee.pk).exists():
        raise WorkflowError(_("Назначить можно только активного сотрудника охраны или медперсонала."))
    if incident.assigned_to_id == assignee.pk:
        return incident

    incident.assigned_to = assignee
    incident.save(update_fields=["assigned_to", "updated_at"])
    IncidentEvent.objects.create(
        incident=incident, actor=actor, kind=IncidentEvent.Kind.ASSIGNED, text=str(assignee)
    )
    log_action("incident.assigned", request=request, actor=actor, target=incident.code, details=f"assignee={assignee.pk}")

    from apps.notifications.services import notify_assignment

    transaction.on_commit(lambda: notify_assignment(incident.pk, assignee.pk))
    return incident


@transaction.atomic
def set_priority(incident: Incident, priority: str, actor, request=None) -> Incident:
    incident = Incident.objects.select_for_update().get(pk=incident.pk)
    if not policies.can_manage(actor, incident):
        raise WorkflowError(_("Менять приоритет может только диспетчер."))
    if priority not in Priority.values:
        raise WorkflowError(_("Неизвестный приоритет."))
    if priority == incident.priority:
        return incident
    previous = incident.get_priority_display()
    incident.priority = priority
    incident.save(update_fields=["priority", "updated_at"])
    IncidentEvent.objects.create(
        incident=incident,
        actor=actor,
        kind=IncidentEvent.Kind.PRIORITY,
        text=f"{previous} → {incident.get_priority_display()}",
    )
    log_action("incident.priority", request=request, actor=actor, target=incident.code, details=priority)
    return incident


def add_comment(incident: Incident, text: str, actor, request=None) -> IncidentEvent:
    if not policies.can_work_on(actor, incident):
        raise WorkflowError(_("У вас нет доступа к этому обращению."))
    text = text.strip()
    if not text:
        raise WorkflowError(_("Комментарий пустой."))
    event = IncidentEvent.objects.create(incident=incident, actor=actor, kind=IncidentEvent.Kind.COMMENT, text=text[:1000])
    log_action("incident.comment", request=request, actor=actor, target=incident.code)
    return event


def find_by_tracking_token(token: str):
    if not token or len(token) > 64:
        return None
    return (
        Incident.objects.select_related("zone__floor__building", "assigned_to")
        .filter(tracking_token_hash=hash_tracking_token(token))
        .first()
    )


def police_on_duty():
    return get_user_model().objects.filter(is_active=True, on_duty=True, role=Role.POLICE)


@transaction.atomic
def hand_to_police(incident: Incident, actor, request=None) -> Incident:
    incident = Incident.objects.select_for_update().get(pk=incident.pk)
    if not policies.can_manage(actor, incident):
        raise WorkflowError(_("Передать участковому может только диспетчер."))
    if not incident.is_active:
        raise WorkflowError(_("Обращение уже закрыто."))
    if incident.police_requested_at:
        return incident
    if not police_on_duty().exists():
        raise WorkflowError(_("Участковый не на смене. Позвоните 102."))
    incident.police_requested_at = timezone.now()
    incident.save(update_fields=["police_requested_at", "updated_at"])
    IncidentEvent.objects.create(incident=incident, actor=actor, kind=IncidentEvent.Kind.POLICE, text=_("Передано участковому"))
    log_action("incident.police_requested", request=request, actor=actor, target=incident.code)

    from apps.notifications.services import notify_police

    transaction.on_commit(lambda: notify_police(incident.pk))
    return incident


@transaction.atomic
def acknowledge_police(incident: Incident, actor, request=None) -> Incident:
    incident = Incident.objects.select_for_update().get(pk=incident.pk)
    if actor.role != Role.POLICE or not incident.police_requested_at:
        raise WorkflowError(_("Подтвердить может только участковый."))
    if not incident.is_active or incident.police_ack_at:
        return incident
    incident.police_ack_at = timezone.now()
    incident.police_officer = actor
    incident.save(update_fields=["police_ack_at", "police_officer", "updated_at"])
    IncidentEvent.objects.create(incident=incident, actor=actor, kind=IncidentEvent.Kind.POLICE, text=_("Участковый принял"))
    log_action("incident.police_ack", request=request, actor=actor, target=incident.code)
    return incident


def robot_block_reason(incident: Incident) -> str:
    """Why a robot may not be sent; empty when it may."""
    from apps.emergency.services import active_event

    if not incident.is_active:
        return _("Обращение уже закрыто.")
    if incident.category in (Category.FIRE, Category.EARTHQUAKE) or active_event():
        return _("При пожаре, землетрясении и режиме ЧС робота не отправляют.")
    if not incident.zone_id:
        return _("Не указана зона.")
    if incident.robot_missions.filter(stopped_at__isnull=True).exists():
        return _("Робот уже занят на другом вызове или на этом.")
    from apps.robots.services import block_reason

    return block_reason()


@transaction.atomic
def send_robot(incident: Incident, actor, request=None) -> RobotMission:
    incident = Incident.objects.select_for_update().get(pk=incident.pk)
    if not policies.can_manage(actor, incident):
        raise WorkflowError(_("Отправить робота может только диспетчер."))
    reason = robot_block_reason(incident)
    if reason:
        raise WorkflowError(reason)
    from apps.robots.models import Robot
    from apps.robots.services import available_robot

    robot = available_robot()
    # Lock the robot row and re-check, so two dispatchers cannot send the same robot.
    robot = Robot.objects.select_for_update().get(pk=robot.pk)
    if robot.missions.filter(stopped_at__isnull=True).exists():
        raise WorkflowError(_("Робот уже занят на другом вызове или на этом."))
    mission = RobotMission.objects.create(incident=incident, created_by=actor, robot=robot)
    Robot.objects.filter(pk=robot.pk).update(returning_since=None, returning_from=None)
    text = _("Робот отправлен (симулятор)") if robot.is_simulated else _("Отправлен робот «%(name)s»") % {"name": robot.name}
    IncidentEvent.objects.create(incident=incident, actor=actor, kind=IncidentEvent.Kind.ROBOT, text=text)
    log_action("robot.sent", request=request, actor=actor, target=incident.code)
    return mission


@transaction.atomic
def stop_robot(incident: Incident, actor, request=None) -> None:
    if not policies.can_manage(actor, incident):
        raise WorkflowError(_("Отозвать робота может только диспетчер."))
    from apps.robots.services import release

    if incident.robot_missions.filter(stopped_at__isnull=True).exists():
        release(incident, actor)
        IncidentEvent.objects.create(
            incident=incident, actor=actor, kind=IncidentEvent.Kind.ROBOT, text=_("Робот отозван, возвращается на базу (симулятор)")
        )
        log_action("robot.stopped", request=request, actor=actor, target=incident.code)


def silent_police_incidents():
    """Active incidents handed to police and not acknowledged in time."""
    deadline = timezone.now() - timedelta(seconds=settings.POLICE_ACK_DEADLINE_SECONDS)
    return Incident.objects.filter(
        status__in=ACTIVE_STATUSES, police_ack_at__isnull=True, police_requested_at__lt=deadline
    )


def escalate_silent_police() -> None:
    """Notify once per incident. Run by the background worker; the dispatcher
    panel polling also calls it, which is harmless because each escalation is claimed once."""
    from apps.notifications.services import notify_police_silent

    for pk in silent_police_incidents().filter(police_escalated_at__isnull=True).values_list("pk", flat=True):
        with transaction.atomic():
            # Conditional update: of two open panels only one performs the escalation.
            claimed = Incident.objects.filter(pk=pk, police_ack_at__isnull=True, police_escalated_at__isnull=True).update(
                police_escalated_at=timezone.now()
            )
            if not claimed:
                continue
            IncidentEvent.objects.create(
                incident_id=pk, kind=IncidentEvent.Kind.POLICE, text=_("Участковый не ответил вовремя")
            )
            transaction.on_commit(lambda pk=pk: notify_police_silent(pk))


def overdue_new_incidents():
    """New incidents nobody accepted within ACCEPT_DEADLINE_SECONDS."""
    deadline = timezone.now() - timedelta(seconds=settings.ACCEPT_DEADLINE_SECONDS)
    return Incident.objects.filter(status=Status.NEW, created_at__lt=deadline)


def escalate_overdue_incidents() -> int:
    """Alert dispatchers and the responsible team once per overdue incident.

    It never changes status or priority by itself: people decide what to do."""
    from apps.notifications.services import notify_overdue

    escalated = 0
    for pk in overdue_new_incidents().filter(overdue_escalated_at__isnull=True).values_list("pk", flat=True):
        with transaction.atomic():
            claimed = Incident.objects.filter(pk=pk, status=Status.NEW, overdue_escalated_at__isnull=True).update(
                overdue_escalated_at=timezone.now()
            )
            if not claimed:
                continue
            IncidentEvent.objects.create(
                incident_id=pk, kind=IncidentEvent.Kind.ESCALATED, text=_("Не принято вовремя: оповещены диспетчеры и смена")
            )
            transaction.on_commit(lambda pk=pk: notify_overdue(pk))
            escalated += 1
    return escalated
