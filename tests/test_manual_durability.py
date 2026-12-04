from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from service.application import Application
from service.domain import workflow
from service.errors import ServiceError
from tests._appliance import MODEL, edition


class DurabilityTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "manual.sqlite3"
        self.reopen()
        self.dispatch("register_model", **MODEL)
        self.dispatch("stage_manual", **edition())
        self.dispatch("publish_manual", model="45-BA", revision=1)

    def reopen(self):
        self.app = Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)

    def dispatch(self, action, *, request_id=None, **data):
        return self.app.dispatch(action, data, request_id)

    def test_session_persists_across_restart(self):
        self.dispatch("start_diagnosis", model="45-BA", fault_code="E42", session="unit-session")
        self.reopen()
        reply, _ = self.dispatch("record_observation", session="unit-session", step=1,
                                 question="display-repeats", choice=False)
        self.assertEqual(reply["state"], "resolved")
        self.reopen()
        trace, _ = self.dispatch("diagnosis_trace", session="unit-session")
        self.assertEqual(trace["step"], 2)
        self.assertEqual(trace["observations"][0]["evidence"]["page"], "4")

    def test_publication_change_rechecks_reused_query_identifier(self):
        request = {"model": "45-BA", "fault_code": "E42"}
        first, _ = self.dispatch("preview_diagnosis", request_id="same-preview", **request)
        self.assertEqual(first["evidence"]["revision"], 1)
        self.dispatch("withdraw_manual", model="45-BA", revision=1)
        second, replayed = self.dispatch("preview_diagnosis", request_id="same-preview", **request)
        self.assertFalse(replayed)
        self.assertEqual(second["reason"], "manual-unavailable")

    def test_wrong_transition_does_not_commit_audit_or_session_changes(self):
        self.dispatch("start_diagnosis", model="45-BA", fault_code="E42", session="unit-session")
        before = self.app.recent_actions()
        with self.assertRaises(ServiceError) as failure:
            self.dispatch("record_observation", session="unit-session", step=1, question="large-load", choice=True)
        self.assertEqual(failure.exception.status, 422)
        self.assertEqual(self.app.recent_actions(), before)
        trace, _ = self.dispatch("diagnosis_trace", session="unit-session")
        self.assertEqual(trace["observations"], [])
        self.assertEqual(trace["step"], 1)
