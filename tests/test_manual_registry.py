from service.domain import registry
from tests._appliance import ApplianceCase, MODEL, MODEL_B, edition


class RegistryTests(ApplianceCase):
    def test_full_width_alias_resolves(self):
        registry.device(self.db, MODEL)
        resolution, matches = registry.resolve(self.db, "ＫＩＲＩ－４５")
        self.assertEqual(resolution, "alias")
        self.assertEqual([item["model"] for item in matches], ["45-BA"])

    def test_ambiguous_alias_requires_exact_identifier(self):
        registry.device(self.db, MODEL)
        registry.device(self.db, MODEL_B)
        self.assertEqual(registry.resolve(self.db, "KIRI-45")[0], "ambiguous")
        self.assertEqual(registry.resolve(self.db, "46-ba")[0], "exact")

    def test_registered_model_cannot_change_category(self):
        registry.device(self.db, MODEL)
        with self.assertRaises(ValueError):
            registry.device(self.db, MODEL | {"category": "vacuum"})
        self.assertEqual(registry.resolve(self.db, "45-BA")[1][0]["category"], "washer")

    def test_unpublished_version_invisible_to_current_read(self):
        registry.device(self.db, MODEL)
        registry.stage(self.db, edition())
        self.assertIsNone(registry.current(self.db, "45-BA"))
        self.assertEqual(registry.catalog(self.db, {"category": "air-purifier"})["models"], [])

    def test_staging_is_content_addressed_and_immutable(self):
        registry.device(self.db, MODEL)
        original = registry.stage(self.db, edition())
        self.assertEqual(registry.stage(self.db, edition())["checksum"], original["checksum"])
        changed = edition()
        changed["sections"][0]["page"] = "14"
        with self.assertRaises(ValueError):
            registry.stage(self.db, changed)

    def test_withdrawn_manual_can_only_be_followed_by_fresh_revision(self):
        self.publish()
        self.call("withdraw_manual", model="45-BA", revision=1)
        self.assertIsNone(registry.current(self.db, "45-BA"))
        with self.assertRaises(ValueError):
            registry.publish(self.db, {"model": "45-BA", "revision": 1})
        self.publish(2)
        self.assertEqual(registry.current(self.db, "45-BA")["sections"]["panel"]["page"], "6")
