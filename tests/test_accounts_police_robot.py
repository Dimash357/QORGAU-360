from django.test import override_settings
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.incidents.models import Incident

from .factories import CleanCacheMixin, login, make_campus, make_incident, make_user


class ReporterAccountTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("incidents:report", kwargs={"token": make_campus()["qr"].token})

    def test_anonymous_cannot_report_but_sees_emergency_numbers(self):
        self.assertContains(self.client.get(self.url), "tel:112")
        self.assertEqual(self.client.post(self.url, {"category": "medical"}).status_code, 403)
        self.assertFalse(Incident.objects.exists())

    def test_account_without_surname_cannot_report(self):
        client = login(make_user("nameless", Role.STUDENT))
        self.assertEqual(client.post(self.url, {"category": "medical"}).status_code, 403)
        self.assertFalse(Incident.objects.exists())


class PoliceAndRobotTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.zone = make_campus()["room"]
        self.dispatcher = login(make_user("disp"))
        self.incident = make_incident(self.zone, "security")

    def url(self, name, incident=None):
        return reverse(f"incidents:{name}", kwargs={"code": (incident or self.incident).code})

    def test_police_sees_only_handed_over_incidents(self):
        officer = login(make_user("officer", Role.POLICE))
        self.assertEqual(officer.get(self.url("detail")).status_code, 404)
        self.dispatcher.post(self.url("police_handoff"))
        self.assertEqual(officer.get(self.url("detail")).status_code, 200)
        officer.post(self.url("change_status"), {"status": "accepted"})
        officer.post(self.url("police_ack"))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, "new")
        self.assertIsNotNone(self.incident.police_ack_at)
        self.assertEqual(officer.get(reverse("emergency:control")).status_code, 403)

    def test_handoff_refused_when_police_off_duty(self):
        make_user("officer", Role.POLICE, on_duty=False)
        self.dispatcher.post(self.url("police_handoff"))
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.police_requested_at)

    @override_settings(ROBOTS_ENABLED=True)  # robots are off in this release; code kept inactive
    def test_robot_send_and_release_on_close(self):
        self.dispatcher.post(self.url("robot_send"))
        other = make_incident(self.zone, "medical")
        self.dispatcher.post(self.url("robot_send", other))
        self.assertFalse(other.robot_missions.exists())
        self.dispatcher.post(self.url("change_status"), {"status": "cancelled", "comment": "дубликат"})
        self.assertIsNotNone(self.incident.robot_missions.get().stopped_at)

    def test_robot_not_sent_to_fire(self):
        fire = make_incident(self.zone, "fire")
        self.dispatcher.post(self.url("robot_send", fire))
        self.assertFalse(fire.robot_missions.exists())

    def test_silent_police_escalates_once(self):
        make_user("officer", Role.POLICE)
        self.dispatcher.post(self.url("police_handoff"))
        self.assertNotContains(self.dispatcher.get(reverse("incidents:feed")), "Участковый не отвечает")
        Incident.objects.filter(pk=self.incident.pk).update(police_requested_at=timezone.now() - timedelta(minutes=3))
        for _ in range(2):
            self.assertContains(self.dispatcher.get(reverse("incidents:feed")), "Участковый не отвечает")
        self.assertEqual(self.incident.events.filter(text="Участковый не ответил вовремя").count(), 1)

    def test_duty_button(self):
        officer = make_user("officer", Role.POLICE)
        login(officer).post(reverse("accounts:duty"), {"on_duty": "0"})
        officer.refresh_from_db()
        self.assertFalse(officer.on_duty)
        self.assertEqual(self.dispatcher.post(reverse("accounts:duty"), {"on_duty": "0"}).status_code, 403)
