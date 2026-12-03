import hashlib

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.audit import log_action
from apps.incidents.models import Category, Incident

from .models import BlockedPassage, EmergencyEvent, SafetyCheckin


class EmergencyError(Exception):
    pass


def active_event() -> EmergencyEvent | None:
    return EmergencyEvent.objects.active().first()


@transaction.atomic
def activate(actor, *, is_drill: bool, note: str = "", request=None) -> EmergencyEvent:
    if EmergencyEvent.objects.select_for_update().active().exists():
        raise EmergencyError(_("Режим ЧС уже включён."))
    event = EmergencyEvent.objects.create(started_by=actor, is_drill=is_drill, note=note.strip())
    log_action("emergency.activated", request=request, actor=actor, target=f"event:{event.pk}",
               details="drill" if is_drill else "real")
    return event


@transaction.atomic
def deactivate(actor, request=None) -> EmergencyEvent:
    event = EmergencyEvent.objects.select_for_update().active().first()
    if event is None:
        raise EmergencyError(_("Режим ЧС не включён."))
    event.ended_at = timezone.now()
    event.ended_by = actor
    event.save(update_fields=["ended_at", "ended_by"])
    log_action("emergency.deactivated", request=request, actor=actor, target=f"event:{event.pk}")
    return event


def emergency_summary() -> dict | None:
    event = active_event()
    if event is None:
        return None
    counts = event.checkins.aggregate(
        safe=Count("pk", filter=Q(status=SafetyCheckin.Status.SAFE)),
        need_help=Count("pk", filter=Q(status=SafetyCheckin.Status.NEED_HELP)),
    )
    blocked = list(event.blocked_passages.select_related("zone__floor"))
    return {
        "event": event,
        "safe_count": counts["safe"],
        "need_help_count": counts["need_help"],
        "blocked": blocked,
        "blocked_zone_ids": {b.zone_id for b in blocked},
    }


def device_hash(device_token: str) -> str:
    return hashlib.sha256(device_token.encode()).hexdigest()


def record_checkin(event: EmergencyEvent, *, status: str, zone, device_token: str, reporter=None, request=None) -> SafetyCheckin:
    """One check-in per device per event; a later answer replaces the earlier one.

    "Need help" also opens an incident so it appears in the dispatcher queue.
    """
    from apps.incidents.services import create_incident

    with transaction.atomic():
        checkin = (
            SafetyCheckin.objects.select_for_update()
            .filter(event=event, device_hash=device_hash(device_token))
            .first()
        )
        if checkin is None:
            checkin = SafetyCheckin(event=event, device_hash=device_hash(device_token))
        checkin.status = status
        checkin.zone = zone or checkin.zone
        checkin.created_at = timezone.now()
        needs_incident = status == SafetyCheckin.Status.NEED_HELP and (
            checkin.incident is None or not checkin.incident.is_active
        )
        if needs_incident:
            checkin.incident = create_incident(
                category=Category.EARTHQUAKE,
                zone=checkin.zone,
                location_note="" if checkin.zone else _("Место не указано, отметка в режиме ЧС"),
                description=_("Отметка «Нужна помощь» в режиме землетрясения."),
                source=Incident.Source.CHECKIN,
                emergency_event=event,
                reporter=reporter,
                request=request,
            ).incident
        try:
            checkin.save()
        except IntegrityError:  # concurrent first check-in from the same device
            raise EmergencyError(_("Отметка уже сохранена, обновите страницу.")) from None
    return checkin


def block_passage(event: EmergencyEvent, zone, note: str, actor, request=None) -> BlockedPassage:
    passage, created = BlockedPassage.objects.get_or_create(
        event=event, zone=zone, defaults={"note": note.strip(), "created_by": actor}
    )
    if created:
        log_action("emergency.passage_blocked", request=request, actor=actor, target=f"zone:{zone.pk}")
    return passage


def unblock_passage(passage: BlockedPassage, actor, request=None) -> None:
    log_action("emergency.passage_cleared", request=request, actor=actor, target=f"zone:{passage.zone_id}")
    passage.delete()
