from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role
from apps.emergency import services
from apps.emergency.models import EmergencyEvent, SafetyCheckin
from apps.incidents.models import Category
from apps.notifications.models import Notification

from .factories import PASSWORD, CleanCacheMixin, login, make_campus, make_user


class EmergencyModeTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("disp", Role.DISPATCHER)
        self.client_disp = login(self.dispatcher)

    def test_drill_needs_no_password_and_is_labelled_as_drill(self):
        self.client_disp.post(reverse("emergency:activate"), {"is_drill": "on", "kind": "fire"})
        event = EmergencyEvent.objects.get()
        self.assertEqual(event.kind, EmergencyEvent.Kind.FIRE)
        self.assertTrue(event.is_drill)
        page = Client().get(reverse("emergency:public"))
        self.assertContains(page, "Учебная тревога: пожар")
        self.assertContains(page, 'data-emergency-banner="drill"')
        self.assertContains(page, 'data-instructions="fire"')

    def test_real_event_requires_password(self):
        self.client_disp.post(reverse("emergency:activate"), {"kind": "earthquake", "password": "wrong"})
        self.assertFalse(EmergencyEvent.objects.exists())
        self.client_disp.post(reverse("emergency:activate"), {"kind": "earthquake", "password": PASSWORD})
        event = EmergencyEvent.objects.get()
        self.assertFalse(event.is_drill)
        self.assertContains(Client().get(reverse("home")), 'data-emergency-banner="real"')

    def test_service_refuses_non_coordinators(self):
        with self.assertRaises(services.EmergencyError):
            services.activate(make_user("guard", Role.SECURITY), is_drill=True)
        self.assertFalse(EmergencyEvent.objects.exists())

    def test_unknown_kind_falls_back_safely(self):
        self.client_disp.post(reverse("emergency:activate"), {"is_drill": "on", "kind": "tsunami"})
        self.assertFalse(EmergencyEvent.objects.exists())

    def test_need_help_category_follows_kind(self):
        services.activate(self.dispatcher, is_drill=True, kind=EmergencyEvent.Kind.FIRE)
        Client().post(reverse("emergency:public"), {"status": "need_help", "zone": self.campus["room"].pk})
        checkin = SafetyCheckin.objects.get()
        self.assertEqual(checkin.incident.category, Category.FIRE)

    def test_floor_summary_and_final_report(self):
        event = services.activate(self.dispatcher, is_drill=True, note="Точка сбора у входа")
        Client().post(reverse("emergency:public"), {"status": "safe", "zone": self.campus["room"].pk})
        Client().post(reverse("emergency:public"), {"status": "need_help", "zone": self.campus["room"].pk})
        Client().post(reverse("emergency:public"), {"status": "safe"})
        summary = services.emergency_summary()
        rows = {row["floor"]: row for row in summary["floors"]}
        self.assertEqual(rows[1]["safe"], 1)
        self.assertEqual(rows[1]["need_help"], 1)
        self.assertEqual(rows[None]["safe"], 1)

        response = self.client_disp.post(reverse("emergency:deactivate"), {"conclusion": "Все вышли, пострадавших нет"})
        self.assertRedirects(response, reverse("emergency:report", kwargs={"pk": event.pk}))
        report = self.client_disp.get(reverse("emergency:report", kwargs={"pk": event.pk}))
        self.assertContains(report, "Все вышли, пострадавших нет")
        self.assertContains(report, "Учения")
        self.assertContains(report, "Режим выключен")
        self.assertContains(report, "ещё не закрыто")  # the help incident is still open
        history = self.client_disp.get(reverse("emergency:history"))
        self.assertContains(history, event.title)

    def test_report_not_available_to_students_or_police(self):
        event = services.activate(self.dispatcher, is_drill=True)
        for role in (Role.STUDENT, Role.POLICE):
            client = login(make_user(f"u-{role}", role, last_name="X"))
            self.assertEqual(client.get(reverse("emergency:report", kwargs={"pk": event.pk})).status_code, 403)

    @override_settings(TELEGRAM_BOT_TOKEN="123:test", TELEGRAM_SEND_ASYNC=False)
    def test_staff_notified_on_start_and_end_but_not_students(self):
        medic = make_user("medic", Role.MEDICAL, telegram_chat_id="1")
        make_user("student", Role.STUDENT, telegram_chat_id="2")
        with mock.patch("apps.notifications.telegram.send_message") as send:
            with self.captureOnCommitCallbacks(execute=True):
                services.activate(self.dispatcher, is_drill=True)
            with self.captureOnCommitCallbacks(execute=True):
                services.deactivate(self.dispatcher)
        self.assertEqual(send.call_count, 2)
        self.assertIn("учения", send.call_args_list[0].args[1].lower())
        self.assertEqual(set(Notification.objects.values_list("recipient", flat=True)), {medic.pk})
