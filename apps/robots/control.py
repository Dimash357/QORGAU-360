"""Manual control (teleoperation) of a robot through its bridge.

How it works:
- A dispatcher takes control of a robot: one open ControlSession per robot.
- The operator page sends the desired velocity a few times a second. It is kept
  in the cache with a short lifetime (ROBOT_TELEOP_TTL_MS). The bridge polls the
  platform about ten times a second; when the velocity is stale it stops the
  robot. So a lost browser, network or server always ends in a stop.
- Discrete commands (stand up, emergency stop, announcements) are queued in the
  database and acknowledged by the bridge, so every action is auditable.
- Emergency stop is accepted from any coordinator, with or without a session.
- During an active emergency mode (fire, earthquake, other) control is refused
  and the bridge is told to halt, the same rule as for robot missions.
- Camera frames are kept only in the cache (latest frame per robot), never stored.
"""

import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.audit import log_action

from .models import ControlSession, Robot, RobotCommand

# Clips the bridge can play. The bridge maps each id to an audio file next to it.
AUDIO_CLIPS = {
    "help_coming": _("Помощь уже идёт, оставайтесь на месте"),
    "stay_calm": _("Сохраняйте спокойствие"),
    "leave_area": _("Пожалуйста, покиньте это место"),
    "security_here": _("Внимание! Служба охраны кампуса"),
    "siren": _("Сирена"),
}

# Commands that need the control session; ESTOP and STOP never do.
SESSION_COMMANDS = {RobotCommand.Kind.STAND_UP, RobotCommand.Kind.STAND_DOWN, RobotCommand.Kind.RECOVER, RobotCommand.Kind.PLAY_CLIP}
COMMAND_LIFETIME_SECONDS = 30
MAX_YAW_RATE = 1.0  # rad/s
MAX_FRAME_BYTES = 512 * 1024


class ControlError(Exception):
    pass


def ttl_seconds() -> float:
    return settings.ROBOT_TELEOP_TTL_MS / 1000


def is_online(robot: Robot) -> bool:
    """The bridge has reported recently (the robot itself may still be unreachable: see link_ok)."""
    if robot.last_seen_at is None:
        return False
    return (timezone.now() - robot.last_seen_at).total_seconds() <= settings.ROBOT_ONLINE_SECONDS


def block_reason(robot: Robot) -> str:
    """Why manual control is refused right now; empty when it is allowed."""
    from apps.emergency.services import active_event

    if not robot.is_active:
        return _("Робот выведен из работы.")
    if active_event():
        return _("В режиме ЧС робота не используют.")
    if robot.is_simulated:
        return _("Это симулятор без моста: ручное управление недоступно.")
    if not is_online(robot):
        return _("Мост робота не на связи.")
    if not robot.link_ok:
        return _("Мост на связи, но сам робот не подключён.")
    return ""


# Sessions -------------------------------------------------------------------


def _expire_stale(robot: Robot) -> None:
    deadline = timezone.now() - timedelta(seconds=settings.ROBOT_SESSION_IDLE_SECONDS)
    stale = ControlSession.objects.filter(robot=robot, ended_at__isnull=True, last_seen_at__lt=deadline)
    for session in stale:
        _end(session, "timeout")


def _end(session: ControlSession, reason: str) -> None:
    ControlSession.objects.filter(pk=session.pk, ended_at__isnull=True).update(ended_at=timezone.now(), end_reason=reason)
    cache.delete(_velocity_key(session.robot_id))
    log_action("robot.control_ended", actor=session.operator, target=f"robot:{session.robot_id}", details=reason)


def active_session(robot: Robot) -> ControlSession | None:
    _expire_stale(robot)
    return ControlSession.objects.filter(robot=robot, ended_at__isnull=True).select_related("operator").first()


def take_control(robot: Robot, user, *, force=False, incident=None, request=None) -> ControlSession:
    reason = block_reason(robot)
    if reason:
        raise ControlError(reason)
    with transaction.atomic():
        Robot.objects.select_for_update().get(pk=robot.pk)
        current = active_session(robot)
        if current is not None:
            if current.operator_id == user.pk:
                return current
            if not force:
                name = current.operator.get_full_name() if current.operator else "—"
                raise ControlError(_("Роботом уже управляет %(name)s.") % {"name": name})
            _end(current, "taken_over")
        try:
            session = ControlSession.objects.create(
                robot=robot, operator=user, incident=incident, last_seen_at=timezone.now()
            )
        except IntegrityError as exc:  # someone else took it at the same moment
            raise ControlError(_("Управление только что занял другой оператор.")) from exc
    log_action("robot.control_taken", request=request, actor=user, target=f"robot:{robot.pk}", details="force" if force else "")
    return session


def release_control(robot: Robot, user, request=None) -> None:
    session = active_session(robot)
    if session is not None and session.operator_id == user.pk:
        _end(session, "released")
        _queue(robot, user, RobotCommand.Kind.STOP, {})


def end_session(robot: Robot, reason: str) -> None:
    session = active_session(robot)
    if session is not None:
        _end(session, reason)


def _owned_session(robot: Robot, user) -> ControlSession:
    session = active_session(robot)
    if session is None or session.operator_id != user.pk:
        raise ControlError(_("Сначала возьмите управление."))
    return session


def _touch(session: ControlSession) -> None:
    # At most one write per second per session.
    if (timezone.now() - session.last_seen_at).total_seconds() >= 1:
        ControlSession.objects.filter(pk=session.pk).update(last_seen_at=timezone.now())


# Movement --------------------------------------------------------------------


def _velocity_key(robot_id: int) -> str:
    return f"robot:{robot_id}:velocity"


def _clamp(value, limit: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if value != value:  # NaN
        return 0.0
    return max(-limit, min(limit, value))


def drive(robot: Robot, user, vx, vy, vyaw) -> dict:
    """Set the desired velocity; an all-zero call doubles as the operator heartbeat."""
    session = _owned_session(robot, user)
    reason = block_reason(robot)
    if reason:
        cache.delete(_velocity_key(robot.pk))
        raise ControlError(reason)
    _touch(session)
    command = {
        "vx": round(_clamp(vx, robot.max_speed), 3),
        "vy": round(_clamp(vy, robot.max_speed), 3),
        "vyaw": round(_clamp(vyaw, MAX_YAW_RATE), 3),
        "at": time.time(),
        "session": session.pk,
    }
    cache.set(_velocity_key(robot.pk), command, timeout=max(2, int(ttl_seconds()) + 1))
    return command


# Commands --------------------------------------------------------------------


def _queue(robot: Robot, user, kind: str, payload: dict) -> RobotCommand:
    return RobotCommand.objects.create(robot=robot, kind=kind, payload=payload, created_by=user)


def command(robot: Robot, user, kind: str, *, clip: str = "", request=None) -> RobotCommand:
    if kind not in RobotCommand.Kind.values:
        raise ControlError(_("Неизвестная команда."))
    payload = {}
    if kind in (RobotCommand.Kind.ESTOP, RobotCommand.Kind.STOP):
        # Always accepted: stopping must never depend on who holds control.
        cache.delete(_velocity_key(robot.pk))
    else:
        session = _owned_session(robot, user)
        reason = block_reason(robot)
        if reason:
            raise ControlError(reason)
        _touch(session)
        if kind == RobotCommand.Kind.PLAY_CLIP:
            if not robot.has_speaker:
                raise ControlError(_("У робота нет динамика."))
            if clip not in AUDIO_CLIPS:
                raise ControlError(_("Неизвестное объявление."))
            payload = {"clip": clip}
    cmd = _queue(robot, user, kind, payload)
    log_action(f"robot.command.{kind}", request=request, actor=user, target=f"robot:{robot.pk}", details=clip)
    return cmd


# Bridge side -----------------------------------------------------------------


def bridge_poll(robot: Robot) -> dict:
    """What the bridge should do now. Called about ten times a second."""
    now = timezone.now()
    reason = block_reason_for_bridge(robot)
    session = active_session(robot)
    velocity = cache.get(_velocity_key(robot.pk))
    fresh = (
        velocity is not None
        and session is not None
        and velocity.get("session") == session.pk
        and time.time() - velocity["at"] <= ttl_seconds()
        and not reason
    )
    # Expire commands nobody picked up in time; a late "stand up" must not surprise anyone.
    RobotCommand.objects.filter(
        robot=robot, delivered_at__isnull=True, created_at__lt=now - timedelta(seconds=COMMAND_LIFETIME_SECONDS)
    ).update(delivered_at=now, finished_at=now, ok=False, error="expired")
    pending = list(RobotCommand.objects.filter(robot=robot, delivered_at__isnull=True).order_by("created_at")[:10])
    # Emergency stop jumps the queue.
    pending.sort(key=lambda c: 0 if c.kind == RobotCommand.Kind.ESTOP else 1)
    if pending:
        RobotCommand.objects.filter(pk__in=[c.pk for c in pending]).update(delivered_at=now)
    return {
        "halt": bool(reason),
        "reason": reason,
        "controlled": session is not None,
        "velocity": (
            {"vx": velocity["vx"], "vy": velocity["vy"], "vyaw": velocity["vyaw"]}
            if fresh
            else {"vx": 0.0, "vy": 0.0, "vyaw": 0.0}
        ),
        "ttl_ms": settings.ROBOT_TELEOP_TTL_MS,
        "max_speed": robot.max_speed,
        "commands": [{"id": c.pk, "kind": c.kind, **c.payload} for c in pending],
    }


def block_reason_for_bridge(robot: Robot) -> str:
    """Like block_reason, minus the checks about the bridge's own connection."""
    from apps.emergency.services import active_event

    if not robot.is_active:
        return "inactive"
    if active_event():
        return "emergency"
    return ""


def acknowledge(robot: Robot, command_id, ok: bool, error: str = "") -> bool:
    updated = RobotCommand.objects.filter(robot=robot, pk=command_id, finished_at__isnull=True).update(
        finished_at=timezone.now(), ok=bool(ok), error=(error or "")[:200]
    )
    return bool(updated)


def _frame_key(robot_id: int) -> str:
    return f"robot:{robot_id}:frame"


def save_frame(robot: Robot, data: bytes) -> None:
    cache.set(_frame_key(robot.pk), (time.time(), data), timeout=30)


def latest_frame(robot: Robot):
    """(age_seconds, jpeg_bytes) or None."""
    item = cache.get(_frame_key(robot.pk))
    if not item:
        return None
    at, data = item
    return time.time() - at, data


def status(robot: Robot, user) -> dict:
    session = active_session(robot)
    frame = latest_frame(robot)
    recent = list(robot.commands.select_related("created_by")[:6])
    return {
        "online": is_online(robot),
        "link_ok": robot.link_ok,
        "battery": robot.battery,
        "reported_status": robot.reported_status,
        "bridge": robot.bridge_info,
        "error": robot.last_error,
        "block_reason": block_reason(robot),
        "session": (
            {
                "operator": session.operator.get_full_name() if session.operator else "—",
                "mine": session.operator_id == user.pk,
                "since": session.started_at.isoformat(),
            }
            if session
            else None
        ),
        "frame_age": round(frame[0], 1) if frame else None,
        "max_speed": robot.max_speed,
        "commands": [
            {
                "kind": str(c.get_kind_display()),
                "clip": str(AUDIO_CLIPS.get(c.payload.get("clip"), "")),
                "at": timezone.localtime(c.created_at).strftime("%H:%M:%S"),
                "state": "error" if c.ok is False else ("done" if c.ok else ("sent" if c.delivered_at else "queued")),
                "error": c.error,
            }
            for c in recent
        ],
    }
