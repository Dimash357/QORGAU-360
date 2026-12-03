from django.test import TestCase, override_settings
from django.urls import reverse

from apps.campus.models import QRCode
from apps.incidents.models import Incident, IncidentEvent, Status

from .factories import CleanCacheMixin, make_campus, make_user, report_payload


class QRReportTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.qr = self.campus["qr"]
        self.url = reverse("incidents:report", kwargs={"token": self.qr.token})

    def test_qr_page_shows_registered_zone_and_counts_scan(self):
        self.client.force_login(make_user("viewer", "student", last_name="Тестов"))
        response = self.client.get(self.url)
        self.assertContains(response, "Аудитория 101")
        self.qr.refresh_from_db()
        self.assertEqual(self.qr.scan_count, 1)

    def test_student_report_creates_incident_and_redirects_to_tracking(self):
        payload = report_payload(self.client, self.url, zone=self.campus["room"].pk, description="Плохо на паре")
        response = self.client.post(self.url, payload)

        incident = Incident.objects.get()
        self.assertEqual(incident.status, Status.NEW)
        self.assertEqual(incident.zone, self.campus["room"])
        self.assertTrue(incident.location_confirmed)
        self.assertEqual(incident.priority, "high")
        self.assertEqual(incident.reporter_name, "Тестов Reporter")
        self.assertTrue(IncidentEvent.objects.filter(incident=incident, kind="created").exists())
        self.assertRedirects(response, response.url)
        self.assertTrue(response.url.startswith("/t/"))
        token = response.url.split("/")[2]
        self.assertNotEqual(incident.tracking_token_hash, token)  # only the hash is stored

        tracking = self.client.get(response.url)
        self.assertContains(tracking, incident.code)
        self.assertContains(tracking, "Обращение отправлено")

    def test_changed_location_is_not_marked_confirmed(self):
        payload = report_payload(self.client, self.url, zone=self.campus["corridor"].pk)
        self.client.post(self.url, payload)
        self.assertFalse(Incident.objects.get().location_confirmed)

    def test_double_submit_creates_one_incident(self):
        payload = report_payload(self.client, self.url, zone=self.campus["room"].pk)
        first = self.client.post(self.url, payload)
        second = self.client.post(self.url, payload)
        self.assertEqual(Incident.objects.count(), 1)
        self.assertEqual(first.url, second.url)

    def test_inactive_qr_rejects_reports(self):
        QRCode.objects.filter(pk=self.qr.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        response = self.client.post(self.url, {"category": "medical", "zone": self.campus["room"].pk})
        self.assertEqual(response.status_code, 404)
        self.assertFalse(Incident.objects.exists())

    def test_unknown_qr_returns_404(self):
        response = self.client.get(reverse("incidents:report", kwargs={"token": "missing"}))
        self.assertEqual(response.status_code, 404)

    def test_manual_report_requires_some_location(self):
        url = reverse("incidents:report_manual")
        payload = report_payload(self.client, url)
        response = self.client.post(url, payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Incident.objects.exists())
        payload = report_payload(self.client, url, location_note="Парковка у ворот")
        self.client.post(url, payload)
        self.assertEqual(Incident.objects.get().location_note, "Парковка у ворот")

    def test_honeypot_blocks_bots(self):
        payload = report_payload(self.client, self.url, zone=self.campus["room"].pk, website="http://spam")
        self.client.post(self.url, payload)
        self.assertFalse(Incident.objects.exists())

    def test_invalid_phone_is_rejected(self):
        payload = report_payload(self.client, self.url, zone=self.campus["room"].pk, contact_phone="<script>")
        response = self.client.post(self.url, payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Incident.objects.exists())

    @override_settings(REPORT_RATE_LIMIT=2)
    def test_rate_limit_per_ip(self):
        for _ in range(2):
            self.client.post(self.url, report_payload(self.client, self.url, zone=self.campus["room"].pk))
        response = self.client.post(self.url, report_payload(self.client, self.url, zone=self.campus["room"].pk))
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "112", status_code=429)
        self.assertEqual(Incident.objects.count(), 2)

    def test_tracking_requires_exact_token(self):
        self.client.post(self.url, report_payload(self.client, self.url, zone=self.campus["room"].pk))
        incident = Incident.objects.get()
        for token in ("wrong", incident.code, incident.tracking_token_hash, "x" * 100):
            self.assertEqual(self.client.get(reverse("incidents:track", kwargs={"token": token})).status_code, 404)
