import json
import urllib.error
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role
from apps.incidents.models import Incident
from apps.notifications.models import Notification

from .factories import CleanCacheMixin, make_campus, make_user, report_payload


class FakeResponse:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@override_settings(TELEGRAM_SEND_ASYNC=False, BASE_URL="https://qorgau.example")
class TelegramNotificationTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.medic = make_user("medic", Role.MEDICAL, telegram_chat_id="1001")
        self.guard = make_user("guard", Role.SECURITY, telegram_chat_id="2002")
        self.url = reverse("incidents:report", kwargs={"token": self.campus["qr"].token})

    def submit(self):
        payload = report_payload(
            self.client, self.url, zone=self.campus["room"].pk,
            description="Диабет, потеря сознания", contact_phone="+7 700 111 22 33",
        )
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url, payload)
        self.assertEqual(response.status_code, 302)
        return Incident.objects.get()

    @override_settings(TELEGRAM_BOT_TOKEN="")
    def test_without_token_incident_is_saved_and_delivery_skipped(self):
        incident = self.submit()
        notification = Notification.objects.get(incident=incident)
        self.assertEqual(notification.recipient, self.medic)
        self.assertEqual(notification.status, Notification.Status.SKIPPED)

    @override_settings(TELEGRAM_BOT_TOKEN="123:test")
    def test_message_contains_operational_data_only(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse({"ok": True, "result": {}})) as urlopen:
            incident = self.submit()
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["chat_id"], "1001")  # medical team only, not security
        text = payload["text"]
        for expected in (incident.code, "Медицинская помощь", "Высокий", "Аудитория 101", "https://qorgau.example/dispatch/incidents/"):
            self.assertIn(expected, text)
        self.assertNotIn("Диабет", text)
        self.assertNotIn("700 111", text)
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["url"], f"https://qorgau.example/dispatch/incidents/{incident.code}/")
        self.assertEqual(Notification.objects.get().status, Notification.Status.SENT)

    @override_settings(TELEGRAM_BOT_TOKEN="123:test")
    def test_telegram_outage_does_not_block_reports(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            incident = self.submit()
        notification = Notification.objects.get(incident=incident)
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertNotIn("123:test", notification.error)

    @override_settings(TELEGRAM_BOT_TOKEN="123:test")
    def test_unexpected_error_is_contained(self):
        with mock.patch("apps.notifications.services._queue", side_effect=RuntimeError("boom")), \
                self.assertLogs("qorgau.notifications", level="ERROR"):
            incident = self.submit()
        self.assertEqual(incident.status, "new")
