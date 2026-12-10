"""Robot state, simulated movement and commands.

Safety rules stay in apps.incidents.services.robot_block_reason (no fire,
earthquake or active emergency, one mission per robot) and every simulated
action is labelled as such."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.campus.models import Zone
from apps.core.audit import log_action

from .models import Robot

MIN_BATTERY = 20


class RobotState:
    IDLE = "idle"
    EN_ROUTE = "en_route"
    ON_SITE = "on_site"
    RETURNING = "returning"
    LOW_BATTERY = "low_battery"
    OFFLINE = "offline"

    LABELS = {
        IDLE: _("На базе"),
        EN_ROUTE: _("Едет к месту"),
        ON_SITE: _("На месте"),
        RETURNING: _("Возвращается на базу"),
        LOW_BATTERY: _("Низкий заряд"),
        OFFLINE: _("Выключен"),
    }


def travel_seconds() -> int:
    return max(1, settings.ROBOT_SIM_TRAVEL_SECONDS)


def default_robot() -> Robot:
    """Older installs had one unnamed simulated robot; keep that working."""
    robot = Robot.objects.filter(is_active=True).order_by("pk").first()
    if robot is None:
        robot = Robot.objects.create(name=_("Робот-1 (симулятор)"), code="robot-1", is_simulated=True)
    return robot


def active_mission(robot: Robot):
    return robot.missions.filter(stopped_at__isnull=True).select_related("incident__zone__floor").first()


def state(robot: Robot) -> str:
    if not robot.is_active:
        return RobotState.OFFLINE
    mission = active_mission(robot)
    if mission:
        if robot.reported_status in (RobotState.EN_ROUTE, RobotState.ON_SITE) and not robot.is_simulated:
            return robot.reported_status
        elapsed = (timezone.now() - mission.created_at).total_seconds()
        return RobotState.EN_ROUTE if elapsed < travel_seconds() else RobotState.ON_SITE
    if robot.returning_since and (timezone.now() - robot.returning_since).total_seconds() < travel_seconds():
        return RobotState.RETURNING
    if robot.battery < MIN_BATTERY:
        return RobotState.LOW_BATTERY
    return RobotState.IDLE


def available_robot() -> Robot | None:
    for robot in Robot.objects.filter(is_active=True).order_by("pk"):
        if active_mission(robot) is None and robot.battery >= MIN_BATTERY:
            return robot
    return None


def block_reason() -> str:
    """Extra checks of the robot fleet itself (empty when a robot can go)."""
    if not Robot.objects.filter(is_active=True).exists():
        default_robot()
    if available_robot() is None:
        return _("Робот уже занят на другом вызове или на этом.")
    return ""


def release(incident, actor=None) -> None:
    """End the incident's active missions; the robots head back to base."""
    from apps.incidents.models import RobotMission

    now = timezone.now()
    with transaction.atomic():
        for mission in RobotMission.objects.select_for_update().filter(incident=incident, stopped_at__isnull=True):
            mission.stopped_at = now
            mission.save(update_fields=["stopped_at"])
            if mission.robot_id:
                Robot.objects.filter(pk=mission.robot_id).update(returning_since=now, returning_from=incident.zone)
                robot = Robot.objects.get(pk=mission.robot_id)
                if not robot.is_simulated:
                    # A physical robot stops at once; the operator ends manual control.
                    from . import control

                    control.end_session(robot, "mission_stopped")
                    control.command(robot, actor, "stop")


def return_to_base(robot: Robot, actor, request=None) -> None:
    mission = active_mission(robot)
    if mission is not None:
        from apps.incidents.services import stop_robot

        stop_robot(mission.incident, actor, request=request)
    else:
        Robot.objects.filter(pk=robot.pk).update(returning_since=timezone.now())
    log_action("robot.return", request=request, actor=actor, target=f"robot:{robot.pk}")


def tick() -> int:
    """Background job: simulated battery use while on a mission, charging at base."""
    now = timezone.now()
    count = 0
    for robot in Robot.objects.filter(is_simulated=True, is_active=True):
        last = robot.last_seen_at or now
        minutes = (now - last).total_seconds() / 60
        if minutes < 1 and robot.last_seen_at:
            continue
        busy = active_mission(robot) is not None
        battery = robot.battery - int(minutes) if busy else robot.battery + 2 * int(minutes)
        fields = {"battery": max(0, min(100, battery)), "last_seen_at": now}
        if robot.returning_since and (now - robot.returning_since).total_seconds() >= travel_seconds():
            fields.update(returning_since=None, returning_from=None)
        Robot.objects.filter(pk=robot.pk).update(**fields)
        count += 1
    return count


def _centre(zone):
    return zone.center if zone is not None else None


def _start_point(floor, robot):
    """Where the robot enters a floor: its base if on that floor, else the lift or stairs."""
    if robot.base_zone and robot.base_zone.floor_id == floor.pk:
        return robot.base_zone.center
    entry = (
        Zone.objects.filter(floor=floor, kind__in=[Zone.Kind.ELEVATOR, Zone.Kind.STAIRS, Zone.Kind.ENTRANCE])
        .order_by("kind")
        .first()
    )
    return entry.center if entry else None


def position(robot: Robot, floor):
    """Simulated marker for the map of `floor`, or None when the robot is elsewhere."""
    current = state(robot)
    label_state = RobotState.LABELS[current]
    sim = _(" (симуляция)") if robot.is_simulated else ""
    label = f"{robot.name}: {label_state}{sim}"
    mission = active_mission(robot)
    if mission and mission.incident.zone and mission.incident.zone.floor_id == floor.pk:
        target = mission.incident.zone.center
        start = _start_point(floor, robot) or target
        progress = min(1.0, (timezone.now() - mission.created_at).total_seconds() / travel_seconds())
        x = start[0] + (target[0] - start[0]) * progress
        y = start[1] + (target[1] - start[1]) * progress
        return {"x": round(x), "y": round(y) + 26, "label": label, "path": f"{start[0]},{start[1] + 26} {target[0]},{target[1] + 26}"}
    if current == RobotState.RETURNING and robot.returning_from and robot.returning_from.floor_id == floor.pk:
        start = robot.returning_from.center
        end = _start_point(floor, robot) or start
        progress = min(1.0, (timezone.now() - robot.returning_since).total_seconds() / travel_seconds())
        x = start[0] + (end[0] - start[0]) * progress
        y = start[1] + (end[1] - start[1]) * progress
        return {"x": round(x), "y": round(y) + 26, "label": label, "path": ""}
    if mission is None and current != RobotState.RETURNING and robot.base_zone and robot.base_zone.floor_id == floor.pk:
        x, y = robot.base_zone.center
        return {"x": x, "y": y + 26, "label": label, "path": ""}
    return None


def robots_on_floor(floor) -> list[dict]:
    robots = Robot.objects.filter(is_active=True).select_related("base_zone", "returning_from")
    return [p for p in (position(r, floor) for r in robots) if p]


def fleet():
    rows = []
    for robot in Robot.objects.select_related("base_zone__floor"):
        current = state(robot)
        rows.append({
            "robot": robot,
            "state": current,
            "state_label": RobotState.LABELS[current],
            "mission": active_mission(robot),
            "history": list(robot.missions.select_related("incident__zone__floor", "created_by")[:10]),
        })
    return rows


