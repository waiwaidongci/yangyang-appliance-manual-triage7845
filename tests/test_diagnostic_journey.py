from service.domain import journey
from tests._appliance import ApplianceCase


class JourneyTests(ApplianceCase):
    def setUp(self):
        super().setUp()
        self.publish()
        self.start()

    def test_correct_branch_retains_manual_evidence(self):
        terminal = self.reply(True)
        self.assertEqual((terminal["state"], terminal["evidence"]["section"]), ("support", "support"))
        self.assertEqual(terminal["evidence"]["page"], "9")

    def test_retry_does_not_add_a_second_observation(self):
        self.reply(False)
        retry = self.reply(False)
        self.assertTrue(retry["replayed_observation"])
        self.assertEqual(retry["state"], "resolved")
        self.assertEqual(len(journey.trace(self.db, {"session": "washer-room"})["observations"]), 1)

    def test_conflicting_retry_leaves_the_previous_answer(self):
        self.reply(False)
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.reply(True)
        trace = journey.trace(self.db, {"session": "washer-room"})
        self.assertIs(trace["observations"][0]["choice"], False)

    def test_hazard_answer_ends_ordinary_flow(self):
        terminated = self.reply("hazard")
        self.assertEqual(terminated["state"], "safety-escalation")
        self.assertNotIn("evidence", terminated)
        with self.assertRaisesRegex(ValueError, "cannot advance"):
            self.reply(False, step=2)

    def test_wrong_question_cannot_skip_valid_transition(self):
        with self.assertRaisesRegex(ValueError, "current observation"):
            self.reply(True, question="large-load")
        self.assertEqual(journey.progress(self.db, {"session": "washer-room"})["step"], 1)

    def test_withdrawal_removes_old_progress_and_trace_evidence(self):
        self.reply(False)
        self.call("withdraw_manual", model="45-BA", revision=1)
        trace = journey.trace(self.db, {"session": "washer-room"})
        self.assertEqual(trace["state"], "manual-changed")
        self.assertEqual(trace["observations"], [])
        self.assertIsNone(trace["current_revision"])

    def test_new_revision_requires_a_fresh_session(self):
        self.publish(2)
        result = self.reply(True)
        self.assertEqual((result["old_revision"], result["current_revision"]), (1, 2))
        with self.assertRaisesRegex(ValueError, "new session"):
            self.start()
        self.assertEqual(self.start(session="new-diagnosis")["evidence"]["page"], "6")

    def test_discard_removes_observations_and_frees_session(self):
        self.reply(False)
        result = self.call("discard_diagnosis", session="washer-room")
        self.assertTrue(result["removed"])
        self.assertEqual(result["observations_removed"], 1)
        self.assertFalse(self.call("discard_diagnosis", session="washer-room")["removed"])
        self.assertEqual(self.start()["step"], 1)
