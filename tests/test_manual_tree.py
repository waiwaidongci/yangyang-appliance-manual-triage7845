from service.domain import tree
from tests._appliance import ApplianceCase, edition


class TreeTests(ApplianceCase):
    def compile(self, manual):
        return tree.compile_manual(manual["sections"], manual["routes"])

    def test_declared_edge_must_exist(self):
        manual = edition()
        manual["routes"][0]["nodes"][0]["yes"] = "missing"
        with self.assertRaisesRegex(ValueError, "missing node"):
            self.compile(manual)

    def test_cycle_unusable(self):
        manual = edition()
        manual["routes"][0]["nodes"][0]["yes"] = "code-repeat"
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.compile(manual)

    def test_unreachable_node_detected(self):
        manual = edition()
        manual["routes"][0]["nodes"].append({"node": "orphan", "kind": "resolved", "section": "panel"})
        with self.assertRaisesRegex(ValueError, "unreachable"):
            self.compile(manual)

    def test_manual_author_cannot_supply_arbitrary_operational_instructions(self):
        manual = edition()
        manual["routes"][1]["nodes"][1]["action"] = "open-case"
        with self.assertRaisesRegex(ValueError, "predefined"):
            self.compile(manual)

    def test_normalized_display_codes_must_be_unique(self):
        manual = edition()
        manual["routes"][0]["codes"] = ["E42", "ｅ４２"]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.compile(manual)

    def test_unknown_section_is_rejected(self):
        manual = edition()
        manual["routes"][0]["nodes"][1]["section"] = "outside"
        with self.assertRaisesRegex(ValueError, "no matching"):
            self.compile(manual)

    def test_compiled_route_keeps_both_endpoints(self):
        compiled = self.compile(edition())
        route = compiled["routes"]["display-loop"]
        root = route["nodes"][route["start"]]
        self.assertEqual(route["nodes"][root["yes"]]["kind"], "support")
        self.assertEqual(route["nodes"][root["no"]]["kind"], "resolved")
