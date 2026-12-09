"""API for a future physical robot. Today missions are simulated.

The robot can only report its state and read its current command; it can never
create a mission or choose a destination. Commands come from a dispatcher.

GET  /api/robots/v1/command   -> {"command": "go"|"stop"|"return"|"idle", "target": {...}}
POST /api/robots/v1/state     {"battery": 80, "status": "en_route"|"on_site"|"idle"}
Header: Authorization: Robot <key_id>.<secret>
"""

import hmac
import json

from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.core.utils import client_ip, rate_limit_reached, rate_limited
from apps.iot.models import hash_key

from . import services
from .models import Robot

REPORTABLE = {services.RobotState.IDLE, services.RobotState.EN_ROUTE, services.RobotState.ON_SITE, services.RobotState.RETURNING}


def _robot(request):
    failures_key = f"robot-auth-fail:{client_ip(request)}"
    if rate_limit_reached(failures_key, 20):
        return None
    scheme, _sep, token = request.headers.get("Authorization", "").partition(" ")
    robot = None
    if scheme == "Robot" and "." in token and len(token) <= 100:
        key_id, secret = token.split(".", 1)
        robot = Robot.objects.filter(key_id=key_id, is_active=True, is_simulated=False).first()
        if robot is not None and not hmac.compare_digest(robot.key_hash, hash_key(secret)):
            robot = None
    if robot is None:
        rate_limited(failures_key, 20, 60)
        return None
    if rate_limited(f"robot:{key_id}", settings.IOT_RATE_LIMIT_PER_MINUTE, 60):
        return None
    return robot


@require_GET
def command(request):
    robot = _robot(request)
    if robot is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    mission = services.active_mission(robot)
    if mission is None:
        cmd = "return" if robot.returning_since else "idle"
        return JsonResponse({"command": cmd})
    zone = mission.incident.zone
    # Only the place is sent: no description, names or phone numbers.
    return JsonResponse({
        "command": "go",
        "mission": mission.pk,
        "target": {"zone_id": zone.pk, "zone": zone.name, "floor": zone.floor.number} if zone else None,
    })


@csrf_exempt
@require_POST
def state(request):
    robot = _robot(request)
    if robot is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    try:
        payload = json.loads(request.body[:2048] or b"{}")
    except ValueError:
        return JsonResponse({"error": "invalid json"}, status=400)
    fields = {"last_seen_at": timezone.now()}
    battery = payload.get("battery")
    if battery is not None:
        if isinstance(battery, bool) or not isinstance(battery, (int, float)) or not 0 <= battery <= 100:
            return JsonResponse({"error": "battery must be 0..100"}, status=400)
        fields["battery"] = int(battery)
    status = payload.get("status")
    if status is not None:
        if status not in REPORTABLE:
            return JsonResponse({"error": "unknown status"}, status=400)
        fields["reported_status"] = status
    Robot.objects.filter(pk=robot.pk).update(**fields)
    return JsonResponse({"ok": True}, status=202)
