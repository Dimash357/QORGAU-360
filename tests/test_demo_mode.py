from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role
from apps.emergency.models import EmergencyEvent, SafetyCheckin
from apps.incidents.models import Incident, Priority, RobotMission
from apps.iot.models import Device, DeviceAlert, DeviceKind
from apps.robots.models import Robot

from .factories import CleanCacheMixin, login, make_campus, make_user


@override_settings(DEMO_MODE=True)
class DemoModeTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("dispatcher", Role.DISPATCHER)
        self.client = login(self.dispatcher)
        Device.objects.create(name="Vib", kind=DeviceKind.VIBRATION, zone=self.campus["room"], is_simulated=True)
        Robot.objects.create(name="R1", code="r1", base_zone=self.campus["corridor"])

    def act(self, action):
        return self.client.post(reverse("demo_action", args=[action]))

    @override_settings(DEMO_MODE=False)
    def test_hidden_outside_demo_mode(self):
        self.assertEqual(self.client.get(reverse("demo")).status_code, 404)
        self.assertEqual(self.act("drill").status_code, 404)
        self.assertFalse(EmergencyEvent.objects.exists())

    def test_coordinators_only(self):
        for role in (Role.SECURITY, Role.MEDICAL, Role.POLICE, Role.STUDENT):
            client = login(make_user(f"u-{role}", role))
            self.assertEqual(client.get(reverse("demo")).status_code, 403, role)
            self.assertEqual(client.post(reverse("demo_action", args=["drill"])).status_code, 403, role)
        self.assertFalse(EmergencyEvent.objects.exists())
        self.assertEqual(self.client.get(reverse("demo")).status_code, 200)

    def test_get_does_not_act(self):
        self.assertEqual(self.client.get(reverse("demo_action", args=["drill"])).status_code, 405)
        self.assertEqual(self.act("call-101").status_code, 404)

    def test_full_scenario(self):
        self.act("report")
        incident = Incident.objects.get()
        self.assertTrue(incident.is_demo)
        self.assertEqual(incident.priority, Priority.CRITICAL)  # "потерял сознание" — rule-based, no model needed
        page = self.client.get(reverse("demo"))
        self.assertContains(page, incident.code)
        self.assertContains(page, "/t/")  # tracking link kept for this browser only

        self.act("vibration")
        self.assertEqual(DeviceAlert.objects.count(), 1)
        self.assertFalse(EmergencyEvent.objects.exists())  # vibration never declares an emergency

        self.act("drill")
        event = EmergencyEvent.objects.get()
        self.assertTrue(event.is_drill)
        self.assertTrue(event.is_demo)

        self.act("checkins")
        self.assertEqual(SafetyCheckin.objects.filter(event=event).count(), 14)
        help_incident = Incident.objects.get(emergency_event=event)
        self.assertTrue(help_incident.is_demo)


        response = self.act("finish")
        self.assertRedirects(response, reverse("emergency:report", args=[event.pk]))
        event.refresh_from_db()
        self.assertIsNotNone(event.ended_at)

        # With robots switched off (the default): no demo action, no mission, no page.
        with override_settings(ROBOTS_ENABLED=False):
            self.assertEqual(self.act("robot").status_code, 404)
            self.assertFalse(RobotMission.objects.exists())
            self.assertEqual(self.client.get("/dispatch/robots/").status_code, 404)
            self.assertNotContains(self.client.get(reverse("demo")), "/dispatch/robots/")

    def test_never_touches_real_emergency(self):
        real = EmergencyEvent.objects.create(started_by=self.dispatcher, is_drill=False)
        self.act("checkins")
        self.act("finish")
        real.refresh_from_db()
        self.assertIsNone(real.ended_at)
        self.assertFalse(SafetyCheckin.objects.exists())
        self.assertContains(self.client.get(reverse("demo")), "реальный режим ЧС")
