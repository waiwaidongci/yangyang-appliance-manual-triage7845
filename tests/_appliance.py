from copy import deepcopy
import sqlite3
from unittest import TestCase

from service.domain import workflow


MODEL = {"model": "45-BA", "category": "washer", "label": "Kiri washer", "aliases": ["KIRI-45"]}
MODEL_B = {"model": "46-BA", "category": "washer", "label": "Kiri compact", "aliases": ["KIRI-45"]}
SECTIONS = [
    {"section": "panel", "page": "4", "title": "User control panel"},
    {"section": "support", "page": "9", "title": "Service appointment"},
    {"section": "loads", "page": "11", "title": "Normal wash loads"},
]
ROUTES = [
    {"route": "display-loop", "codes": ["E42"], "terms": ["repeating display code", "屏幕提示重复"],
     "start": "code-repeat", "nodes": [
         {"node": "code-repeat", "kind": "observe", "section": "panel", "question": "display-repeats",
          "yes": "go-support", "no": "standby"},
         {"node": "go-support", "kind": "support", "section": "support", "action": "contact-support"},
         {"node": "standby", "kind": "resolved", "section": "panel"},
     ]},
    {"route": "wash-load", "codes": ["E19"], "terms": ["oversized wet load", "甩干衣物过多"],
     "start": "load-size", "nodes": [
         {"node": "load-size", "kind": "observe", "section": "loads", "question": "large-load",
          "yes": "recheck", "no": "go-support"},
         {"node": "recheck", "kind": "ordinary-check", "section": "loads", "action": "check-load"},
         {"node": "go-support", "kind": "support", "section": "support", "action": "contact-support"},
     ]},
]


def edition(revision=1):
    sections = deepcopy(SECTIONS)
    if revision == 2:
        sections[0]["page"] = "6"
    return {"model": "45-BA", "revision": revision, "edition": f"Retail leaflet revision {revision}",
            "sections": sections, "routes": deepcopy(ROUTES)}


class ApplianceCase(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        workflow.configure(self.db)

    def call(self, operation, **data):
        return workflow.ACTIONS[operation](self.db, data)

    def publish(self, revision=1):
        self.call("register_model", **MODEL)
        self.call("stage_manual", **edition(revision))
        return self.call("publish_manual", model=MODEL["model"], revision=revision)

    def start(self, session="washer-room"):
        return self.call("start_diagnosis", model="KIRI-45", fault_code="E42", session=session)

    def reply(self, choice, step=1, session="washer-room", question="display-repeats"):
        return self.call("record_observation", session=session, step=step, question=question, choice=choice)
