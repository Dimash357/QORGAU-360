"""Incident business logic. Views call these functions; they never change incidents directly."""

import secrets
from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Case, When
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import RESPONDER_ROLES
from apps.core.audit import log_action

from . import policies
from .models import (
    DEFAULT_PRIORITY,
    Incident,
    IncidentEvent,
    Priority,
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
    request=None,
) -> CreatedIncident:
    tracking_token = tracking_token or secrets.token_urlsafe(24)
    incident = Incident(
        category=category,
        priority=DEFAULT_PRIORITY[category],
        zone=zone,
        qr_code=qr_code,
        location_confirmed=location_confirmed,
        location_note=location_note,
        description=description,
        contact_phone=contact_phone,
        reporter=reporter if reporter is not None and reporter.is_authenticated else None,
        source=source,
        emergency_event=emergency_event,
        submission_key=submission_key,
        tracking_token_hash=hash_tracking_token(tracking_token),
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

    transaction.on_commit(lambda: notify_new_incident(incident.pk))
    return CreatedIncident(incident=incident, tracking_token=tracking_token)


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
    incident.status = new_status
    setattr(incident, STATUS_TIMESTAMP[new_status], now)
    update_fields = ["status", STATUS_TIMESTAMP[new_status], "updated_at"]
    if new_status == Status.ACCEPTED and incident.assigned_to_id is None:
        incident.assigned_to = actor
        update_fields.append("assigned_to")
    incident.save(update_fields=update_fields)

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
