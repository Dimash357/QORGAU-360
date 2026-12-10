"""Manual control of a physical robot through the bridge API."""

import json
import time
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.core.models import AuditLog
from apps.incidents import services as incident_services
from apps.robots import control
from apps.robots.models import ControlSession, Robot, RobotCommand

from .factories import CleanCacheMixin, login, make_campus, make_incident, make_user

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100


@override_settings(ROBOTS_ENABLED=True, ROBOT_TELEOP_TTL_MS=600, ROBOT_SESSION_IDLE_SECONDS=20)
class RobotControlTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("disp", Role.DISPATCHER)
        self.other = make_user("disp2", Role.DISPATCHER)
        self.robot = Robot.objects.create(name="Go2", code="go2", is_simulated=False, max_speed=0.5)
        self.key = self.robot.issue_key()
        self.robot.save()
        self.bridge = Client(HTTP_AUTHORIZATION=f"Robot {self.key}")
        self.report_state(link_ok=True, battery=80, bridge="sim 1.0")
        self.client_ = login(self.dispatcher)

    # helpers
    def report_state(self, **payload):
        return self.bridge.post(reverse("robots:api_state"), data=json.dumps(payload), content_type="application/json")

    def poll(self):
        response = self.bridge.get(reverse("robots:api_control"))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def url(self, name):
        return reverse(f"robots:{name}", kwargs={"pk": self.robot.pk})

    def post(self, client, name, **data):
        return client.post(self.url(name), data=json.dumps(data), content_type="application/json")

    # tests
    def test_full_cycle_take_drive_poll(self):
        self.assertEqual(self.post(self.client_, "control_take").status_code, 200)
        response = self.post(self.client_, "control_drive", vx=0.3, vy=0, vyaw=0.5)
        self.assertEqual(response.status_code, 200)
        data = self.poll()
        self.assertEqual(data["velocity"], {"vx": 0.3, "vy": 0.0, "vyaw": 0.5})
        self.assertTrue(data["controlled"])
        self.assertFalse(data["halt"])

    def test_speed_is_clamped_to_robot_limit(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_drive", vx=5, vy=-9, vyaw=7)
        v = self.poll()["velocity"]
        self.assertEqual((v["vx"], v["vy"], v["vyaw"]), (0.5, -0.5, control.MAX_YAW_RATE))

    def test_garbage_velocity_becomes_zero(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_drive", vx="NaN", vy="abc", vyaw=None)
        self.assertEqual(self.poll()["velocity"], {"vx": 0.0, "vy": 0.0, "vyaw": 0.0})

    def test_stale_velocity_is_dropped(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_drive", vx=0.3)
        with mock.patch("apps.robots.control.time.time", return_value=time.time() + 1):
            self.assertEqual(self.poll()["velocity"]["vx"], 0.0)

    def test_drive_without_session_is_refused(self):
        response = self.post(self.client_, "control_drive", vx=0.3)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.poll()["velocity"]["vx"], 0.0)

    def test_one_operator_at_a_time_and_takeover(self):
        self.post(self.client_, "control_take")
        other = login(self.other)
        self.assertEqual(self.post(other, "control_take").status_code, 409)
        self.post(self.client_, "control_drive", vx=0.3)
        self.assertEqual(self.post(other, "control_take", force=True).status_code, 200)
        # The previous operator's movement is cancelled by the takeover.
        self.assertEqual(self.poll()["velocity"]["vx"], 0.0)
        self.assertEqual(self.post(self.client_, "control_drive", vx=0.3).status_code, 409)
        self.assertTrue(AuditLog.objects.filter(action="robot.control_taken", details="force").exists())

    def test_silent_operator_loses_control(self):
        self.post(self.client_, "control_take")
        ControlSession.objects.update(last_seen_at=timezone.now() - timedelta(seconds=60))
        self.assertFalse(self.poll()["controlled"])
        self.assertEqual(ControlSession.objects.get().end_reason, "timeout")

    def test_estop_works_without_session_and_jumps_queue(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_command", kind="stand_up")
        self.post(self.client_, "control_drive", vx=0.3)
        response = self.post(login(self.other), "control_command", kind="estop")
        self.assertEqual(response.status_code, 200)
        data = self.poll()
        self.assertEqual([c["kind"] for c in data["commands"]], ["estop", "stand_up"])
        self.assertEqual(data["velocity"]["vx"], 0.0)
        # Delivered once only.
        self.assertEqual(self.poll()["commands"], [])

    def test_command_ack(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_command", kind="play_clip", clip="stay_calm")
        cmd = self.poll()["commands"][0]
        self.assertEqual(cmd["clip"], "stay_calm")
        ack = self.bridge.post(reverse("robots:api_command_ack", kwargs={"pk": cmd["id"]}),
                               data='{"ok": false, "error": "нет файла"}', content_type="application/json")
        self.assertEqual(ack.status_code, 200)
        stored = RobotCommand.objects.get(pk=cmd["id"])
        self.assertIs(stored.ok, False)
        self.assertEqual(stored.error, "нет файла")

    def test_unknown_clip_and_command_rejected(self):
        self.post(self.client_, "control_take")
        self.assertEqual(self.post(self.client_, "control_command", kind="play_clip", clip="../../etc").status_code, 409)
        self.assertEqual(self.post(self.client_, "control_command", kind="self_destruct").status_code, 409)

    def test_old_commands_expire(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_command", kind="stand_up")
        RobotCommand.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(self.poll()["commands"], [])
        self.assertEqual(RobotCommand.objects.get().error, "expired")

    def test_emergency_mode_halts_and_blocks_control(self):
        from apps.emergency import services as emergency

        self.post(self.client_, "control_take")
        self.post(self.client_, "control_drive", vx=0.3)
        emergency.activate(self.dispatcher, is_drill=True)
        data = self.poll()
        self.assertTrue(data["halt"])
        self.assertEqual(data["velocity"]["vx"], 0.0)
        self.assertEqual(self.post(self.client_, "control_drive", vx=0.3).status_code, 409)
        self.assertEqual(self.post(login(self.other), "control_command", kind="estop").status_code, 200)

    def test_offline_bridge_blocks_take(self):
        Robot.objects.filter(pk=self.robot.pk).update(last_seen_at=timezone.now() - timedelta(minutes=5))
        response = self.post(self.client_, "control_take")
        self.assertEqual(response.status_code, 409)
        self.assertIn("не на связи", response.json()["error"])

    def test_robot_link_down_blocks_take(self):
        self.report_state(link_ok=False)
        response = self.post(self.client_, "control_take")
        self.assertEqual(response.status_code, 409)

    def test_only_coordinators(self):
        guard = login(make_user("guard", Role.SECURITY))
        self.assertEqual(guard.get(self.url("control")).status_code, 403)
        self.assertEqual(self.post(guard, "control_command", kind="estop").status_code, 403)
        self.assertEqual(self.client_.get(self.url("control")).status_code, 200)

    def test_bridge_api_needs_key(self):
        self.assertEqual(Client().get(reverse("robots:api_control")).status_code, 401)
        self.assertEqual(Client(HTTP_AUTHORIZATION="Robot abc.def").get(reverse("robots:api_control")).status_code, 401)

    def test_frames_are_jpeg_only_and_served_to_coordinators(self):
        self.assertEqual(self.client_.get(self.url("control_frame")).status_code, 204)
        bad = self.bridge.post(reverse("robots:api_frame"), data=b"GIF89a", content_type="image/jpeg")
        self.assertEqual(bad.status_code, 400)
        wrong_type = self.bridge.post(reverse("robots:api_frame"), data=JPEG, content_type="image/png")
        self.assertEqual(wrong_type.status_code, 415)
        big = self.bridge.post(reverse("robots:api_frame"), data=JPEG + b"0" * control.MAX_FRAME_BYTES, content_type="image/jpeg")
        self.assertEqual(big.status_code, 413)
        ok = self.bridge.post(reverse("robots:api_frame"), data=JPEG, content_type="image/jpeg")
        self.assertEqual(ok.status_code, 202)
        frame = self.client_.get(self.url("control_frame"))
        self.assertEqual(frame.status_code, 200)
        self.assertEqual(frame["Content-Type"], "image/jpeg")
        self.assertEqual(frame["Cache-Control"], "no-store")
        guard = login(make_user("guard", Role.SECURITY))
        self.assertEqual(guard.get(self.url("control_frame")).status_code, 403)

    def test_state_report_fields(self):
        self.report_state(link_ok=True, bridge="go2-webrtc 1.0 · normal", error="", battery=55)
        self.robot.refresh_from_db()
        self.assertEqual((self.robot.battery, self.robot.bridge_info, self.robot.link_ok), (55, "go2-webrtc 1.0 · normal", True))
        status = self.client_.get(self.url("control_status")).json()
        self.assertTrue(status["online"])
        self.assertEqual(status["block_reason"], "")

    def test_recalling_mission_stops_physical_robot(self):
        incident = make_incident(self.campus["room"], category="security")
        incident_services.send_robot(incident, self.dispatcher)
        self.post(self.client_, "control_take")
        incident_services.stop_robot(incident, self.dispatcher)
        data = self.poll()
        self.assertFalse(data["controlled"])
        self.assertIn("stop", [c["kind"] for c in data["commands"]])

    def test_release_sends_stop(self):
        self.post(self.client_, "control_take")
        self.post(self.client_, "control_drive", vx=0.3)
        self.post(self.client_, "control_release")
        data = self.poll()
        self.assertFalse(data["controlled"])
        self.assertEqual(data["velocity"]["vx"], 0.0)
        self.assertEqual([c["kind"] for c in data["commands"]], ["stop"])

    def test_simulated_robot_cannot_be_driven(self):
        sim = Robot.objects.create(name="Sim", code="sim", is_simulated=True)
        response = self.client_.post(reverse("robots:control_take", kwargs={"pk": sim.pk}))
        self.assertEqual(response.status_code, 409)

    @override_settings(ROBOTS_ENABLED=False)
    def test_everything_off_when_robots_disabled(self):
        self.assertEqual(self.client_.get(self.url("control")).status_code, 404)
        self.assertEqual(self.bridge.get(reverse("robots:api_control")).status_code, 404)


class RobotRegisterCommandTests(TestCase):
    def test_register_prints_key_once_and_hashes_it(self):
        out = StringIO()
        call_command("robot_register", "--code", "go2", "--name", "Go2", "--model", "Unitree Go2", stdout=out)
        robot = Robot.objects.get(code="go2")
        self.assertFalse(robot.is_simulated)
        line = next(l for l in out.getvalue().splitlines() if "QORGAU_ROBOT_KEY=" in l)
        key = line.split("=", 1)[1]
        self.assertNotIn(key.split(".", 1)[1], robot.key_hash)
        out2 = StringIO()
        call_command("robot_register", "--code", "go2", stdout=out2)
        self.assertNotIn("QORGAU_ROBOT_KEY=", out2.getvalue())
