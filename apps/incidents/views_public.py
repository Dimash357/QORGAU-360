"""Pages for people asking for help. Students log in; guests may report in an emergency."""

import base64
import hashlib
import hmac
import uuid

from django.conf import settings
from django.db import IntegrityError
from django.db.models import F
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from apps.campus.models import QRCode, Zone
from apps.core.utils import client_ip, rate_limited
from apps.emergency.models import EmergencyEvent

from . import services
from .forms import ReportForm
from .models import CATEGORY_ICONS, REPORTER_STATUS_LABELS, Category, Incident, Status

SESSION_KEYS = "report_keys"
SESSION_REPORTS = "my_reports"
MAX_SESSION_ITEMS = 10

REPORTER_STEPS = [Status.NEW, Status.ACCEPTED, Status.EN_ROUTE, Status.RESOLVED]


def _issue_submission_key(request) -> uuid.UUID:
    key = uuid.uuid4()
    keys = request.session.get(SESSION_KEYS, [])
    request.session[SESSION_KEYS] = (keys + [str(key)])[-MAX_SESSION_ITEMS:]
    return key


def _tracking_token_for(submission_key: uuid.UUID) -> str:
    """Deterministic per form, so a double submit leads to the same tracking page."""
    digest = hmac.new(settings.SECRET_KEY.encode(), f"track:{submission_key}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:32]


def _remember_report(request, incident: Incident, token: str) -> None:
    reports = [r for r in request.session.get(SESSION_REPORTS, []) if r["code"] != incident.code]
    reports.insert(0, {"code": incident.code, "token": token})
    request.session[SESSION_REPORTS] = reports[:MAX_SESSION_ITEMS]


def _recent_reports(request) -> list[dict]:
    stored = request.session.get(SESSION_REPORTS, [])
    if not stored:
        return []
    incidents = {i.code: i for i in Incident.objects.filter(code__in=[r["code"] for r in stored])}
    return [
        {"incident": incidents[r["code"]], "token": r["token"]}
        for r in stored
        if r["code"] in incidents and incidents[r["code"]].is_active
    ]


def _zones_for(qr: QRCode | None):
    zones = Zone.objects.select_related("floor__building").order_by("floor__building", "floor__number", "name")
    if qr is not None:
        zones = zones.filter(floor__building=qr.zone.floor.building)
    return zones.exclude(kind__in=[Zone.Kind.EXIT])


@require_http_methods(["GET", "POST"])
def report(request, token=None):
    qr = None
    if token is not None:
        qr = QRCode.objects.select_related("zone__floor__building").filter(token=token).first()
        if qr is None or not qr.is_active:
            return render(request, "incidents/public/qr_unavailable.html", status=404)

    zones = _zones_for(qr)
    active_event = EmergencyEvent.objects.active().first()
    error = None

    # The surname comes from the account, so it cannot be made up on the form.
    # Without an account a report is still accepted in "guest" mode: marked as
    # unconfirmed for the dispatcher and held to a stricter limit per IP.
    guest = False
    gate = None
    if not request.user.is_authenticated:
        wants_guest = (request.GET.get("guest") or request.POST.get("guest")) == "1"
        if wants_guest and settings.GUEST_REPORTS_ENABLED:
            guest = True
        else:
            gate = "login"
    elif not request.user.last_name.strip():
        gate = "no_surname"
    if gate:
        return render(
            request,
            "incidents/public/login_required.html",
            {"gate": gate, "qr": qr, "guest_enabled": settings.GUEST_REPORTS_ENABLED},
            status=403 if request.method == "POST" else 200,
        )

    if request.method == "POST":
        form = ReportForm(request.POST, zones=zones)
        limited = rate_limited(f"report:{client_ip(request)}", settings.REPORT_RATE_LIMIT, settings.REPORT_RATE_WINDOW)
        if guest and not limited:
            limited = rate_limited(
                f"guest-report:{client_ip(request)}", settings.GUEST_REPORT_RATE_LIMIT, settings.REPORT_RATE_WINDOW
            )
        if limited:
            error = "rate_limited"
        elif form.is_valid() and not form.is_spam:
            data = form.cleaned_data
            key = data["submission_key"]
            if str(key) not in request.session.get(SESSION_KEYS, []):
                key = None  # not issued to this browser: accept the report, skip deduplication
            token_value = _tracking_token_for(key) if key else None
            zone = data["zone"]
            try:
                created = services.create_incident(
                    category=data["category"],
                    zone=zone,
                    qr_code=qr,
                    location_confirmed=bool(qr and zone and zone.pk == qr.zone_id),
                    location_note=data["location_note"],
                    description=data["description"],
                    contact_phone=data["contact_phone"],
                    reporter=None if guest else request.user,
                    is_guest=guest,
                    source=Incident.Source.QR if qr else Incident.Source.WEB,
                    emergency_event=active_event,
                    submission_key=key,
                    tracking_token=token_value,
                    request=request,
                )
                incident, token_value = created.incident, created.tracking_token
            except IntegrityError:
                # The same form was submitted twice: show the first report.
                incident = get_object_or_404(Incident, submission_key=key)
            _remember_report(request, incident, token_value)
            return redirect("incidents:track", token=token_value)
        elif form.is_spam:
            error = "invalid"
    else:
        if qr is not None:
            QRCode.objects.filter(pk=qr.pk).update(scan_count=F("scan_count") + 1)
        form = ReportForm(
            initial={"zone": qr.zone if qr else None, "submission_key": _issue_submission_key(request)},
            zones=zones,
        )

    categories = [
        {"value": value, "label": label, "icon": CATEGORY_ICONS[value]}
        for value, label in Category.choices
    ]
    return render(
        request,
        "incidents/public/report.html",
        {
            "form": form,
            "qr": qr,
            "zones": zones,
            "categories": categories,
            "selected_category": form["category"].value(),
            "error": error,
            "recent_reports": _recent_reports(request),
            "guest": guest,
        },
        status=429 if error == "rate_limited" else 200,
    )


def _tracking_context(incident: Incident) -> dict:
    reached = {
        Status.NEW: incident.created_at,
        Status.ACCEPTED: incident.accepted_at,
        Status.EN_ROUTE: incident.en_route_at,
        Status.RESOLVED: incident.closed_at if incident.status == Status.RESOLVED else None,
    }
    current_index = REPORTER_STEPS.index(incident.status) if incident.status in REPORTER_STEPS else -1
    steps = [
        {
            "status": status,
            "label": REPORTER_STATUS_LABELS[status],
            "time": reached[status],
            "done": reached[status] is not None,
            "current": index == current_index,
        }
        for index, status in enumerate(REPORTER_STEPS)
    ]
    return {"incident": incident, "steps": steps}


def _incident_for_token(token: str) -> Incident:
    incident = services.find_by_tracking_token(token)
    if incident is None:
        raise Http404
    return incident


@require_GET
def track(request, token):
    incident = _incident_for_token(token)
    context = _tracking_context(incident)
    context["token"] = token
    context["status_url"] = reverse("incidents:track_status", kwargs={"token": token})
    return render(request, "incidents/public/track.html", context)


@require_GET
def track_status(request, token):
    incident = _incident_for_token(token)
    context = _tracking_context(incident)
    context["status_url"] = request.path
    return render(request, "incidents/public/_track_status.html", context)
