import json
from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.incidents import ai
from apps.iot.models import Device, DeviceKind

from .factories import CleanCacheMixin, make_campus


class DeviceApiBruteForceTests(CleanCacheMixin, TestCase):
    def test_failed_keys_are_rate_limited_per_ip(self):
        campus = make_campus()
        device = Device(name="V", kind=DeviceKind.VIBRATION, zone=campus["room"])
        key = device.issue_key()
        device.save()
        client = Client()
        url = reverse("iot:api_heartbeat")
        codes = [
            client.post(url, "{}", content_type="application/json", HTTP_AUTHORIZATION=f"Device {device.key_id}.wrong{n}").status_code
            for n in range(21)
        ]
        self.assertEqual(codes[:20], [401] * 20)
        self.assertEqual(codes[20], 429)
        # Same IP is blocked even with the right key until the window passes.
        self.assertEqual(client.post(url, "{}", content_type="application/json", HTTP_AUTHORIZATION=f"Device {key}").status_code, 429)

    @override_settings(ROBOTS_ENABLED=True)  # robots are off in this release; code kept inactive
    def test_robot_api_failed_keys_limited(self):
        client = Client()
        url = reverse("robots:api_command")
        for n in range(20):
            self.assertEqual(client.get(url, HTTP_AUTHORIZATION=f"Robot x.y{n}").status_code, 401)
        self.assertEqual(client.get(url, HTTP_AUTHORIZATION="Robot x.y").status_code, 401)


class HealthTests(CleanCacheMixin, TestCase):
    def test_healthz_reports_db_and_worker(self):
        response = Client().get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["db"], "ok")
        self.assertIn(data["worker"], ("ok", "stale", "unknown"))
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_healthz_reports_fresh_worker(self):
        from apps.core.worker import run_jobs_once

        with override_settings(WORKER_JOBS=[]):
            run_jobs_once()
        self.assertEqual(json.loads(Client().get(reverse("healthz")).content)["worker"], "ok")


class OllamaUrlTests(TestCase):
    @override_settings(OLLAMA_URL="file:///etc/passwd", AI_ALLOW_REMOTE=True)
    def test_non_http_model_url_is_never_opened(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            self.assertIsNone(ai.ask_model("medical", "плохо"))
        urlopen.assert_not_called()
        self.assertFalse(ai.is_local_url("file:///etc/passwd"))
        self.assertTrue(ai.is_local_url("http://127.0.0.1:11434"))


class PwaTests(TestCase):
    def test_service_worker_served_from_root(self):
        response = Client().get(reverse("service_worker"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertIn("application/javascript", response["Content-Type"])
        body = response.content.decode()
        self.assertIn('request.method !== "GET"', body)  # reports are never queued or faked offline

    def test_offline_page_gives_phone_numbers(self):
        response = Client().get(reverse("offline"))
        self.assertContains(response, 'href="tel:112"')
        self.assertContains(response, "не отправится")

    def test_manifest_linked(self):
        self.assertContains(Client().get("/"), "manifest.webmanifest")


class ClientIpTests(TestCase):
    def request(self, xff):
        from django.test import RequestFactory

        return RequestFactory().get("/", REMOTE_ADDR="10.0.0.2", HTTP_X_FORWARDED_FOR=xff)

    def test_forwarded_header_ignored_by_default(self):
        from apps.core.utils import client_ip

        self.assertEqual(client_ip(self.request("1.2.3.4")), "10.0.0.2")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_trusted_proxy_hop_used_and_spoofing_ignored(self):
        from apps.core.utils import client_ip

        self.assertEqual(client_ip(self.request("6.6.6.6, 203.0.113.9")), "203.0.113.9")
        self.assertEqual(client_ip(self.request("not-an-ip")), "10.0.0.2")
        self.assertEqual(client_ip(self.request("")), "10.0.0.2")
