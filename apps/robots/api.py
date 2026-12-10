"""API for the robot bridge (robot_bridge/), the program that runs next to a physical robot.

The bridge can only report state, read what to do and acknowledge commands; it
can never create a mission or choose a destination. Commands come from a dispatcher.

GET  /api/robots/v1/command               -> {"command": "go"|"stop"|"return"|"idle", "target": {...}}
GET  /api/robots/v1/control               -> {"halt", "velocity": {vx, vy, vyaw}, "commands": [...], ...}
POST /api/robots/v1/commands/<id>/ack     {"ok": true} | {"ok": false, "error": "..."}
POST /api/robots/v1/state                 {"battery": 80, "status": "idle", "link_ok": true, "bridge": "go2-webrtc 1.0", "error": ""}
POST /api/robots/v1/frame                 body: one JPEG image (Content-Type: image/jpeg)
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

from . import control, services
from .models import Robot

REPORTABLE = {services.RobotState.IDLE, services.RobotState.EN_ROUTE, services.RobotState.ON_SITE, services.RobotState.RETURNING}


def _robot(request, bucket="main"):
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
    if rate_limited(f"robot:{key_id}:{bucket}", settings.ROBOT_RATE_LIMIT_PER_MINUTE, 60):
        return None
    return robot


def _unauthorized():
    return JsonResponse({"error": "unauthorized"}, status=401)


def _seen(robot: Robot) -> None:
    Robot.objects.filter(pk=robot.pk).update(last_seen_at=timezone.now())


@require_GET
def command(request):
    robot = _robot(request)
    if robot is None:
        return _unauthorized()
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


@require_GET
def control_poll(request):
    robot = _robot(request, "poll")
    if robot is None:
        return _unauthorized()
    _seen(robot)
    return JsonResponse(control.bridge_poll(robot))


@csrf_exempt
@require_POST
def command_ack(request, pk):
    robot = _robot(request)
    if robot is None:
        return _unauthorized()
    try:
        payload = json.loads(request.body[:2048] or b"{}")
    except ValueError:
        return JsonResponse({"error": "invalid json"}, status=400)
    if not control.acknowledge(robot, pk, bool(payload.get("ok")), str(payload.get("error") or "")):
        return JsonResponse({"error": "unknown command"}, status=404)
    return JsonResponse({"ok": True})


@csrf_exempt
@require_POST
def state(request):
    robot = _robot(request)
    if robot is None:
        return _unauthorized()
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
    if "link_ok" in payload:
        fields["link_ok"] = payload["link_ok"] is True
    if "bridge" in payload:
        fields["bridge_info"] = str(payload["bridge"] or "")[:100]
    if "error" in payload:
        fields["last_error"] = str(payload["error"] or "")[:200]
    Robot.objects.filter(pk=robot.pk).update(**fields)
    return JsonResponse({"ok": True}, status=202)


@csrf_exempt
@require_POST
def frame(request):
    robot = _robot(request, "frame")
    if robot is None:
        return _unauthorized()
    if request.content_type != "image/jpeg":
        return JsonResponse({"error": "image/jpeg expected"}, status=415)
    if int(request.headers.get("Content-Length") or 0) > control.MAX_FRAME_BYTES:
        return JsonResponse({"error": "frame too large"}, status=413)
    data = request.body
    if len(data) > control.MAX_FRAME_BYTES:
        return JsonResponse({"error": "frame too large"}, status=413)
    if not data.startswith(b"\xff\xd8"):
        return JsonResponse({"error": "not a jpeg"}, status=400)
    control.save_frame(robot, data)
    return JsonResponse({"ok": True}, status=202)
