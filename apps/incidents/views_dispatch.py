"""Dispatcher panel. Every view requires a staff role; object access goes through policies."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import incident_staff_required
from apps.accounts.models import Role
from apps.campus.maps import build_floor_map, search_index
from apps.iot.services import floor_devices
from apps.robots.services import robots_on_floor
from apps.campus.models import Floor
from apps.campus.plans.iitu import CODE as IITU_BUILDING_CODE
from apps.emergency.services import emergency_summary

from . import policies, services
from .forms import AssignForm, CommentForm, DashboardFilterForm, PriorityForm, StatusForm
from .models import ACTIVE_STATUSES, CLOSED_STATUSES, PRIORITY_ORDER, Category, Incident, Status

QUEUE_LIMIT = 60

VIEW_FILTERS = {
    "active": Q(status__in=ACTIVE_STATUSES),
    "new": Q(status=Status.NEW),
    "in_progress": Q(status__in=[Status.ACCEPTED, Status.EN_ROUTE]),
    "closed": Q(status__in=CLOSED_STATUSES),
    "all": Q(),
}


def _filters(request) -> dict:
    form = DashboardFilterForm(request.GET)
    data = form.cleaned_data if form.is_valid() else {}
    return {
        "view": data.get("view") or "active",
        "category": data.get("category") or "",
        "q": (data.get("q") or "").strip(),
        "floor": data.get("floor"),
    }


def _selected_floor(floor_id):
    floors = list(Floor.objects.select_related("building").order_by("building__code", "number"))
    default_floor = next(
        (floor for floor in floors if floor.building.code == IITU_BUILDING_CODE),
        floors[0] if floors else None,
    )
    selected = next((floor for floor in floors if floor.pk == floor_id), default_floor)
    return floors, selected


def _feed_context(request) -> dict:
    user = request.user
    filters = _filters(request)
    visible = policies.visible_incidents(user)

    queue = visible.filter(VIEW_FILTERS[filters["view"]])
    if filters["category"]:
        queue = queue.filter(category=filters["category"])
    if filters["q"]:
        q = filters["q"]
        queue = queue.filter(
            Q(code__icontains=q) | Q(zone__name__icontains=q) | Q(location_note__icontains=q) | Q(description__icontains=q)
        )
    queue = list(queue[:QUEUE_LIMIT])
    if filters["view"] in ("active", "new", "in_progress"):
        status_rank = {Status.NEW: 0, Status.ACCEPTED: 1, Status.EN_ROUTE: 2}
        queue.sort(key=lambda i: (status_rank.get(i.status, 3), PRIORITY_ORDER[i.priority], -i.created_at.timestamp()))

    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    counts = visible.aggregate(
        active=Count("pk", filter=Q(status__in=ACTIVE_STATUSES)),
        new=Count("pk", filter=Q(status=Status.NEW)),
        in_progress=Count("pk", filter=Q(status__in=[Status.ACCEPTED, Status.EN_ROUTE])),
        closed_today=Count("pk", filter=Q(status__in=CLOSED_STATUSES, closed_at__gte=today)),
    )

    police_silent = []
    if user.is_coordinator:
        services.escalate_silent_police()
        police_silent = list(services.silent_police_incidents().order_by("police_requested_at"))

    floors, floor = _selected_floor(filters["floor"])
    summary = emergency_summary()
    floor_map = None
    if floor is not None:
        active_on_floor = visible.filter(status__in=ACTIVE_STATUSES, zone__floor=floor)
        floor_map = build_floor_map(
            floor,
            incidents=active_on_floor,
            blocked_zone_ids=summary["blocked_zone_ids"] if summary else (),
            devices=floor_devices(floor) if user.role != Role.POLICE else None,
            robots=robots_on_floor(floor) if user.is_coordinator and settings.ROBOTS_ENABLED else None,
        )
    floor_activity = dict(
        visible.filter(status__in=ACTIVE_STATUSES).values_list("zone__floor").annotate(n=Count("pk"))
    )
    newest_new = visible.filter(status=Status.NEW).order_by("-pk").first()
    return {
        "filters": filters,
        "queue": queue,
        "counts": counts,
        "floors": [{"floor": f, "active": floor_activity.get(f.pk, 0)} for f in floors],
        "floor_map": floor_map,
        "emergency": summary,
        "newest_new": newest_new,
        "police_silent": police_silent,
        "map_search": search_index(floor.building) if floor is not None else [],
        "overdue_count": sum(1 for i in queue if i.is_overdue),
        "view_choices": DashboardFilterForm.VIEW_CHOICES,
        "category_choices": Category.choices,
    }


@incident_staff_required
@require_GET
def dashboard(request):
    return render(request, "incidents/dispatch/dashboard.html", _feed_context(request))


@incident_staff_required
@require_GET
def feed(request):
    return render(request, "incidents/dispatch/_feed.html", _feed_context(request))


def _get_visible(request, code) -> Incident:
    incident = get_object_or_404(Incident.objects.select_related("zone__floor__building", "assigned_to"), code=code)
    if not policies.can_view(request.user, incident):
        # Same answer as for a missing incident, so codes cannot be probed.
        raise Http404
    return incident


@incident_staff_required
@require_GET
def detail(request, code):
    incident = _get_visible(request, code)
    user = request.user
    floor_map = None
    if incident.zone_id:
        summary = emergency_summary()
        floor_map = build_floor_map(
            incident.zone.floor,
            incidents=[incident] if incident.is_active else [],
            blocked_zone_ids=summary["blocked_zone_ids"] if summary else (),
            selected_zone_id=incident.zone_id,
        )
    return render(
        request,
        "incidents/dispatch/detail.html",
        {
            "incident": incident,
            "events": incident.events.select_related("actor"),
            "transitions": [(s, Status(s).label) for s in services.allowed_transitions(user, incident)],
            "can_work": policies.can_work_on(user, incident),
            "can_manage": policies.can_manage(user, incident),
            "assignable": services.assignable_staff(incident) if policies.can_manage(user, incident) else [],
            "priorities": incident._meta.get_field("priority").choices,
            "floor_map": floor_map,
            "is_police": user.role == Role.POLICE,
            "police_available": services.police_on_duty().exists(),
            "robot_mission": incident.robot_missions.first(),
            "suggested_category": Category(incident.ai_analysis["category"]).label
            if (incident.ai_analysis or {}).get("category") in Category.values
            and incident.ai_analysis["category"] != incident.category else "",
            "robot_block_reason": services.robot_block_reason(incident),
            "notifications": incident.notifications.select_related("recipient")[:10],
        },
    )


@incident_staff_required
@require_GET
def card(request, code):
    incident = _get_visible(request, code)
    return render(
        request,
        "incidents/dispatch/_card.html",
        {"incident": incident, "can_accept": Status.ACCEPTED in services.allowed_transitions(request.user, incident)},
    )


def _run(request, action) -> None:
    try:
        action()
    except services.WorkflowError as exc:
        messages.error(request, str(exc))


@incident_staff_required
@require_POST
def change_status(request, code):
    incident = _get_visible(request, code)
    form = StatusForm(request.POST)
    if form.is_valid():
        new_status = form.cleaned_data["status"]

        def action():
            services.change_status(incident, new_status, request.user, form.cleaned_data["comment"], request=request)
            messages.success(request, _("Статус обращения %(code)s: %(status)s.") % {
                "code": incident.code, "status": Status(new_status).label,
            })

        _run(request, action)
    else:
        messages.error(request, _("Не удалось изменить статус: проверьте данные формы."))
    if request.POST.get("next") == "dashboard":
        return redirect("incidents:dashboard")
    return redirect(incident_url(incident))


@incident_staff_required
@require_POST
def assign(request, code):
    incident = _get_visible(request, code)
    form = AssignForm(request.POST)
    assignee = None
    if form.is_valid():
        assignee = get_user_model().objects.filter(pk=form.cleaned_data["assignee"]).first()
    if assignee is None:
        messages.error(request, _("Выберите сотрудника."))
    else:
        def action():
            services.assign(incident, assignee, request.user, request=request)
            messages.success(request, _("Ответственный назначен: %(name)s.") % {"name": assignee})

        _run(request, action)
    return redirect(incident_url(incident))


@incident_staff_required
@require_POST
def set_priority(request, code):
    incident = _get_visible(request, code)
    form = PriorityForm(request.POST)
    if form.is_valid():
        _run(request, lambda: services.set_priority(incident, form.cleaned_data["priority"], request.user, request=request))
    return redirect(incident_url(incident))


@incident_staff_required
@require_POST
def comment(request, code):
    incident = _get_visible(request, code)
    form = CommentForm(request.POST)
    if form.is_valid():
        _run(request, lambda: services.add_comment(incident, form.cleaned_data["text"], request.user, request=request))
    else:
        messages.error(request, _("Комментарий пустой или слишком длинный."))
    return redirect(incident_url(incident) + "#history")


def _action(request, code, service):
    incident = _get_visible(request, code)
    _run(request, lambda: service(incident, request.user, request=request))
    return redirect(incident_url(incident))


@incident_staff_required
@require_POST
def police_handoff(request, code):
    return _action(request, code, services.hand_to_police)


@incident_staff_required
@require_POST
def police_ack(request, code):
    return _action(request, code, services.acknowledge_police)


@incident_staff_required
@require_POST
def robot_send(request, code):
    return _action(request, code, services.send_robot)


@incident_staff_required
@require_POST
def robot_stop(request, code):
    return _action(request, code, services.stop_robot)


def incident_url(incident: Incident) -> str:
    return reverse("incidents:detail", kwargs={"code": incident.code})
