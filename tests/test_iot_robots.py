import json
from datetime import timedelta
from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.emergency.models import EmergencyEvent
from apps.incidents import services as incident_services
from apps.incidents.models import Category, Incident, Status
from apps.iot import services, simulator
from apps.iot.models import Device, DeviceAlert, DeviceKind, Reading
from apps.robots import services as robot_services
from apps.robots.models import Robot

from .factories import CleanCacheMixin, login, make_campus, make_incident, make_user


class IotApiTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.device = Device(name="Вибрация 1", kind=DeviceKind.VIBRATION, zone=self.campus["room"])
        self.key = self.device.issue_key()
        self.device.save()
        self.url = reverse("iot:api_telemetry")

    def post(self, payload, key=None):
        return Client().post(
            self.url, data=json.dumps(payload), content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {key or self.key}",
        )

    def test_key_is_stored_hashed(self):
        self.assertNotIn(self.key.split(".")[1], self.device.key_hash)
        self.assertEqual(len(self.device.key_hash), 64)

    def test_valid_telemetry_is_stored_and_marks_online(self):
        response = self.post({"readings": [{"metric": "vibration", "value": 0.01}], "battery": 90})
        self.assertEqual(response.status_code, 202)
        self.device.refresh_from_db()
        self.assertTrue(self.device.is_online)
        self.assertEqual(self.device.battery, 90)
        self.assertEqual(Reading.objects.count(), 1)

    def test_wrong_or_missing_key_rejected(self):
        self.assertEqual(self.post({"readings": []}, key=self.device.key_id + ".wrong").status_code, 401)
        response = Client().post(self.url, data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 401)
        self.device.is_active = False
        self.device.save()
        self.assertEqual(self.post({"readings": []}).status_code, 401)

    def test_invalid_payloads_rejected(self):
        for payload in (
            {"readings": [{"metric": "smoke", "value": 1}]},  # not this device's metric
            {"readings": [{"metric": "vibration", "value": "NaN"}]},
            {"readings": [{"metric": "vibration", "value": 999}]},
            {"readings": [{"metric": "vibration", "value": True}]},
            {"readings": [{"metric": "vibration", "value": 0.1}] * 30},
            {"battery": 150},
            ["not", "an", "object"],
        ):
            self.assertEqual(self.post(payload).status_code, 400, payload)
        self.assertEqual(Reading.objects.count(), 0)

    def test_too_large_body_rejected(self):
        response = self.post({"readings": [], "pad": "x" * 5000})
        self.assertEqual(response.status_code, 413)

    @override_settings(IOT_RATE_LIMIT_PER_MINUTE=3)
    def test_rate_limited_per_device(self):
        codes = [self.post({"readings": []}).status_code for _ in range(5)]
        self.assertEqual(codes[-1], 429)

    def test_abnormal_vibration_alerts_but_never_declares_earthquake(self):
        self.post({"readings": [{"metric": "vibration", "value": 0.5}]})
        alert = DeviceAlert.objects.get()
        self.assertEqual(alert.level, DeviceAlert.Level.ALARM)
        self.assertIn("не объявление землетрясения", alert.text)
        self.assertFalse(EmergencyEvent.objects.exists())
        self.assertFalse(Incident.objects.exists())
        # Repeated readings do not flood the dispatcher with alerts.
        self.post({"readings": [{"metric": "vibration", "value": 0.6}]})
        self.assertEqual(DeviceAlert.objects.count(), 1)

    def test_warning_then_alarm_escalates_same_alert(self):
        self.post({"readings": [{"metric": "vibration", "value": 0.07}]})
        self.post({"readings": [{"metric": "vibration", "value": 0.3}]})
        alert = DeviceAlert.objects.get()
        self.assertEqual(alert.level, DeviceAlert.Level.ALARM)

    def test_custom_thresholds(self):
        self.device.warn_threshold, self.device.alarm_threshold = 1.0, 2.0
        self.device.save()
        self.post({"readings": [{"metric": "vibration", "value": 0.5}]})
        self.assertFalse(DeviceAlert.objects.exists())

    def test_heartbeat(self):
        response = Client().post(
            reverse("iot:api_heartbeat"), data='{"battery": 50}', content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {self.key}",
        )
        self.assertEqual(response.status_code, 202)
        self.device.refresh_from_db()
        self.assertEqual(self.device.battery, 50)


class IotRulesTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()

    def make(self, kind, simulated=True):
        device = Device(name=f"d-{kind}", kind=kind, zone=self.campus["corridor"], is_simulated=simulated)
        device.issue_key()
        device.save()
        return device

    def test_smoke_alarm_opens_fire_incident_marked_simulated(self):
        device = self.make(DeviceKind.SMOKE)
        simulator.trigger_anomaly("smoke", device)
        incident = Incident.objects.get()
        self.assertEqual(incident.category, Category.FIRE)
        self.assertEqual(incident.source, Incident.Source.SENSOR)
        self.assertTrue(incident.is_demo)
        self.assertIn("[Симуляция]", incident.description)

    def test_sos_opens_one_incident(self):
        device = self.make(DeviceKind.SOS)
        services.ingest(device, [("button", 1.0)])
        services.ingest(device, [("button", 1.0)])
        self.assertEqual(Incident.objects.count(), 1)

    def test_offline_detected_once_and_cleared_on_contact(self):
        device = self.make(DeviceKind.TEMPERATURE)
        Device.objects.filter(pk=device.pk).update(last_seen_at=timezone.now() - timedelta(minutes=10))
        self.assertEqual(services.detect_offline_devices(), 1)
        self.assertEqual(services.detect_offline_devices(), 0)
        device.refresh_from_db()
        services.ingest(device, [("temperature", 22.0)])
        self.assertFalse(DeviceAlert.objects.filter(kind="offline", acknowledged_at__isnull=True).exists())

    def test_simulator_never_touches_real_devices(self):
        real = self.make(DeviceKind.VIBRATION, simulated=False)
        with self.assertRaises(ValueError):
            simulator.trigger_anomaly("vibration", real)
        with override_settings(DEMO_MODE=True):
            simulator.tick()
        self.assertFalse(real.readings.exists())

    def test_simulator_tick_is_off_outside_demo_mode(self):
        self.make(DeviceKind.VIBRATION)
        with override_settings(DEMO_MODE=False):
            self.assertEqual(simulator.tick(), 0)

    def test_pages_and_permissions(self):
        device = self.make(DeviceKind.VIBRATION)
        simulator.trigger_anomaly("vibration", device)
        alert = DeviceAlert.objects.get()
        dispatcher = login(make_user("disp", Role.DISPATCHER))
        page = dispatcher.get(reverse("iot:dashboard"))
        self.assertContains(page, "симулятор")
        self.assertContains(page, "не является сертифицированной")
        self.assertContains(dispatcher.get(reverse("iot:device", kwargs={"pk": device.pk})), "chart-line")
        student = login(make_user("st", Role.STUDENT, last_name="X"))
        self.assertEqual(student.get(reverse("iot:dashboard")).status_code, 403)
        medic = login(make_user("med", Role.MEDICAL))
        self.assertEqual(medic.post(reverse("iot:ack", kwargs={"pk": alert.pk})).status_code, 403)
        medic.post(reverse("iot:thresholds", kwargs={"pk": device.pk}), {"warn_threshold": 9, "alarm_threshold": 10})
        device.refresh_from_db()
        self.assertIsNone(device.warn_threshold)
        dispatcher.post(reverse("iot:ack", kwargs={"pk": alert.pk}))
        alert.refresh_from_db()
        self.assertIsNotNone(alert.acknowledged_at)

    def test_dispatcher_map_shows_devices(self):
        self.make(DeviceKind.VIBRATION)
        page = login(make_user("disp", Role.DISPATCHER)).get(reverse("incidents:dashboard"))
        self.assertContains(page, 'class="iot iot-')
        self.assertContains(page, 'data-map-layer="iot"')


class RobotTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("disp", Role.DISPATCHER)
        self.robot = Robot.objects.create(name="R1", code="r1", base_zone=self.campus["corridor"])

    def test_mission_uses_registered_robot_and_returns_to_base(self):
        incident = make_incident(self.campus["room"], category="security")
        mission = incident_services.send_robot(incident, self.dispatcher)
        self.assertEqual(mission.robot, self.robot)
        self.assertEqual(robot_services.state(self.robot), robot_services.RobotState.EN_ROUTE)
        incident_services.stop_robot(incident, self.dispatcher)
        self.robot.refresh_from_db()
        self.assertEqual(robot_services.state(self.robot), robot_services.RobotState.RETURNING)

    def test_second_robot_serves_second_incident(self):
        Robot.objects.create(name="R2", code="r2")
        first = make_incident(self.campus["room"], category="security")
        second = make_incident(self.campus["corridor"], category="other")
        incident_services.send_robot(first, self.dispatcher)
        incident_services.send_robot(second, self.dispatcher)
        self.assertEqual(set(Robot.objects.filter(missions__stopped_at__isnull=True).values_list("code", flat=True)), {"r1", "r2"})

    def test_low_battery_robot_not_sent(self):
        Robot.objects.filter(pk=self.robot.pk).update(battery=10)
        incident = make_incident(self.campus["room"], category="security")
        self.assertTrue(incident_services.robot_block_reason(incident))

    def test_closing_incident_releases_robot(self):
        incident = make_incident(self.campus["room"], category="security")
        incident_services.send_robot(incident, self.dispatcher)
        incident_services.change_status(incident, Status.ACCEPTED, self.dispatcher)
        incident_services.change_status(incident, Status.RESOLVED, self.dispatcher)
        self.assertIsNone(robot_services.active_mission(self.robot))

    def test_robot_position_on_map(self):
        incident = make_incident(self.campus["room"], category="security")
        incident_services.send_robot(incident, self.dispatcher)
        positions = robot_services.robots_on_floor(self.campus["floor"])
        self.assertEqual(len(positions), 1)
        self.assertIn("симуляция", positions[0]["label"])

    @override_settings(ROBOTS_ENABLED=True)  # robots are off in this release; code kept inactive
    def test_fleet_page_and_return_command(self):
        incident = make_incident(self.campus["room"], category="security")
        incident_services.send_robot(incident, self.dispatcher)
        client = login(self.dispatcher)
        self.assertContains(client.get(reverse("robots:fleet")), "симулятор")
        client.post(reverse("robots:return", kwargs={"pk": self.robot.pk}))
        self.assertIsNone(robot_services.active_mission(self.robot))
        guard = login(make_user("guard", Role.SECURITY))
        self.assertEqual(guard.get(reverse("robots:fleet")).status_code, 403)

    @override_settings(ROBOTS_ENABLED=True)  # robots are off in this release; code kept inactive
    def test_robot_api_reports_place_only_and_cannot_be_used_without_key(self):
        physical = Robot.objects.create(name="P", code="p", is_simulated=False)
        key = physical.issue_key()
        physical.save()
        Robot.objects.filter(pk=self.robot.pk).update(is_active=False)
        incident = make_incident(self.campus["room"], category="security", description="Секретная деталь", contact_phone="+77001112233")
        incident_services.send_robot(incident, self.dispatcher)
        response = Client().get(reverse("robots:api_command"), HTTP_AUTHORIZATION=f"Robot {key}")
        self.assertEqual(response.json()["command"], "go")
        self.assertNotIn("Секретная", response.content.decode())
        self.assertNotIn("7001112233", response.content.decode())
        self.assertEqual(Client().get(reverse("robots:api_command")).status_code, 401)
        state = Client().post(reverse("robots:api_state"), data='{"battery": 77, "status": "on_site"}',
                              content_type="application/json", HTTP_AUTHORIZATION=f"Robot {key}")
        self.assertEqual(state.status_code, 202)
        physical.refresh_from_db()
        self.assertEqual(physical.battery, 77)

    def test_robot_still_blocked_during_emergency(self):
        from apps.emergency import services as emergency

        emergency.activate(self.dispatcher, is_drill=True)
        incident = make_incident(self.campus["room"], category="security")
        with self.assertRaises(incident_services.WorkflowError):
            incident_services.send_robot(incident, self.dispatcher)
