from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role
from apps.campus.models import QRCode

from .factories import login, make_campus, make_user


class QRManagementTests(TestCase):
    def setUp(self):
        self.campus = make_campus()
        self.admin = make_user("admin", Role.ADMIN)
        self.dispatcher = make_user("dispatcher", Role.DISPATCHER)

    def test_management_is_admin_only(self):
        for url in (reverse("campus:overview"), reverse("campus:floor", kwargs={"pk": self.campus["floor"].pk}),
                    reverse("campus:qr_png", kwargs={"pk": self.campus["qr"].pk})):
            self.assertEqual(login(self.dispatcher).get(url).status_code, 403, url)
            self.assertEqual(login(self.admin).get(url).status_code, 200, url)

    def test_create_toggle_and_download(self):
        client = login(self.admin)
        client.post(reverse("campus:create_qr", kwargs={"zone_pk": self.campus["corridor"].pk}), {"label": "У двери"})
        qr = QRCode.objects.get(zone=self.campus["corridor"])
        self.assertGreaterEqual(len(qr.token), 12)

        client.post(reverse("campus:toggle_qr", kwargs={"pk": qr.pk}))
        qr.refresh_from_db()
        self.assertFalse(qr.is_active)

        response = client.get(reverse("campus:qr_png", kwargs={"pk": qr.pk}), {"download": "1"})
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG"))
        self.assertIn("attachment", response["Content-Disposition"])

    @override_settings(BASE_URL="http://192.168.1.20:8000")
    def test_qr_points_to_configured_base_url(self):
        qr = self.campus["qr"]
        self.assertEqual(qr.public_url, f"http://192.168.1.20:8000/q/{qr.token}/")

    def test_zone_must_fit_floor_plan(self):
        client = login(self.admin)
        url = reverse("campus:floor", kwargs={"pk": self.campus["floor"].pk})
        data = {"z-name": "Огромная", "z-kind": "room", "z-x": 900, "z-y": 0, "z-width": 500, "z-height": 50}
        response = client.post(url, data)
        self.assertContains(response, "выходит за границы")
        data["z-width"] = 50
        self.assertEqual(client.post(url, data).status_code, 302)

    def test_admin_role_controls_django_admin_access(self):
        self.assertTrue(self.admin.is_staff)
        self.assertFalse(self.dispatcher.is_staff)
        self.assertEqual(login(self.dispatcher).get("/admin/").status_code, 302)
