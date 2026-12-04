from service.domain import workflow
from tests._appliance import ApplianceCase, MODEL_B, edition


class WorkflowTests(ApplianceCase):
    def test_public_workflow_has_version_checking(self):
        self.assertIn("verify_manual_evidence", workflow.ACTIONS)
        self.publish()
        evidence = self.call("preview_diagnosis", model="45-BA", fault_code="E42")["evidence"]
        self.assertTrue(self.call("verify_manual_evidence", **evidence)["verified"])
        self.publish(2)
        self.assertFalse(self.call("verify_manual_evidence", **evidence)["verified"])

    def test_wrong_page_evidence_is_invalid_even_with_right_checksum(self):
        self.publish()
        evidence = self.start()["evidence"]
        proof = self.call("verify_manual_evidence", **(evidence | {"page": "99"}))
        self.assertEqual(proof, {"verified": False, "evidence": None})

    def test_ambiguous_hardware_never_gets_fallback_manual(self):
        self.publish()
        self.call("register_model", **MODEL_B)
        outcome = self.call("preview_diagnosis", model="KIRI-45", fault_code="E42")
        self.assertEqual(outcome, {"state": "needs-model", "reason": "ambiguous", "candidates": ["45-BA", "46-BA"]})

    def test_reported_hazard_overrides_unknown_model(self):
        outcome = self.call("preview_diagnosis", model="OTHER", symptom="leaking socket with sparks")
        self.assertEqual(outcome["state"], "safety-escalation")
        self.assertNotIn("evidence", outcome)

    def test_section_locator_only_refers_to_existing_current_nodes(self):
        self.publish()
        locator = self.call("locate_manual_evidence", model="45-BA", section="panel")
        self.assertEqual(locator["evidence"]["page"], "4")
        self.assertEqual(locator["routes"], [{"route": "display-loop", "nodes": ["code-repeat", "standby"]}])

    def test_unpublished_new_revision_is_listed_but_never_used(self):
        self.publish()
        self.call("stage_manual", **edition(2))
        versions = self.call("manual_revisions", model="45-BA")["versions"]
        self.assertEqual([record["state"] for record in versions], ["staged", "published"])
        self.assertEqual(self.call("current_manual", model="45-BA")["revision"], 1)

    def test_list_observations_exposes_only_safe_fixed_labels(self):
        self.publish()
        entries = self.call("listed_observations", model="45-BA")["observations"]
        self.assertEqual([row["question"] for row in entries], ["display-repeats", "large-load"])
