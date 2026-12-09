"""Device API (JSON). Devices authenticate with their own key, not with a user session.

POST /api/iot/v1/telemetry   {"readings": [{"metric": "vibration", "value": 0.02}], "battery": 87}
POST /api/iot/v1/heartbeat   {"battery": 87}
Header: Authorization: Device <key_id>.<secret>
"""

import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.core.utils import client_ip, rate_limit_reached, rate_limited

from . import services

MAX_BODY = 4096
# Failed authentications allowed per IP per minute (devices with a valid key never hit this).
AUTH_FAILURES_PER_MINUTE = 20


def _device_request(request):
    failures_key = f"iot-auth-fail:{client_ip(request)}"
    if rate_limit_reached(failures_key, AUTH_FAILURES_PER_MINUTE):
        return None, JsonResponse({"error": "rate_limited"}, status=429)
    device = services.authenticate(request.headers.get("Authorization", ""))
    if device is None:
        rate_limited(failures_key, AUTH_FAILURES_PER_MINUTE, 60)
        return None, JsonResponse({"error": "unauthorized"}, status=401)
    if rate_limited(f"iot:{device.key_id}", settings.IOT_RATE_LIMIT_PER_MINUTE, 60):
        return None, JsonResponse({"error": "rate_limited"}, status=429)
    if len(request.body) > MAX_BODY:
        return None, JsonResponse({"error": "payload too large"}, status=413)
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return None, JsonResponse({"error": "invalid json"}, status=400)
    return (device, payload), None


# CSRF does not apply: there is no cookie session, the device key is sent explicitly.
@csrf_exempt
@require_POST
def telemetry(request):
    parsed, error = _device_request(request)
    if error:
        return error
    device, payload = parsed
    try:
        readings = services.parse_readings(device, payload)
        battery = services.parse_battery(payload)
    except services.TelemetryError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    alerts = services.ingest(device, readings, battery)
    return JsonResponse({"accepted": len(readings), "alerts": [a.level for a in alerts]}, status=202)


@csrf_exempt
@require_POST
def heartbeat(request):
    parsed, error = _device_request(request)
    if error:
        return error
    device, payload = parsed
    try:
        battery = services.parse_battery(payload)
    except services.TelemetryError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    services.mark_seen(device, battery)
    return JsonResponse({"ok": True}, status=202)
