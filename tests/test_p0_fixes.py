"""Regression tests for the P0 fixes of the final release."""

import json
import urllib.error
from datetime import timedelta
from io import BytesIO
from unittest import mock

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.core.worker import last_heartbeat, run_jobs_once
from apps.incidents import services
from apps.incidents.models import Incident, IncidentEvent, Status
from apps.notifications import services as notify
from apps.notifications.models import Notification

from .factories import PASSWORD, CleanCacheMixin, login, make_campus, make_incident, make_user, report_payload


class ServerSideEscalationTests(CleanCacheMixin, TestCase):
    """Escalation runs in the background worker, with no dispatcher page open."""

    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("disp", Role.DISPATCHER)

    def test_overdue_new_incident_escalated_once_without_any_page(self):
        incident = make_incident(self.campus["room"])
        Incident.objects.filter(pk=incident.pk).update(created_at=timezone.now() - timedelta(minutes=5))
        with self.captureOnCommitCallbacks(execute=True):
            run_jobs_once()
            run_jobs_once()
        incident.refresh_from_db()
        self.assertIsNotNone(incident.overdue_escalated_at)
        self.assertEqual(incident.events.filter(kind=IncidentEvent.Kind.ESCALATED).count(), 1)
        # Escalation only alerts people; it never changes status or priority by itself.
        self.assertEqual(incident.status, Status.NEW)

    def test_fresh_and_accepted_incidents_not_escalated(self):
        fresh = make_incident(self.campus["room"])
        accepted = make_incident(self.campus["room"], category="security")
        services.change_status(accepted, Status.ACCEPTED, self.dispatcher)
        Incident.objects.filter(pk=accepted.pk).update(created_at=timezone.now() - timedelta(minutes=5))
        run_jobs_once()
        self.assertFalse(Incident.objects.filter(overdue_escalated_at__isnull=False).exists())
        self.assertEqual(fresh.events.filter(kind=IncidentEvent.Kind.ESCALATED).count(), 0)

    def test_silent_police_escalated_by_worker(self):
        police = make_user("officer", Role.POLICE)
        incident = make_incident(self.campus["room"], category="security")
        services.hand_to_police(incident, self.dispatcher)
        Incident.objects.filter(pk=incident.pk).update(police_requested_at=timezone.now() - timedelta(minutes=5))
        with self.captureOnCommitCallbacks(execute=True):
            run_jobs_once()
        incident.refresh_from_db()
        self.assertIsNotNone(incident.police_escalated_at)
        self.assertIsNone(incident.police_ack_at)
        self.assertTrue(police.is_active)

    def test_worker_command_once_and_heartbeat(self):
        out = BytesIO()
        call_command("qorgau_worker", "--once", stdout=mock.MagicMock(write=lambda s: out.write(s.encode())))
        self.assertIn(b"escalate_overdue_incidents", out.getvalue())
        self.assertIsNotNone(last_heartbeat())

    def test_failing_job_does_not_stop_others(self):
        with mock.patch("apps.incidents.services.escalate_overdue_incidents", side_effect=RuntimeError("boom")):
            results = run_jobs_once()
        self.assertEqual(results["apps.incidents.services.escalate_overdue_incidents"], "error")
        self.assertIn("apps.notifications.services.retry_failed_notifications", results)


class ConcurrentAcceptTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.medic1 = make_user("medic1", Role.MEDICAL)
        self.medic2 = make_user("medic2", Role.MEDICAL)

    def test_second_accept_of_same_incident_is_refused(self):
        incident = make_incident(self.campus["room"])
        stale_copy = Incident.objects.get(pk=incident.pk)  # read before the first accept was written
        services.change_status(incident, Status.ACCEPTED, self.medic1)
        # Without row locks (SQLite) the second request may still read NEW.
        # The conditional update must refuse it anyway.
        stale_manager = mock.Mock()
        stale_manager.get.return_value = stale_copy
        with mock.patch.object(Incident.objects, "select_for_update", return_value=stale_manager):
            with self.assertRaises(services.WorkflowError):
                services.change_status(stale_copy, Status.ACCEPTED, self.medic2)
        incident.refresh_from_db()
        self.assertEqual(incident.assigned_to, self.medic1)
        self.assertEqual(incident.events.filter(to_status=Status.ACCEPTED).count(), 1)

    def test_accept_keeps_assignee_chosen_by_dispatcher(self):
        dispatcher = make_user("disp", Role.DISPATCHER)
        incident = make_incident(self.campus["room"])
        services.assign(incident, self.medic2, dispatcher)
        services.change_status(incident, Status.ACCEPTED, dispatcher)
        incident.refresh_from_db()
        self.assertEqual(incident.assigned_to, self.medic2)

    def test_second_accept_via_http_shows_message(self):
        incident = make_incident(self.campus["room"])
        url = reverse("incidents:change_status", kwargs={"code": incident.code})
        login(self.medic1).post(url, {"status": Status.ACCEPTED})
        response = login(self.medic2).post(url, {"status": Status.ACCEPTED}, follow=True)
        self.assertEqual(response.status_code, 200)
        incident.refresh_from_db()
        self.assertEqual(incident.assigned_to, self.medic1)


class SessionRevocationTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_user("student1", Role.STUDENT, last_name="Иванов")

    def _logged_in_client(self):
        client = Client()
        self.assertTrue(client.login(username="student1", password=PASSWORD))
        return client

    def test_logout_everywhere_ends_other_devices(self):
        phone, laptop = self._logged_in_client(), self._logged_in_client()
        response = laptop.post(reverse("accounts:logout_everywhere"))
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", phone.get(reverse("home")).wsgi_request.session)
        self.assertFalse(phone.get(reverse("home")).wsgi_request.user.is_authenticated)

    def test_admin_revocation_ends_session(self):
        phone = self._logged_in_client()
        self.assertTrue(phone.get(reverse("home")).wsgi_request.user.is_authenticated)
        admin = make_user("root", Role.ADMIN, is_superuser=True)
        login(admin).post(
            reverse("admin:accounts_user_changelist"),
            {"action": "end_all_sessions", "_selected_action": [self.student.pk]},
        )
        self.assertFalse(phone.get(reverse("home")).wsgi_request.user.is_authenticated)

    def test_new_login_after_revocation_works(self):
        self._logged_in_client().post(reverse("accounts:logout_everywhere"))
        client = self._logged_in_client()
        self.assertTrue(client.get(reverse("home")).wsgi_request.user.is_authenticated)

    def test_logout_everywhere_requires_post(self):
        client = self._logged_in_client()
        self.assertEqual(client.get(reverse("accounts:logout_everywhere")).status_code, 405)


class GuestReportTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.url = reverse("incidents:report", kwargs={"token": self.campus["qr"].token})

    def _guest_payload(self, client, **data):
        response = client.get(self.url + "?guest=1")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Обращение без входа")
        key = response.context["form"]["submission_key"].value()
        payload = {
            "category": "medical", "submission_key": str(key), "website": "", "guest": "1",
            "zone": self.campus["room"].pk,
        }
        payload.update(data)
        return payload

    def test_login_gate_offers_guest_mode_and_numbers(self):
        response = self.client.get(self.url)
        self.assertContains(response, "?guest=1")
        self.assertContains(response, "112")

    def test_guest_can_report_and_track(self):
        client = Client()
        response = client.post(self.url, self._guest_payload(client, contact_phone="+7 700 000 00 00"))
        self.assertEqual(response.status_code, 302)
        incident = Incident.objects.get()
        self.assertTrue(incident.is_guest)
        self.assertIsNone(incident.reporter)
        self.assertEqual(incident.reporter_name, "")
        self.assertEqual(client.get(response["Location"]).status_code, 200)

    @override_settings(GUEST_REPORT_RATE_LIMIT=2)
    def test_guest_reports_have_stricter_limit(self):
        client = Client()
        for _ in range(2):
            self.assertEqual(client.post(self.url, self._guest_payload(client)).status_code, 302)
        response = client.post(self.url, self._guest_payload(client))
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "112", status_code=429)
        self.assertEqual(Incident.objects.count(), 2)

    @override_settings(GUEST_REPORTS_ENABLED=False)
    def test_guest_mode_can_be_disabled(self):
        response = self.client.post(self.url, {"category": "medical", "guest": "1"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Incident.objects.exists())

    def test_logged_in_student_is_not_marked_guest(self):
        client = Client()
        payload = report_payload(client, self.url, zone=self.campus["room"].pk)
        payload["guest"] = "1"
        client.post(self.url, payload)
        incident = Incident.objects.get()
        self.assertFalse(incident.is_guest)
        self.assertIsNotNone(incident.reporter)

    def test_dispatcher_sees_guest_mark(self):
        incident = make_incident(self.campus["room"], is_guest=True)
        response = login(make_user("disp", Role.DISPATCHER)).get(
            reverse("incidents:detail", kwargs={"code": incident.code})
        )
        self.assertContains(response, "личность не подтверждена")


class RelatedReportTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()

    def test_repeat_from_same_place_is_marked_not_rejected(self):
        first = make_incident(self.campus["room"])
        second = make_incident(self.campus["room"])
        self.assertEqual(second.related_to, first)
        self.assertEqual(second.status, Status.NEW)  # still a full incident: help is not blocked

    def test_other_category_place_or_closed_is_not_related(self):
        dispatcher = make_user("disp", Role.DISPATCHER)
        first = make_incident(self.campus["room"])
        self.assertIsNone(make_incident(self.campus["room"], category="security").related_to)
        self.assertIsNone(make_incident(self.campus["corridor"]).related_to)
        services.change_status(first, Status.ACCEPTED, dispatcher)
        services.change_status(first, Status.RESOLVED, dispatcher)
        self.assertIsNone(make_incident(self.campus["room"]).related_to)

    def test_old_report_is_not_related(self):
        first = make_incident(self.campus["room"])
        Incident.objects.filter(pk=first.pk).update(created_at=timezone.now() - timedelta(hours=2))
        self.assertIsNone(make_incident(self.campus["room"]).related_to)

    def test_dispatcher_card_shows_repeat(self):
        first = make_incident(self.campus["room"])
        second = make_incident(self.campus["room"])
        client = login(make_user("disp", Role.DISPATCHER))
        self.assertContains(client.get(reverse("incidents:detail", kwargs={"code": second.code})), first.code)
        self.assertContains(client.get(reverse("incidents:dashboard")), "Возможный повтор")


class HttpError(urllib.error.HTTPError):
    def __init__(self, code, body):
        super().__init__("https://api.telegram.org/botSECRET/sendMessage", code, "err", {}, BytesIO(json.dumps(body).encode()))


class FakeResponse:
    def read(self):
        return json.dumps({"ok": True, "result": {}}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@override_settings(TELEGRAM_SEND_ASYNC=False, TELEGRAM_BOT_TOKEN="123:SECRET", BASE_URL="https://qorgau.example")
class TelegramRetryTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.medic = make_user("medic", Role.MEDICAL, telegram_chat_id="1001")

    def _create(self):
        with self.captureOnCommitCallbacks(execute=True):
            return make_incident(self.campus["room"])

    def test_network_error_is_retried_later_and_then_sent(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            incident = self._create()
        notification = Notification.objects.get(incident=incident)
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertEqual(notification.attempts, 1)
        self.assertIsNotNone(notification.next_attempt_at)
        # Not due yet: nothing is sent.
        with mock.patch("urllib.request.urlopen") as urlopen:
            self.assertEqual(notify.retry_failed_notifications(), 0)
            urlopen.assert_not_called()
        Notification.objects.filter(pk=notification.pk).update(next_attempt_at=timezone.now())
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()):
            self.assertEqual(notify.retry_failed_notifications(), 1)
        notification.refresh_from_db()
        self.assertEqual(notification.status, Notification.Status.SENT)
        self.assertEqual(notification.attempts, 2)

    def test_permanent_error_is_not_retried(self):
        error = HttpError(403, {"ok": False, "description": "Forbidden: bot was blocked by the user"})
        with mock.patch("urllib.request.urlopen", side_effect=error):
            incident = self._create()
        notification = Notification.objects.get(incident=incident)
        self.assertEqual(notification.status, Notification.Status.FAILED)
        self.assertIsNone(notification.next_attempt_at)
        self.assertIn("blocked", notification.error)
        self.assertNotIn("SECRET", notification.error)

    def test_rate_limit_respects_retry_after(self):
        error = HttpError(429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 300}})
        with mock.patch("urllib.request.urlopen", side_effect=error):
            incident = self._create()
        notification = Notification.objects.get(incident=incident)
        self.assertGreaterEqual((notification.next_attempt_at - timezone.now()).total_seconds(), 290)

    def test_gives_up_after_max_attempts(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            incident = self._create()
            notification = Notification.objects.get(incident=incident)
            for _ in range(notify.MAX_ATTEMPTS + 2):
                Notification.objects.filter(pk=notification.pk, next_attempt_at__isnull=False).update(
                    next_attempt_at=timezone.now()
                )
                notify.retry_failed_notifications()
        notification.refresh_from_db()
        self.assertEqual(notification.attempts, notify.MAX_ATTEMPTS)
        self.assertIsNone(notification.next_attempt_at)

    def test_stored_text_has_no_personal_data(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()):
            with self.captureOnCommitCallbacks(execute=True):
                incident = make_incident(
                    self.campus["room"], description="Диабет", contact_phone="+7 700 111 22 33"
                )
        text = Notification.objects.get(incident=incident).text
        self.assertIn(incident.code, text)
        self.assertNotIn("Диабет", text)
        self.assertNotIn("700", text)

    def test_overdue_escalation_notifies_team(self):
        dispatcher = make_user("disp", Role.DISPATCHER, telegram_chat_id="3003")
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()):
            incident = self._create()
            Incident.objects.filter(pk=incident.pk).update(created_at=timezone.now() - timedelta(minutes=5))
            with self.captureOnCommitCallbacks(execute=True):
                services.escalate_overdue_incidents()
        recipients = set(
            Notification.objects.filter(incident=incident, text__contains="не принято").values_list("recipient", flat=True)
        )
        self.assertEqual(recipients, {self.medic.pk, dispatcher.pk})


class MobileLayoutTests(CleanCacheMixin, TestCase):
    def test_segmented_radios_are_positioned_inside_labels(self):
        """sr-only radios inside a non-positioned label caused horizontal scroll at 360 px."""
        make_campus()
        response = login(make_user("disp", Role.DISPATCHER)).get(reverse("incidents:dashboard"))
        self.assertNotContains(response, '<label class="flex-1 justify-center !px-0"><input type="radio"')
        self.assertContains(response, '<label class="relative flex-1 justify-center !px-0"><input type="radio"')


class PermissionMatrixTests(CleanCacheMixin, TestCase):
    """Who may do what with an incident."""

    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.incident = make_incident(self.campus["room"])  # medical
        self.users = {
            "student": make_user("st", Role.STUDENT, last_name="С"),
            "medical": make_user("med", Role.MEDICAL),
            "security": make_user("sec", Role.SECURITY),
            "police": make_user("pol", Role.POLICE),
            "dispatcher": make_user("dis", Role.DISPATCHER),
        }

    def _status(self, who, url_name, data=None, method="post"):
        client = login(self.users[who])
        url = reverse(url_name, kwargs={"code": self.incident.code})
        return getattr(client, method)(url, data or {}).status_code

    def test_detail_visibility(self):
        self.assertEqual(self._status("student", "incidents:detail", method="get"), 403)
        self.assertEqual(self._status("security", "incidents:detail", method="get"), 404)
        self.assertEqual(self._status("police", "incidents:detail", method="get"), 404)
        self.assertEqual(self._status("medical", "incidents:detail", method="get"), 200)
        self.assertEqual(self._status("dispatcher", "incidents:detail", method="get"), 200)

    def test_only_coordinators_manage(self):
        for who in ("medical", "security", "police"):
            self._status(who, "incidents:set_priority", {"priority": "critical"})
            self._status(who, "incidents:robot_send")
        self.incident.refresh_from_db()
        self.assertNotEqual(self.incident.priority, "critical")
        self.assertFalse(self.incident.robot_missions.exists())

    def test_responder_cannot_cancel(self):
        self._status("medical", "incidents:change_status", {"status": Status.CANCELLED, "comment": "ложный"})
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.NEW)

    def test_emergency_activation_is_coordinator_only(self):
        from apps.emergency.models import EmergencyEvent

        for who in ("student", "police"):
            self.assertEqual(login(self.users[who]).get(reverse("emergency:control")).status_code, 403, who)
        for who in ("student", "medical", "security", "police"):
            login(self.users[who]).post(reverse("emergency:activate"), {"is_drill": "on"})
        self.assertFalse(EmergencyEvent.objects.exists())
