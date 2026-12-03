from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role
from apps.core.models import AuditLog

from .factories import PASSWORD, CleanCacheMixin, make_user


class LoginSecurityTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("dispatcher", Role.DISPATCHER)
        self.url = reverse("accounts:login")

    def test_login_and_audit(self):
        response = self.client.post(self.url, {"username": "dispatcher", "password": PASSWORD})
        self.assertRedirects(response, reverse("incidents:dashboard"))
        self.assertTrue(AuditLog.objects.filter(action="auth.login", actor=self.user).exists())

    def test_failed_logins_are_throttled(self):
        for _ in range(5):
            self.client.post(self.url, {"username": "dispatcher", "password": "wrong"})
        self.assertEqual(AuditLog.objects.filter(action="auth.login_failed").count(), 5)
        response = Client().post(self.url, {"username": "dispatcher", "password": PASSWORD})
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_security_headers(self):
        response = self.client.get(reverse("home"))
        self.assertIn("default-src 'self'", response["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", response["Content-Security-Policy"])
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_logout_requires_post(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
