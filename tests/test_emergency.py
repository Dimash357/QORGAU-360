from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role
from apps.emergency.models import BlockedPassage, EmergencyEvent, SafetyCheckin
from apps.incidents.models import Category, Incident

from .factories import CleanCacheMixin, login, make_campus, make_user


class EmergencyModeTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("dispatcher", Role.DISPATCHER)
        self.guard = make_user("guard", Role.SECURITY)

    def activate(self):
        login(self.dispatcher).post(reverse("emergency:activate"), {"is_drill": "on", "note": "Точка сбора у входа"})
        return EmergencyEvent.objects.active().get()

    def test_only_coordinators_switch_mode(self):
        response = login(self.guard).post(reverse("emergency:activate"), {})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(EmergencyEvent.objects.exists())
        self.assertEqual(login(self.guard).get(reverse("emergency:control")).status_code, 200)

    def test_activation_shows_warning_to_students(self):
        self.activate()
        page = Client().get(reverse("incidents:report", kwargs={"token": self.campus["qr"].token}))
        self.assertContains(page, "Учебная тревога")
        self.assertContains(Client().get(reverse("emergency:public")), "Точка сбора у входа")

    def test_checkins_are_counted_once_per_device(self):
        self.activate()
        student = Client()
        student.post(reverse("emergency:public"), {"status": "safe", "zone": self.campus["room"].pk})
        student.post(reverse("emergency:public"), {"status": "safe"})
        Client().post(reverse("emergency:public"), {"status": "safe"})
        self.assertEqual(SafetyCheckin.objects.filter(status="safe").count(), 2)

    def test_need_help_opens_incident_for_dispatcher(self):
        event = self.activate()
        Client().post(reverse("emergency:public"), {"status": "need_help", "zone": self.campus["room"].pk})
        incident = Incident.objects.get()
        self.assertEqual(incident.category, Category.EARTHQUAKE)
        self.assertEqual(incident.emergency_event, event)
        self.assertEqual(incident.zone, self.campus["room"])
        self.assertContains(login(self.dispatcher).get(reverse("incidents:dashboard")), incident.code)

    def test_checkin_without_active_mode_is_ignored(self):
        Client().post(reverse("emergency:public"), {"status": "need_help"})
        self.assertFalse(SafetyCheckin.objects.exists())

    def test_blocked_passage_lifecycle(self):
        event = self.activate()
        client = login(self.dispatcher)
        client.post(reverse("emergency:block"), {"zone": self.campus["corridor"].pk, "note": "завал"})
        passage = BlockedPassage.objects.get(event=event)
        self.assertContains(client.get(reverse("incidents:dashboard")), "zone-blocked")
        client.post(reverse("emergency:unblock", kwargs={"pk": passage.pk}))
        self.assertFalse(BlockedPassage.objects.exists())

    def test_deactivation(self):
        self.activate()
        login(self.dispatcher).post(reverse("emergency:deactivate"))
        self.assertFalse(EmergencyEvent.objects.active().exists())
        self.assertNotContains(Client().get(reverse("home")), "Учебная тревога")
