from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role
from apps.core.models import AuditLog
from apps.incidents import services
from apps.incidents.models import IncidentEvent, Status

from .factories import CleanCacheMixin, login, make_campus, make_incident, make_user


class DispatchAccessTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("dispatcher", Role.DISPATCHER)
        self.security = make_user("guard", Role.SECURITY)
        self.medic = make_user("medic", Role.MEDICAL)
        self.student = make_user("student", Role.STUDENT)
        self.medical = make_incident(self.campus["room"], "medical")
        self.threat = make_incident(self.campus["corridor"], "security")

    def detail_url(self, incident):
        return reverse("incidents:detail", kwargs={"code": incident.code})

    def test_anonymous_is_redirected_to_login(self):
        response = self.client.get(reverse("incidents:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)

    def test_student_role_has_no_dispatch_access(self):
        client = login(self.student)
        self.assertEqual(client.get(reverse("incidents:dashboard")).status_code, 403)
        self.assertEqual(client.get(self.detail_url(self.medical)).status_code, 403)

    def test_dispatcher_sees_all_incidents(self):
        response = login(self.dispatcher).get(reverse("incidents:dashboard"))
        self.assertContains(response, self.medical.code)
        self.assertContains(response, self.threat.code)

    def test_responders_see_only_their_team(self):
        response = login(self.medic).get(reverse("incidents:dashboard"))
        self.assertContains(response, self.medical.code)
        self.assertNotContains(response, self.threat.code)
        # Object-level check: guessing the code of another team's incident gives 404.
        self.assertEqual(login(self.security).get(self.detail_url(self.medical)).status_code, 404)
        self.assertEqual(login(self.medic).get(self.detail_url(self.threat)).status_code, 404)

    def test_assigned_incident_becomes_visible_to_assignee(self):
        services.assign(self.threat, self.medic, self.dispatcher)
        self.assertEqual(login(self.medic).get(self.detail_url(self.threat)).status_code, 200)

    def test_feed_returns_live_fragments(self):
        response = login(self.dispatcher).get(reverse("incidents:feed"))
        self.assertContains(response, 'id="queue" hx-swap-oob="true"')
        self.assertContains(response, 'id="counters" hx-swap-oob="true"')
        new = make_incident(self.campus["room"], "fire")
        self.assertContains(login(self.dispatcher).get(reverse("incidents:feed")), new.code)

    def test_feed_filters(self):
        client = login(self.dispatcher)

        def queue(params):
            # The map always shows every active incident; filters apply to the queue.
            html = client.get(reverse("incidents:feed"), params).content.decode()
            return html[html.index('id="queue"'):]

        self.assertIn(self.threat.code, queue({"category": "security"}))
        self.assertNotIn(self.medical.code, queue({"category": "security"}))
        self.assertIn(self.medical.code, queue({"q": self.medical.code}))
        self.assertNotIn(self.threat.code, queue({"q": self.medical.code}))
        self.assertNotIn(self.medical.code, queue({"view": "closed"}))

    def test_reporter_text_is_escaped(self):
        incident = make_incident(self.campus["room"], description='<script>alert("x")</script>')
        response = login(self.dispatcher).get(self.detail_url(incident))
        self.assertNotContains(response, '<script>alert("x")</script>')
        self.assertContains(response, "&lt;script&gt;")


class StatusWorkflowTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.campus = make_campus()
        self.dispatcher = make_user("dispatcher", Role.DISPATCHER)
        self.medic = make_user("medic", Role.MEDICAL)
        self.medic2 = make_user("medic2", Role.MEDICAL)
        self.incident = make_incident(self.campus["room"], "medical")

    def post_status(self, user, status, comment=""):
        url = reverse("incidents:change_status", kwargs={"code": self.incident.code})
        return login(user).post(url, {"status": status, "comment": comment})

    def test_full_lifecycle_is_recorded(self):
        self.post_status(self.medic, Status.ACCEPTED)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.ACCEPTED)
        self.assertEqual(self.incident.assigned_to, self.medic)
        self.assertIsNotNone(self.incident.accepted_at)

        self.post_status(self.medic, Status.EN_ROUTE)
        self.post_status(self.medic, Status.RESOLVED)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.RESOLVED)
        self.assertIsNotNone(self.incident.closed_at)
        statuses = list(self.incident.events.filter(kind="status").values_list("to_status", flat=True))
        self.assertEqual(statuses, [Status.ACCEPTED, Status.EN_ROUTE, Status.RESOLVED])
        self.assertEqual(AuditLog.objects.filter(action="incident.status", target=self.incident.code).count(), 3)

    def test_reporter_sees_status_change(self):
        token = "tracking-token-for-test"
        incident = make_incident(self.campus["room"], tracking_token=token)
        services.change_status(incident, Status.ACCEPTED, self.dispatcher)
        response = Client().get(reverse("incidents:track_status", kwargs={"token": token}))
        self.assertContains(response, "Обращение принято")
        self.assertNotContains(response, self.dispatcher.first_name)  # staff names are not shown to reporters

    def test_invalid_transition_is_rejected(self):
        response = self.post_status(self.dispatcher, Status.RESOLVED)
        self.assertEqual(response.status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.NEW)
        with self.assertRaises(services.WorkflowError):
            services.change_status(self.incident, "unknown", self.dispatcher)

    def test_closed_incident_is_final(self):
        services.change_status(self.incident, Status.ACCEPTED, self.dispatcher)
        services.change_status(self.incident, Status.RESOLVED, self.dispatcher)
        with self.assertRaises(services.WorkflowError):
            services.change_status(self.incident, Status.ACCEPTED, self.dispatcher)

    def test_cancel_requires_coordinator_and_reason(self):
        with self.assertRaises(services.WorkflowError):
            services.change_status(self.incident, Status.CANCELLED, self.medic, "ложный вызов")
        with self.assertRaises(services.WorkflowError):
            services.change_status(self.incident, Status.CANCELLED, self.dispatcher, "")
        services.change_status(self.incident, Status.CANCELLED, self.dispatcher, "ложный вызов")
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.CANCELLED)

    def test_responder_cannot_take_over_colleagues_incident(self):
        services.change_status(self.incident, Status.ACCEPTED, self.medic)
        self.post_status(self.medic2, Status.EN_ROUTE)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.ACCEPTED)
        with self.assertRaises(services.WorkflowError):
            services.add_comment(self.incident, "test", self.medic2)

    def test_only_coordinator_assigns_and_only_responders_can_be_assigned(self):
        url = reverse("incidents:assign", kwargs={"code": self.incident.code})
        login(self.medic).post(url, {"assignee": self.medic2.pk})
        self.incident.refresh_from_db()
        self.assertIsNone(self.incident.assigned_to)

        with self.assertRaises(services.WorkflowError):
            services.assign(self.incident, self.dispatcher, self.dispatcher)

        login(self.dispatcher).post(url, {"assignee": self.medic2.pk})
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.assigned_to, self.medic2)
        self.assertTrue(self.incident.events.filter(kind=IncidentEvent.Kind.ASSIGNED).exists())

    def test_priority_change_by_dispatcher_only(self):
        url = reverse("incidents:set_priority", kwargs={"code": self.incident.code})
        login(self.medic).post(url, {"priority": "critical"})
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.priority, "high")
        login(self.dispatcher).post(url, {"priority": "critical"})
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.priority, "critical")

    def test_state_changes_require_post_and_csrf(self):
        url = reverse("incidents:change_status", kwargs={"code": self.incident.code})
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.dispatcher)
        self.assertEqual(client.get(url).status_code, 405)
        self.assertEqual(client.post(url, {"status": Status.ACCEPTED}).status_code, 403)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, Status.NEW)
