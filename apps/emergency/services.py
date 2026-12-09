import hashlib

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.audit import log_action
from apps.incidents.models import Category, Incident

from .models import BlockedPassage, EmergencyEvent, EmergencyLogEntry, SafetyCheckin

# Incident category opened by a "need help" check-in, per kind of emergency.
HELP_CATEGORY = {
    EmergencyEvent.Kind.EARTHQUAKE: Category.EARTHQUAKE,
    EmergencyEvent.Kind.FIRE: Category.FIRE,
    EmergencyEvent.Kind.OTHER: Category.OTHER,
}


class EmergencyError(Exception):
    pass


def active_event() -> EmergencyEvent | None:
    return EmergencyEvent.objects.active().first()


def add_log(event: EmergencyEvent, text: str, actor=None) -> None:
    EmergencyLogEntry.objects.create(event=event, actor=actor, text=str(text)[:300])


@transaction.atomic
def activate(actor, *, is_drill: bool, note: str = "", kind: str = EmergencyEvent.Kind.EARTHQUAKE,
             request=None) -> EmergencyEvent:
    """Switch emergency mode on. Only a person does this: no sensor or model ever calls it."""
    if not getattr(actor, "is_coordinator", False):
        raise EmergencyError(_("Включить режим ЧС может только диспетчер или администратор."))
    if kind not in EmergencyEvent.Kind.values:
        raise EmergencyError(_("Неизвестный тип ЧС."))
    if EmergencyEvent.objects.select_for_update().active().exists():
        raise EmergencyError(_("Режим ЧС уже включён."))
    event = EmergencyEvent.objects.create(started_by=actor, is_drill=is_drill, note=note.strip(), kind=kind)
    add_log(event, _("Включено: %(title)s") % {"title": event.title}, actor)
    log_action("emergency.activated", request=request, actor=actor, target=f"event:{event.pk}",
               details=f"{kind}:{'drill' if is_drill else 'real'}")

    from apps.notifications.services import notify_emergency

    transaction.on_commit(lambda: notify_emergency(event.pk, started=True))
    return event


@transaction.atomic
def deactivate(actor, conclusion: str = "", request=None) -> EmergencyEvent:
    event = EmergencyEvent.objects.select_for_update().active().first()
    if event is None:
        raise EmergencyError(_("Режим ЧС не включён."))
    event.ended_at = timezone.now()
    event.ended_by = actor
    event.conclusion = conclusion.strip()[:1000]
    event.save(update_fields=["ended_at", "ended_by", "conclusion"])
    add_log(event, _("Режим выключен"), actor)
    log_action("emergency.deactivated", request=request, actor=actor, target=f"event:{event.pk}")

    from apps.notifications.services import notify_emergency

    transaction.on_commit(lambda: notify_emergency(event.pk, started=False))
    return event


def floor_breakdown(event: EmergencyEvent) -> list[dict]:
    """Check-ins per floor. Rows without a floor are people who did not say where they are."""
    rows = (
        event.checkins.values("zone__floor__number")
        .annotate(
            safe=Count("pk", filter=Q(status=SafetyCheckin.Status.SAFE)),
            need_help=Count("pk", filter=Q(status=SafetyCheckin.Status.NEED_HELP)),
        )
        .order_by("zone__floor__number")
    )
    return [
        {"floor": row["zone__floor__number"], "safe": row["safe"], "need_help": row["need_help"]}
        for row in rows
    ]


def event_report(event: EmergencyEvent) -> dict:
    """Facts for the final report. Only recorded data, no estimates."""
    counts = event.checkins.aggregate(
        safe=Count("pk", filter=Q(status=SafetyCheckin.Status.SAFE)),
        need_help=Count("pk", filter=Q(status=SafetyCheckin.Status.NEED_HELP)),
    )
    incidents = list(event.incidents.select_related("zone__floor", "assigned_to").order_by("created_at"))
    reactions = [
        (i.accepted_at - i.created_at).total_seconds() for i in incidents if i.accepted_at
    ]
    return {
        "event": event,
        "safe_count": counts["safe"],
        "need_help_count": counts["need_help"],
        "floors": floor_breakdown(event),
        "incidents": incidents,
        "open_incidents": [i for i in incidents if i.is_active],
        "median_reaction": sorted(reactions)[len(reactions) // 2] if reactions else None,
        "log": list(event.log.select_related("actor")),
        "blocked": list(event.blocked_passages.select_related("zone__floor")),
    }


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
        "floors": floor_breakdown(event),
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
                category=HELP_CATEGORY.get(event.kind, Category.OTHER),
                zone=checkin.zone,
                location_note="" if checkin.zone else _("Место не указано, отметка в режиме ЧС"),
                description=_("Отметка «Нужна помощь» в режиме ЧС (%(title)s).") % {"title": event.title},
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
        add_log(event, _("Проход недоступен: %(zone)s") % {"zone": zone.full_location}, actor)
        log_action("emergency.passage_blocked", request=request, actor=actor, target=f"zone:{zone.pk}")
    return passage


def unblock_passage(passage: BlockedPassage, actor, request=None) -> None:
    add_log(passage.event, _("Отметка снята: %(zone)s") % {"zone": passage.zone.full_location}, actor)
    log_action("emergency.passage_cleared", request=request, actor=actor, target=f"zone:{passage.zone_id}")
    passage.delete()
