from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .audit import log_action


@require_GET
def home(request):
    return render(request, "core/home.html")


def permission_denied(request, exception=None):
    return render(request, "core/error.html", {"code": 403}, status=403)


def page_not_found(request, exception=None):
    return render(request, "core/error.html", {"code": 404}, status=404)


DEMO_ACTIONS = {
    "report": "Обращение создано по QR вестибюля.",
    "vibration": "Датчик вибрации передал аномалию. Землетрясение автоматически не объявляется.",
    "smoke": "Датчик дыма передал тревогу: создано демо-обращение «Пожар».",
    "drill": "Учебная тревога включена (только учебная, реальную отсюда включить нельзя).",
    "checkins": "Добавлены отметки с симулированных телефонов, одна — «Нужна помощь».",
    "finish": "Учебная тревога выключена, отчёт готов.",
}


def _demo_enabled(request):
    if not settings.DEMO_MODE:
        raise Http404
    if not request.user.is_authenticated:
        return False
    if not request.user.is_coordinator:
        raise PermissionDenied
    return True


@require_GET
def demo(request):
    """Presentation script with step buttons. Only exists in DEMO_MODE, only for coordinators."""
    if not _demo_enabled(request):
        return redirect_to_login(request.get_full_path())
    from . import demo as scenario

    context = scenario.state()
    track = request.session.get("demo_track")
    context.update(readiness=scenario.readiness(), track_url=reverse("incidents:track", args=[track]) if track else "")
    return render(request, "core/demo.html", context)


@require_POST
def demo_action(request, action):
    if not _demo_enabled(request):
        return redirect_to_login(reverse("demo"))
    if action not in DEMO_ACTIONS:
        raise Http404
    from apps.emergency.services import EmergencyError
    from apps.incidents.services import WorkflowError

    from . import demo as scenario

    try:
        if action == "report":
            incident = scenario.create_report(request)
            messages.success(request, f"{DEMO_ACTIONS[action]} {incident.code} · {incident.get_priority_display()}")
        elif action in ("vibration", "smoke"):
            device = scenario.iot_anomaly(action)
            messages.success(request, f"{DEMO_ACTIONS[action]} ({device.name})")
        elif action == "drill":
            scenario.start_drill(request.user, request)
            messages.success(request, DEMO_ACTIONS[action])
        elif action == "checkins":
            scenario.simulate_checkins(request)
            messages.success(request, DEMO_ACTIONS[action])
        elif action == "finish":
            event = scenario.finish_drill(request.user, request)
            messages.success(request, DEMO_ACTIONS[action])
            return redirect("emergency:report", event.pk)
        elif action == "robot":
            incident = scenario.send_robot(request.user, request)
            messages.success(request, f"{DEMO_ACTIONS[action]} {incident.code}")
    except (scenario.DemoError, EmergencyError, WorkflowError) as exc:
        messages.error(request, str(exc))
    log_action("demo.action", request=request, details=action)
    anchor = {"smoke": "vibration", "checkins": "drill", "finish": "finish"}.get(action, action)
    return redirect(f"{reverse('demo')}#step-{anchor}")


@require_GET
def healthz(request):
    """Liveness for Docker and monitoring: 200 while the database answers.

    The worker state is reported but does not fail the check: the site keeps
    accepting reports even if background jobs stopped (they are visible here).
    """
    from django.db import connection
    from django.http import JsonResponse
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    from .worker import last_heartbeat

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db = "ok"
    except Exception:
        db = "error"
    beat = parse_datetime(last_heartbeat() or "")
    if beat is None:
        worker = "unknown"
    else:
        age = (timezone.now() - beat).total_seconds()
        worker = "ok" if age <= settings.WORKER_INTERVAL_SECONDS * 4 + 30 else "stale"
    status = 200 if db == "ok" else 503
    response = JsonResponse({"status": "ok" if status == 200 else "error", "db": db, "worker": worker}, status=status)
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def service_worker(request):
    """Served from the site root so it may control every page (scope "/")."""
    from django.contrib.staticfiles import finders
    from django.http import HttpResponse

    path = finders.find("js/sw.js")
    with open(path, encoding="utf-8") as handle:
        response = HttpResponse(handle.read(), content_type="application/javascript; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


@require_GET
def offline(request):
    """Cached by the service worker and shown when there is no network."""
    return render(request, "core/offline.html")
