import csv
import io
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.analytics import services
from apps.incidents.models import Incident, Status

from .factories import CleanCacheMixin, login, make_campus, make_incident, make_user


class AnalyticsTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("disp-ivanov", Role.DISPATCHER)
        self.student = make_user("student", Role.STUDENT, last_name="Секретов")
        now = timezone.now()
        # Two real incidents with known reaction times (60 s and 180 s), one demo incident.
        for reaction in (60, 180):
            incident = make_incident(
                self.campus["room"], description="Личная подробность", contact_phone="+77011234567",
                reporter=self.student,
            )
            Incident.objects.filter(pk=incident.pk).update(
                status=Status.ACCEPTED, accepted_at=incident.created_at + timedelta(seconds=reaction),
                assigned_to=self.dispatcher,
            )
        demo = make_incident(self.campus["room"], category="security")
        Incident.objects.filter(pk=demo.pk).update(is_demo=True, created_at=now - timedelta(hours=1))
        formula = make_incident(self.campus["room"], category="other")
        self.campus["room"].name = "=HYPERLINK(1)"
        self.campus["room"].save()
        Incident.objects.filter(pk=formula.pk).update(status=Status.CANCELLED)

    def test_only_coordinators_can_open(self):
        for role in (Role.SECURITY, Role.MEDICAL, Role.POLICE, Role.STUDENT):
            client = login(make_user(f"u-{role}", role))
            for name in ("analytics:dashboard", "analytics:export"):
                self.assertIn(client.get(reverse(name)).status_code, (302, 403), (role, name))
        client = login(self.dispatcher)
        self.assertEqual(client.get(reverse("analytics:dashboard")).status_code, 200)
        self.assertEqual(client.get(reverse("analytics:dashboard"), {"days": "30", "demo": "0"}).status_code, 200)

    def test_metrics_come_from_database(self):
        data = services.build(7, include_demo=True)
        self.assertEqual(data["total"], 4)
        self.assertEqual(data["demo_count"], 1)
        self.assertEqual(data["cancelled"], 1)
        self.assertEqual(data["reaction"]["n"], 2)
        self.assertEqual(data["reaction"]["median"], 120)
        self.assertEqual(sum(d["value"] for d in data["dynamics"]), 4)
        self.assertEqual(sum(data["heat"].values()), 4)
        self.assertEqual(data["staff_load"][0]["value"], 2)

    def test_demo_filter_excludes_demo_incidents(self):
        data = services.build(7, include_demo=False)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["demo_count"], 0)

    def test_csv_is_anonymised_and_guarded(self):
        response = login(self.dispatcher).get(reverse("analytics:export"), {"days": "7"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8-sig")
        for secret in ("Личная подробность", "+77011234567", "Секретов", "Student", "disp-ivanov", "Disp-Ivanov"):
            self.assertNotIn(secret, body)
        rows = list(csv.reader(io.StringIO(body)))
        self.assertEqual(rows[0][0], "code")
        self.assertNotIn("description", rows[0])
        self.assertEqual(len(rows), 5)
        zone_col = rows[0].index("zone")
        self.assertTrue(all(r[zone_col].startswith("'=") for r in rows[1:]))

    def test_csv_demo_filter(self):
        response = login(self.dispatcher).get(reverse("analytics:export"), {"days": "7", "demo": "0"})
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 4)
