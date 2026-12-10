import json

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import coordinator_required

from . import control, services
from .models import Robot, RobotCommand


@coordinator_required
@require_GET
def fleet(request):
    template = "robots/_fleet.html" if request.headers.get("HX-Request") else "robots/fleet.html"
    return render(request, template, {"fleet": services.fleet(), "travel_seconds": services.travel_seconds()})


@coordinator_required
@require_POST
def return_to_base(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    services.return_to_base(robot, request.user, request=request)
    messages.success(request, _("%(name)s возвращается на базу (симуляция).") % {"name": robot.name})
    return redirect("robots:fleet")


# Manual control -----------------------------------------------------------------



def _json_body(request) -> dict:
    if request.content_type == "application/json":
        try:
            data = json.loads(request.body[:2048] or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}
    return request.POST.dict()


def _error(exc, status=409):
    return JsonResponse({"ok": False, "error": str(exc)}, status=status)


@coordinator_required
@require_GET
def control_page(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    incident = None
    mission = services.active_mission(robot)
    if mission is not None:
        incident = mission.incident
    return render(
        request,
        "robots/control.html",
        {
            "robot": robot,
            "incident": incident,
            "clips": control.AUDIO_CLIPS,
            "status": control.status(robot, request.user),
        },
    )


@coordinator_required
@require_GET
def control_status(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    return JsonResponse(control.status(robot, request.user))


@coordinator_required
@require_POST
def control_take(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    data = _json_body(request)
    mission = services.active_mission(robot)
    try:
        control.take_control(
            robot, request.user, force=data.get("force") in (True, "1", "true"),
            incident=mission.incident if mission else None, request=request,
        )
    except control.ControlError as exc:
        return _error(exc)
    return JsonResponse({"ok": True})


@coordinator_required
@require_POST
def control_release(request, pk):
    robot = get_object_or_404(Robot, pk=pk)
    control.release_control(robot, request.user, request=request)
    return JsonResponse({"ok": True})


@coordinator_required
@require_POST
def control_drive(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    data = _json_body(request)
    try:
        cmd = control.drive(robot, request.user, data.get("vx", 0), data.get("vy", 0), data.get("vyaw", 0))
    except control.ControlError as exc:
        return _error(exc)
    return JsonResponse({"ok": True, "vx": cmd["vx"], "vy": cmd["vy"], "vyaw": cmd["vyaw"]})


@coordinator_required
@require_POST
def control_command(request, pk):
    # Emergency stop must work even for a robot taken out of service.
    robot = get_object_or_404(Robot, pk=pk)
    data = _json_body(request)
    kind = str(data.get("kind", ""))
    if kind not in (RobotCommand.Kind.ESTOP, RobotCommand.Kind.STOP) and not robot.is_active:
        return _error(_("Робот выведен из работы."))
    try:
        control.command(robot, request.user, kind, clip=str(data.get("clip", "")), request=request)
    except control.ControlError as exc:
        return _error(exc)
    return JsonResponse({"ok": True})


@coordinator_required
@require_GET
def control_frame(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    frame = control.latest_frame(robot)
    if frame is None:
        return HttpResponse(status=204)
    age, data = frame
    response = HttpResponse(data, content_type="image/jpeg")
    response["Cache-Control"] = "no-store"
    response["X-Frame-Age"] = f"{age:.1f}"
    return response
