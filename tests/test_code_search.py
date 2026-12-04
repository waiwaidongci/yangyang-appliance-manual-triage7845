from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from pathlib import Path

from service.application import Application
from service.domain import search, workflow
from service.domain.registry import code
from tests._appliance import ApplianceCase, SECTIONS


def manual(model, revision, codes=("E42",), page="4"):
    sections = [dict(item) for item in SECTIONS]
    sections[0]["page"] = page
    routes = []
    for index, fault in enumerate(codes):
        route = {
            "route": f"route-{index}",
            "codes": [fault],
            "terms": [f"phrase for {fault}"],
            "start": "done",
            "nodes": [{"node": "done", "kind": "resolved", "section": "panel"}],
        }
        routes.append(route)
    return {"model": model, "revision": revision,
            "edition": f"{model} leaflet revision {revision}",
            "sections": sections, "routes": routes}


MODELS = ["M10", "M20", "M30", "M40", "M50"]


class CodeSearchCase(ApplianceCase):
    def publish_model(self, model, revision=1, codes=("E42",), page="4"):
        self.call("register_model", model=model, category="washer", label=f"{model} washer")
        self.call("stage_manual", **manual(model, revision, codes, page))
        self.call("publish_manual", model=model, revision=revision)

    def publish_catalog(self, codes=("E42",)):
        for model in MODELS:
            self.publish_model(model, codes=codes)

    def open(self, search="shop-floor", fault="E42"):
        return self.call("open_code_search", search=search, fault_code=fault)

    def issue(self, page, size=2, search="shop-floor"):
        return self.call("issue_code_search_page", search=search, page=page, page_size=size)

    def read(self, page, search="shop-floor"):
        return self.call("read_code_search_page", search=search, page=page)


class SearchScopeTests(CodeSearchCase):
    def test_first_search_freezes_sorted_active_scope(self):
        self.publish_catalog()
        self.publish_model("M99", codes=("E99",))  # published but no matching code
        outcome = self.open()
        self.assertTrue(outcome["created"])
        first = self.issue(1)
        self.assertEqual([entry["model"] for entry in first["entries"]], ["M10", "M20"])
        self.assertEqual(first["entries"][0]["fault_code"], "E42")
        self.assertEqual(first["entries"][0]["page"], "4")
        self.assertFalse(first["exhausted"])

    def test_full_width_fault_code_is_normalized(self):
        self.publish_catalog()
        self.assertEqual(self.open(fault="ｅ４２")["fault_code"], "E42")
        self.assertEqual([entry["model"] for entry in self.issue(1)["entries"]], ["M10", "M20"])

    def test_scope_excludes_models_published_after_search_opened(self):
        self.publish_catalog()
        self.open()
        self.issue(1)
        self.publish_model("M05")  # would sort first, but the scope is frozen
        second = self.issue(2)
        self.assertEqual([entry["model"] for entry in second["entries"]], ["M30", "M40"])

    def test_pagination_walks_only_frozen_scope_to_exhaustion(self):
        self.publish_catalog()
        self.open()
        pages = [self.issue(page) for page in (1, 2, 3)]
        self.assertEqual([entry["model"] for entry in pages[0]["entries"]], ["M10", "M20"])
        self.assertEqual([entry["model"] for entry in pages[1]["entries"]], ["M30", "M40"])
        self.assertEqual([entry["model"] for entry in pages[2]["entries"]], ["M50"])
        self.assertTrue(pages[2]["exhausted"])

    def test_reopening_same_search_returns_same_run(self):
        self.publish_catalog()
        first = self.open()
        again = self.open()
        self.assertFalse(again["created"])
        self.assertEqual(again["search"], first["search"])
        with self.assertRaises(ValueError):
            self.call("open_code_search", search="shop-floor", fault_code="E99")

    def test_pages_must_be_issued_in_order(self):
        self.publish_catalog()
        self.open()
        with self.assertRaises(ValueError):
            self.issue(2)


class PageIssuanceTests(CodeSearchCase):
    def test_issuing_an_existing_page_does_not_reoccupy_slots(self):
        self.publish_catalog()
        self.open()
        first = self.issue(1)
        retried = self.issue(1)
        self.assertFalse(retried["issued"])
        self.assertEqual(retried["entries"], first["entries"])

    def test_withdrawn_and_code_dropped_manuals_are_skipped_and_refilled(self):
        self.publish_catalog()
        self.open()
        self.issue(1)  # M10, M20
        # M30 withdraws; M40 publishes rev 2 that no longer carries E42.
        self.call("withdraw_manual", model="M30", revision=1)
        self.call("stage_manual", **manual("M40", 2, codes=("E99",), page="8"))
        self.call("publish_manual", model="M40", revision=2)
        second = self.issue(2)
        self.assertEqual([entry["model"] for entry in second["entries"]], ["M50"])
        self.assertTrue(second["exhausted"])
        self.assertEqual(second["entries"][0]["revision"], 1)

    def test_exhausted_search_issues_empty_final_page_once(self):
        self.publish_catalog()
        self.open()
        self.issue(1, size=5)
        tail = self.issue(2, size=5)
        self.assertEqual(tail["entries"], [])
        self.assertTrue(tail["exhausted"])
        self.assertFalse(self.issue(2, size=5)["issued"])

    def test_full_final_page_is_marked_exhausted_without_extra_lookahead(self):
        self.publish_catalog()  # exactly five matching models
        self.open()
        full = self.issue(1, size=5)
        self.assertEqual([entry["model"] for entry in full["entries"]], MODELS)
        self.assertTrue(full["exhausted"])


class PageReadbackTests(CodeSearchCase):
    def test_readback_returns_only_original_entries_still_matching(self):
        self.publish_catalog()
        self.open()
        issued = self.issue(1)
        self.call("withdraw_manual", model="M10", revision=1)
        self.call("stage_manual", **manual("M20", 2, codes=("E99",), page="8"))
        self.call("publish_manual", model="M20", revision=2)
        view = self.read(1)
        self.assertEqual(view["entries"], [])
        self.assertEqual(view["dropped"], [
            {"model": "M10", "reason": "manual-withdrawn"},
            {"model": "M20", "reason": "fault-code-removed"},
        ])
        self.assertEqual(view["returned"], 0)
        # The stored snapshot remains intact for later reads.
        self.assertEqual(len(self.issue(1)["entries"]), len(issued["entries"]))

    def test_readback_refreshes_live_entry_but_keeps_page_identity(self):
        self.publish_catalog()
        self.open()
        self.issue(1)
        self.call("stage_manual", **manual("M10", 2, codes=("E42",), page="7"))
        self.call("publish_manual", model="M10", revision=2)
        view = self.read(1)
        m10 = next(entry for entry in view["entries"] if entry["model"] == "M10")
        self.assertEqual((m10["revision"], m10["page"]), (2, "7"))
        self.assertEqual(view["dropped"], [])

    def test_unknown_page_cannot_be_read(self):
        self.publish_catalog()
        self.open()
        with self.assertRaises(ValueError):
            self.read(4)

    def test_unknown_search_is_rejected(self):
        with self.assertRaises(ValueError):
            search.read_page(self.db, {"search": "missing", "page": 1})


class SnapshotConcurrencyTests(CodeSearchCase):
    def test_issued_page_pins_revision_at_confirmation_time(self):
        self.publish_catalog()
        self.open()
        first = self.issue(1)
        # A new edition lands after the page was confirmed.
        self.call("stage_manual", **manual("M10", 2, codes=("E42",), page="7"))
        self.call("publish_manual", model="M10", revision=2)
        stored = self.issue(1)
        self.assertEqual(stored["entries"][0]["revision"], 1)
        self.assertEqual(stored["entries"][0]["page"], "4")
        self.assertEqual(first["entries"], stored["entries"])

    def test_parallel_page_requests_issue_one_page(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "search.sqlite"
        app = Application(path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        for model in MODELS:
            app.dispatch("register_model", {"model": model, "category": "washer", "label": model})
            app.dispatch("stage_manual", manual(model, 1))
            app.dispatch("publish_manual", {"model": model, "revision": 1})
        app.dispatch("open_code_search", {"search": "shop-floor", "fault_code": "E42"})
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(
                lambda _: app.dispatch("issue_code_search_page",
                                       {"search": "shop-floor", "page": 1, "page_size": 2}),
                range(8),
            ))
        issued = [result for result, replayed in results if result["issued"]]
        self.assertEqual(len(issued), 1)
        self.assertTrue(all(result["entries"] == issued[0]["entries"] for result, _ in results))
        with app.storage.connection() as db:
            pages = db.execute("SELECT count(*) FROM code_search_pages").fetchone()[0]
        self.assertEqual(pages, 1)


class ValidationTests(CodeSearchCase):
    def test_invalid_paging_inputs(self):
        self.publish_catalog()
        self.open()
        with self.assertRaises(ValueError):
            self.call("issue_code_search_page", search="shop-floor", page=0, page_size=2)
        with self.assertRaises(ValueError):
            self.call("issue_code_search_page", search="shop-floor", page=1, page_size=0)
        with self.assertRaises(ValueError):
            self.call("issue_code_search_page", search="shop-floor", page=1, page_size=search.MAX_PAGE_SIZE + 1)

    def test_unknown_fault_code_opens_empty_search(self):
        self.publish_catalog()
        self.open(search="quiet", fault="E77")
        page = self.call("issue_code_search_page", search="quiet", page=1, page_size=2)
        self.assertEqual(page["entries"], [])
        self.assertTrue(page["exhausted"])

    def test_code_index_tracks_each_revision_independently(self):
        self.publish_model("M10")
        self.call("stage_manual", **manual("M10", 2, codes=("E99",), page="8"))
        rows = self.db.execute(
            "SELECT revision,fault_code FROM appliance_manual_codes WHERE model=? ORDER BY revision",
            ("M10",),
        ).fetchall()
        self.assertEqual([tuple(row) for row in rows], [(1, "E42"), (2, "E99")])
        self.assertEqual(code("  e42 ", "fault"), "E42")
