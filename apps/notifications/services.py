"""Staff notifications about incidents.

Messages carry only operational data (number, category, priority, place,
time, link). Descriptions, phone numbers and other personal or medical
details stay in the dispatcher panel.
"""

import functools
import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import Role
from apps.incidents.models import Incident

from . import telegram
from .models import Notification

logger = logging.getLogger("qorgau.notifications")


def dispatcher_url(incident: Incident) -> str:
    return settings.BASE_URL + reverse("incidents:detail", kwargs={"code": incident.code})


def build_incident_message(incident: Incident, heading: str) -> str:
    created = timezone.localtime(incident.created_at)
    return "\n".join(
        [
            heading,
            "",
            _("Номер: %(code)s") % {"code": incident.code},
            _("Категория: %(v)s") % {"v": incident.get_category_display()},
            _("Приоритет: %(v)s") % {"v": incident.get_priority_display()},
            _("Место: %(v)s") % {"v": incident.location_label},
            _("Поступило: %(v)s") % {"v": created.strftime("%d.%m.%Y %H:%M")},
            "",
            dispatcher_url(incident),
        ]
    )


def new_incident_recipients(incident: Incident):
    User = get_user_model()
    return User.objects.filter(is_active=True, on_duty=True).filter(
        Q(role=incident.responsible_role) | Q(role=Role.DISPATCHER) | Q(pk=incident.assigned_to_id)
    ).distinct()


def never_fail(func):
    """Notifications must never break incident handling: log and continue."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            func(*args, **kwargs)
        except Exception:
            logger.exception("Notification step %s failed", func.__name__)

    return wrapper


@never_fail
def notify_new_incident(incident_id: int) -> None:
    incident = Incident.objects.select_related("zone__floor__building").get(pk=incident_id)
    text = build_incident_message(incident, _("Новое обращение QORGAU 360"))
    _queue(incident, new_incident_recipients(incident), text)


@never_fail
def notify_police(incident_id: int) -> None:
    from apps.incidents.services import police_on_duty

    incident = Incident.objects.select_related("zone__floor__building").get(pk=incident_id)
    _queue(incident, police_on_duty(), build_incident_message(incident, _("Диспетчер просит участие участкового")))


@never_fail
def notify_police_silent(incident_id: int) -> None:
    incident = Incident.objects.select_related("zone__floor__building").get(pk=incident_id)
    recipients = get_user_model().objects.filter(
        is_active=True, on_duty=True, role__in=[Role.SECURITY, Role.DISPATCHER]
    )
    _queue(incident, recipients, build_incident_message(incident, _("Участковый не ответил, нужна проверка на месте")))


@never_fail
def notify_overdue(incident_id: int) -> None:
    """A new incident was not accepted in time: alert coordinators and the whole on-duty team."""
    incident = Incident.objects.select_related("zone__floor__building").get(pk=incident_id)
    recipients = get_user_model().objects.filter(is_active=True, on_duty=True).filter(
        Q(role__in=[Role.DISPATCHER, Role.ADMIN]) | Q(role=incident.responsible_role)
    )
    minutes = max(1, settings.ACCEPT_DEADLINE_SECONDS // 60)
    heading = _("Обращение не принято за %(n)s мин, нужна реакция") % {"n": minutes}
    _queue(incident, recipients, build_incident_message(incident, heading))


@never_fail
def notify_assignment(incident_id: int, assignee_id: int) -> None:
    incident = Incident.objects.select_related("zone__floor__building").get(pk=incident_id)
    text = build_incident_message(incident, _("Вы назначены ответственным"))
    _queue(incident, get_user_model().objects.filter(pk=assignee_id, is_active=True), text)


# Seconds to wait before attempt 2, 3, 4... A failed message is retried by the
# background worker (python manage.py qorgau_worker), not by the request.
RETRY_DELAYS = (30, 120, 600)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
# A PENDING notification older than this was lost (process restart): retry it.
STALE_PENDING_SECONDS = 120


def _queue(incident: Incident | None, recipients, text: str, emergency_event=None) -> None:
    notifications = []
    for user in recipients:
        if not user.telegram_chat_id:
            continue
        status = Notification.Status.PENDING if telegram.is_configured() else Notification.Status.SKIPPED
        notifications.append(
            Notification.objects.create(
                incident=incident, emergency_event=emergency_event, recipient=user, status=status, text=text
            )
        )
    pending = [n.pk for n in notifications if n.status == Notification.Status.PENDING]
    if not pending:
        return
    if settings.TELEGRAM_SEND_ASYNC:
        threading.Thread(target=_deliver, args=(pending,), daemon=True).start()
    else:
        _deliver(pending)


def _deliver(notification_ids: list[int], *_legacy) -> None:
    try:
        for notification in Notification.objects.select_related("recipient", "incident").filter(
            pk__in=notification_ids
        ):
            deliver_one(notification)
    finally:
        if settings.TELEGRAM_SEND_ASYNC:
            close_old_connections()


def deliver_one(notification: Notification) -> None:
    """One delivery attempt. Failures are recorded, never raised."""
    now = timezone.now()
    notification.attempts += 1
    recipient = notification.recipient
    if recipient is None or not recipient.is_active or not recipient.telegram_chat_id:
        notification.status = Notification.Status.SKIPPED
        notification.next_attempt_at = None
        notification.save(update_fields=["status", "attempts", "next_attempt_at"])
        return
    try:
        telegram.send_message(
            recipient.telegram_chat_id,
            notification.text,
            _("Открыть в панели"),
            _button_url(notification),
        )
    except telegram.TelegramError as exc:
        notification.status = Notification.Status.FAILED
        notification.error = str(exc)[:300]
        if exc.retryable and notification.attempts < MAX_ATTEMPTS:
            delay = max(RETRY_DELAYS[notification.attempts - 1], exc.retry_after or 0)
            notification.next_attempt_at = now + timedelta(seconds=delay)
        else:
            notification.next_attempt_at = None
        logger.warning(
            "Telegram delivery failed for notification %s (attempt %s): %s",
            notification.pk, notification.attempts, exc,
        )
    else:
        notification.status = Notification.Status.SENT
        notification.sent_at = now
        notification.error = ""
        notification.next_attempt_at = None
    notification.save(update_fields=["status", "error", "sent_at", "attempts", "next_attempt_at"])


def _button_url(notification: Notification) -> str:
    if notification.incident_id:
        return dispatcher_url(notification.incident)
    if notification.emergency_event_id:
        return settings.BASE_URL + reverse("emergency:control")
    return settings.BASE_URL + reverse("iot:dashboard")


@never_fail
def notify_device_alert(alert_id: int) -> None:
    """Sensor alarm without an incident (vibration, heat): dispatchers decide what to do."""
    from apps.iot.models import DeviceAlert

    alert = DeviceAlert.objects.select_related("device__zone__floor__building").get(pk=alert_id)
    device = alert.device
    lines = [
        _("Датчик: %(text)s") % {"text": alert.text},
        "",
        _("Устройство: %(v)s") % {"v": device.name} + (" " + _("(симулятор)") if device.is_simulated else ""),
        _("Место: %(v)s") % {"v": device.zone.full_location},
        _("Значение: %(v)s") % {"v": alert.value},
        "",
        settings.BASE_URL + reverse("iot:dashboard"),
    ]
    recipients = get_user_model().objects.filter(
        is_active=True, on_duty=True, role__in=[Role.DISPATCHER, Role.ADMIN, Role.SECURITY]
    )
    _queue(None, recipients, "\n".join(lines))


@never_fail
def notify_emergency(event_id: int, started: bool) -> None:
    """Tell every on-duty staff member that emergency mode was switched on or off."""
    from apps.emergency.models import EmergencyEvent

    event = EmergencyEvent.objects.get(pk=event_id)
    moment = timezone.localtime(event.started_at if started else event.ended_at)
    heading = _("Включён: %(title)s") % {"title": event.title} if started else _("Завершён: %(title)s") % {"title": event.title}
    lines = [heading, "", _("Время: %(v)s") % {"v": moment.strftime("%d.%m.%Y %H:%M")}]
    if event.is_drill:
        lines.append(_("Это учения, а не реальная ЧС."))
    if started and event.note:
        lines.append(event.note[:300])
    lines += ["", settings.BASE_URL + reverse("emergency:control")]
    recipients = get_user_model().objects.filter(is_active=True, on_duty=True).exclude(role=Role.STUDENT)
    _queue(None, recipients, "\n".join(lines), emergency_event=event)


def retry_failed_notifications(limit: int = 50) -> int:
    """Background job: retry due failures and deliveries lost by a restart."""
    if not telegram.is_configured():
        return 0
    now = timezone.now()
    stale = now - timedelta(seconds=STALE_PENDING_SECONDS)
    due = Notification.objects.filter(
        Q(status=Notification.Status.FAILED, next_attempt_at__lte=now)
        | Q(status=Notification.Status.PENDING, created_at__lt=stale, attempts=0)
    ).values_list("pk", flat=True)[:limit]
    done = 0
    for pk in list(due):
        # Claim the row so that two workers never send the same message twice.
        claimed = Notification.objects.filter(pk=pk).filter(
            Q(status=Notification.Status.FAILED, next_attempt_at__lte=now)
            | Q(status=Notification.Status.PENDING, attempts=0)
        ).update(status=Notification.Status.PENDING, next_attempt_at=None)
        if not claimed:
            continue
        notification = Notification.objects.select_related("recipient", "incident").get(pk=pk)
        deliver_one(notification)
        done += 1
    return done
