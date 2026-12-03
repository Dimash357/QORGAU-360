"""Object-level access rules for incidents.

Coordinators (dispatchers, administrators) see and manage every incident.
Responders (security, medical) see their team's categories and anything
assigned to them, and can only work on incidents that are unassigned or theirs.
"""

from django.db.models import Q

from apps.accounts.models import Role

from .models import RESPONSIBLE_ROLE, Incident


def team_categories(role: str) -> list[str]:
    return [category for category, team in RESPONSIBLE_ROLE.items() if team == role]


def visible_incidents(user):
    qs = Incident.objects.select_related("zone__floor__building", "assigned_to")
    if not user.is_authenticated or not user.is_campus_staff:
        return qs.none()
    if user.is_coordinator:
        return qs
    if user.role == Role.POLICE:
        return qs.filter(police_requested_at__isnull=False)
    return qs.filter(Q(category__in=team_categories(user.role)) | Q(assigned_to=user))


def can_view(user, incident: Incident) -> bool:
    if not user.is_authenticated or not user.is_campus_staff:
        return False
    if user.is_coordinator:
        return True
    if user.role == Role.POLICE:
        return incident.police_requested_at is not None
    return incident.assigned_to_id == user.pk or incident.responsible_role == user.role


def can_work_on(user, incident: Incident) -> bool:
    """Change status and comment."""
    if not can_view(user, incident) or user.role == Role.POLICE:
        return False
    return user.is_coordinator or incident.assigned_to_id in (None, user.pk)


def can_manage(user, incident: Incident) -> bool:
    """Assign people, change priority, close without dispatch."""
    return user.is_authenticated and user.is_coordinator
