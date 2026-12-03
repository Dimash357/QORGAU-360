from unittest import mock

from django.test import TestCase, override_settings

from apps.incidents import ai, services
from apps.incidents.models import Priority

from .factories import CleanCacheMixin, make_campus, make_incident, make_user


@override_settings(AI_PRIORITY=True, AI_ASYNC=False)
class AIPriorityTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.zone = make_campus()["room"]

    def report(self, category, answer, description="текст"):
        with mock.patch.object(ai, "ask_model", return_value=answer) as model:
            with self.captureOnCommitCallbacks(execute=True):
                incident = make_incident(self.zone, category, description=description)
        incident.refresh_from_db()
        return incident, model

    def test_model_raises_priority(self):
        incident, _ = self.report("other", ("critical", "угроза жизни"))
        self.assertEqual(incident.priority, Priority.CRITICAL)
        self.assertTrue(incident.events.filter(kind="priority").exists())

    def test_model_never_lowers_priority(self):
        incident, _ = self.report("fire", ("normal", ""))
        self.assertEqual((incident.priority, incident.ai_priority), ("critical", "normal"))

    def test_unavailable_model_keeps_default(self):
        incident, _ = self.report("medical", None)
        self.assertEqual((incident.priority, incident.ai_priority), ("high", ""))

    def test_empty_description_is_not_sent(self):
        _, model = self.report("medical", None, description="")
        model.assert_not_called()

    def test_manual_priority_is_kept(self):
        incident = make_incident(self.zone, "other", description="текст")
        services.set_priority(incident, "high", make_user("disp"))
        with mock.patch.object(ai, "ask_model", return_value=("critical", "")):
            ai.assess(incident.pk)
        incident.refresh_from_db()
        self.assertEqual((incident.priority, incident.ai_priority), ("high", "critical"))

    def test_bad_reply_is_ignored(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError):
            self.assertIsNone(ai.ask_model("Другое", "текст"))
