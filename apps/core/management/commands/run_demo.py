"""Launch the development server with the four demo incidents from this checkout."""

import os
from dataclasses import dataclass
from datetime import timedelta

from django.contrib.staticfiles.management.commands.runserver import Command as RunserverCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.autoreload import DJANGO_AUTORELOAD_ENV

from apps.incidents.models import Category, Incident, IncidentEvent, Priority, Status


@dataclass(frozen=True)
class Baseline:
    code: str
    age_minutes: int
    category: str
    priority: str
    status: str
    zone_id: int
    qr_code_id: int
    description: str
    assigned_to_id: int | None
    event_ids: tuple[int, ...]


BASELINE = (
    Baseline("Q-GNEJ2H", 0, Category.MEDICAL, Priority.HIGH, Status.NEW, 10, 2,
             "Студенту стало плохо у кассы, сидит на полу.", None, (1,)),
    Baseline("Q-3E5YB6", 2, Category.OTHER, Priority.NORMAL, Status.NEW, 34, 8,
             "Протекает потолок над розетками.", None, (2,)),
    Baseline("Q-FQW8CM", 5, Category.SECURITY, Priority.CRITICAL, Status.EN_ROUTE, 45, 10,
             "Посторонний пытается войти в лабораторию.", 3, (3, 4, 5)),
    Baseline("Q-Y2LVLY", 8, Category.BULLYING, Priority.HIGH, Status.ACCEPTED, 32, 7,
             "Группа студентов преследует первокурсника.", 4, (6, 7)),
)


@transaction.atomic
def reset_incidents():
    incidents = Incident.objects.filter(is_demo=True, code__in=[row.code for row in BASELINE])
    locked = incidents.select_for_update().in_bulk(field_name="code")
    missing = [row.code for row in BASELINE if row.code not in locked]
    if missing:
        raise CommandError(f"Original demo incidents are missing: {', '.join(missing)}")

    now = timezone.now()
    for row in BASELINE:
        incident = locked[row.code]
        created_at = now - timedelta(minutes=row.age_minutes)
        accepted_at = created_at + timedelta(minutes=1) if row.assigned_to_id else None
        en_route_at = created_at + timedelta(minutes=3) if row.status == Status.EN_ROUTE else None

        incidents.filter(pk=incident.pk).update(
            category=row.category,
            priority=row.priority,
            status=row.status,
            zone_id=row.zone_id,
            qr_code_id=row.qr_code_id,
            location_confirmed=True,
            location_note="",
            description=row.description,
            assigned_to_id=row.assigned_to_id,
            created_at=created_at,
            updated_at=en_route_at or accepted_at or created_at,
            accepted_at=accepted_at,
            en_route_at=en_route_at,
            closed_at=None,
            police_requested_at=None,
            police_ack_at=None,
            police_escalated_at=None,
            police_officer_id=None,
        )

        # Restore the demo timeline in place, retaining the original event IDs.
        events = incident.events
        baseline_events = [(IncidentEvent.Kind.CREATED, "", Status.NEW, None, created_at)]
        if accepted_at:
            baseline_events.append(
                (IncidentEvent.Kind.STATUS, Status.NEW, Status.ACCEPTED, row.assigned_to_id, accepted_at)
            )
        if en_route_at:
            baseline_events.append(
                (IncidentEvent.Kind.STATUS, Status.ACCEPTED, Status.EN_ROUTE, row.assigned_to_id, en_route_at)
            )
        for event_id, (kind, previous, status, actor_id, timestamp) in zip(
            row.event_ids, baseline_events, strict=True
        ):
            if not events.filter(pk=event_id).update(
                kind=kind, from_status=previous, to_status=status,
                actor_id=actor_id, text="", created_at=timestamp,
            ):
                raise CommandError(f"Original demo history is missing for {row.code}.")
        events.exclude(pk__in=row.event_ids).delete()


class Command(RunserverCommand):
    help = "Restore the four original local demo incidents and start the development server."

    def run(self, **options):
        # Django restarts only the worker. The launcher resets the demo once.
        if not options["use_reloader"] or os.environ.get(DJANGO_AUTORELOAD_ENV) != "true":
            reset_incidents()
            self.stdout.write(self.style.SUCCESS("Restored four demo incidents."))
        super().run(**options)
