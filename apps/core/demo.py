"""Demo scenario for a 3–5 minute presentation.

Every action goes through the same services as real use, but only on demo data:
incidents and emergency events are marked is_demo, sensors are simulated ones,
and the robot is the simulator. Nothing here contacts emergency services (101/102/103):
the system has no such integration at all. Staff notifications go only to the
Telegram chats of demo accounts, and only if a bot token is configured.
"""

import secrets
import urllib.request

from django.conf import settings
from django.db import transaction

from apps.accounts.models import User
from apps.campus.models import QRCode
from apps.emergency import services as emergency_services
from apps.emergency.models import EmergencyEvent, SafetyCheckin
from apps.incidents import ai
from apps.incidents import services as incident_services
from apps.incidents.models import ACTIVE_STATUSES, Category, Incident
from apps.iot import simulator

DEMO_REPORT = "Студент потерял сознание у входа, дышит тяжело. Сидим рядом."
DRILL_NOTE = "Демонстрационная учебная тревога"


class DemoError(Exception):
    pass


def demo_qr() -> QRCode | None:
    """The QR sticker in the 1st-floor lobby (from seed_demo), else any active one."""
    codes = QRCode.objects.filter(is_active=True).select_related("zone__floor")
    return codes.filter(zone__floor__number=1, zone__name__icontains="вестибюль").first() or codes.order_by("pk").first()


def latest_demo_incident() -> Incident | None:
    return Incident.objects.filter(is_demo=True, description=DEMO_REPORT).order_by("-created_at").first()


def create_report(request) -> Incident:
    qr = demo_qr()
    if qr is None:
        raise DemoError("Нет QR-кодов. Выполните: python manage.py seed_demo")
    student = User.objects.filter(username="student", is_demo=True).first()
    token = secrets.token_urlsafe(24)
    incident = incident_services.create_incident(
        category=Category.MEDICAL, zone=qr.zone, qr_code=qr, location_confirmed=True,
        description=DEMO_REPORT, reporter=student, tracking_token=token, request=request,
    ).incident
    # Only the person who reported knows the tracking link; keep it in this browser session for step 7.
    request.session["demo_track"] = token
    Incident.objects.filter(pk=incident.pk).update(is_demo=True)
    incident.refresh_from_db()
    return incident


def iot_anomaly(kind: str):
    if kind not in ("vibration", "smoke"):
        raise DemoError("Неизвестная аномалия")
    try:
        return simulator.trigger_anomaly(kind)
    except ValueError:
        raise DemoError("Нет симулированных датчиков. Выполните: python manage.py seed_demo") from None


def start_drill(actor, request) -> EmergencyEvent:
    """Always a drill: the demo page cannot start a real emergency."""
    with transaction.atomic():
        event = emergency_services.activate(
            actor, is_drill=True, kind=EmergencyEvent.Kind.FIRE, note=DRILL_NOTE, request=request
        )
        event.is_demo = True
        event.save(update_fields=["is_demo"])
    return event


def simulate_checkins(request, count: int = 14) -> int:
    """Anonymous check-ins from simulated phones on several floors; one asks for help."""
    event = EmergencyEvent.objects.active().first()
    if event is None:
        raise DemoError("Сначала включите учебную тревогу (шаг 9).")
    if not event.is_drill:
        raise DemoError("Идёт реальный режим ЧС: симуляция отметок отключена.")
    zones = [q.zone for q in QRCode.objects.filter(is_active=True).select_related("zone").order_by("pk")[:20]]
    if not zones:
        raise DemoError("Нет зон с QR-кодами.")
    for n in range(count):
        status = SafetyCheckin.Status.NEED_HELP if n == count - 1 else SafetyCheckin.Status.SAFE
        emergency_services.record_checkin(
            event, status=status, zone=zones[n % len(zones)], device_token=secrets.token_urlsafe(16), request=request
        )
    Incident.objects.filter(emergency_event=event).update(is_demo=True)
    return count


def send_robot(actor, request) -> Incident:
    """After the drill: the robot goes to an open demo call. During emergency mode it is blocked, as always."""
    candidates = list(
        Incident.objects.filter(is_demo=True, status__in=ACTIVE_STATUSES, zone__isnull=False)
        .order_by("-created_at")[:10]
    )
    if not candidates:
        raise DemoError("Нет открытого демо-обращения: выполните шаг 2.")
    reasons = []
    for target in candidates:
        reason = incident_services.robot_block_reason(target)
        if not reason:
            incident_services.send_robot(target, actor, request=request)
            return target
        reasons.append(str(reason))
    raise DemoError(reasons[0])


def finish_drill(actor, request) -> EmergencyEvent:
    event = EmergencyEvent.objects.active().first()
    if event is None or not event.is_drill or not event.is_demo:
        raise DemoError("Демо-тревога не включена.")
    return emergency_services.deactivate(
        actor, conclusion="Демонстрация завершена: оповещение, отметки и сводка по этажам сработали.", request=request
    )


def readiness() -> list[dict]:
    """What works offline. Each check says which fallback takes over."""
    from apps.core.worker import last_heartbeat

    telegram = bool(settings.TELEGRAM_BOT_TOKEN)
    ollama = _ollama_up()
    worker = last_heartbeat() is not None
    return [
        {
            "ok": True, "label": "Сайт и база данных",
            "text": "Работают локально, интернет для сценария не нужен.",
        },
        {
            "ok": telegram, "label": "Уведомления в Telegram",
            "text": "Бот настроен." if telegram else "Бот не настроен: уведомления видны в карточке обращения и на пульте.",
        },
        {
            "ok": ollama, "label": "Локальная модель (Ollama)",
            "text": "Доступна, ИИ даст подсказку." if ollama
            else "Недоступна: приоритет поднимут правила по ключевым словам — без сети.",
        },
        {
            "ok": worker, "label": "Фоновые задачи",
            "text": "Работают: эскалации, повтор уведомлений, симуляторы." if worker
            else "Не запускались: страницы откроются, но датчики и робот не будут двигаться сами.",
        },
    ]


def _ollama_up() -> bool:
    if not settings.AI_PRIORITY or not ai.is_local_url(settings.OLLAMA_URL):
        return False
    try:
        with urllib.request.urlopen(f"{settings.OLLAMA_URL}/api/tags", timeout=0.8):  # nosec B310 - local http(s) only
            return True
    except Exception:
        return False


def state() -> dict:
    event = EmergencyEvent.objects.active().first()
    return {
        "qr": demo_qr(),
        "incident": latest_demo_incident(),
        "event": event,
        "checkins": event.checkins.count() if event else 0,
        "real_emergency": bool(event and not event.is_drill),
    }


