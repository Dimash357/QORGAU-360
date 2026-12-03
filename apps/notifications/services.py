"""Staff notifications about incidents.

Messages carry only operational data (number, category, priority, place,
time, link). Descriptions, phone numbers and other personal or medical
details stay in the dispatcher panel.
"""

import functools
import logging
import threading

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
def notify_assignment(incident_id: int, assignee_id: int) -> None:
    incident = Incident.objects.select_related("zone__floor__building").get(pk=incident_id)
    text = build_incident_message(incident, _("Вы назначены ответственным"))
    _queue(incident, get_user_model().objects.filter(pk=assignee_id, is_active=True), text)


def _queue(incident: Incident, recipients, text: str) -> None:
    notifications = []
    for user in recipients:
        if not user.telegram_chat_id:
            continue
        status = Notification.Status.PENDING if telegram.is_configured() else Notification.Status.SKIPPED
        notifications.append(Notification.objects.create(incident=incident, recipient=user, status=status))
    pending = [n.pk for n in notifications if n.status == Notification.Status.PENDING]
    if not pending:
        return
    button_url = dispatcher_url(incident)
    if settings.TELEGRAM_SEND_ASYNC:
        threading.Thread(target=_deliver, args=(pending, text, button_url), daemon=True).start()
    else:
        _deliver(pending, text, button_url)


def _deliver(notification_ids: list[int], text: str, button_url: str) -> None:
    try:
        for notification in Notification.objects.select_related("recipient").filter(pk__in=notification_ids):
            try:
                telegram.send_message(
                    notification.recipient.telegram_chat_id, text, _("Открыть в панели"), button_url
                )
            except telegram.TelegramError as exc:
                notification.status = Notification.Status.FAILED
                notification.error = str(exc)[:300]
                logger.warning("Telegram delivery failed for notification %s: %s", notification.pk, exc)
            else:
                notification.status = Notification.Status.SENT
                notification.sent_at = timezone.now()
            notification.save(update_fields=["status", "error", "sent_at"])
    finally:
        if settings.TELEGRAM_SEND_ASYNC:
            close_old_connections()
