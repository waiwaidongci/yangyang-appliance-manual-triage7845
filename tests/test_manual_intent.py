from service.domain import intent, registry
from tests._appliance import ApplianceCase, edition


class IntentTests(ApplianceCase):
    def setUp(self):
        super().setUp()
        self.publish()
        self.manual = registry.current(self.db, "45-BA")

    def test_code_takes_precedence_over_unrelated_phrase(self):
        result = intent.detect(self.manual, {"fault_code": " e42 ", "symptom": "oversized wet load"})
        self.assertEqual((result["route"], result["basis"]), ("display-loop", "display-code"))

    def test_unknown_explicit_code_does_not_fall_back_to_phrase(self):
        result = intent.detect(self.manual, {"fault_code": "P11", "symptom": "oversized wet load"})
        self.assertEqual(result["reason"], "unknown-code")

    def test_chinese_and_english_phrases_identify_same_route(self):
        for phrase in ("甩干衣物过多", "Oversized wet load"):
            with self.subTest(phrase=phrase):
                result = intent.detect(self.manual, {"symptom": phrase})
                self.assertEqual((result["route"], result["confidence"]), ("wash-load", 1.0))

    def test_tied_symptoms_require_a_display_code(self):
        result = intent.detect(self.manual, {"symptom": "oversized wet load repeating display code"})
        self.assertEqual(result["candidates"], ["display-loop", "wash-load"])
        self.assertEqual(result["state"], "needs-display-code")

    def test_hazard_overrides_valid_code(self):
        for phrase in ("The case is giving off SMOKE.", "机器冒烟。"):
            with self.subTest(phrase=phrase):
                flagged = intent.detect(self.manual, {"fault_code": "E42", "symptom": phrase})
                self.assertEqual(flagged["state"], "safety-escalation")

    def test_hazard_terms_are_word_bounded(self):
        self.assertFalse(intent.hazard("Smokehouse"))
        self.assertTrue(intent.hazard("There is a burning  smell."))

    def test_ranking_explains_observed_terms_and_reports_no_match(self):
        report = self.call("symptom_candidates", model="45-BA", symptom="oversized wet load")
        self.assertEqual(report["matches"], [
            {"route": "wash-load", "matching_terms": ["load", "oversized", "wet"], "score": 1.0},
        ])
        self.assertEqual(self.call("symptom_candidates", model="45-BA", symptom="blue") ["state"], "no-match")

    def test_operators_cannot_install_arbitrary_question(self):
        fresh = edition(2)
        fresh["routes"][0]["nodes"][0]["question"] = "unsafe-observation"
        with self.assertRaisesRegex(ValueError, "predefined"):
            registry.stage(self.db, fresh)
