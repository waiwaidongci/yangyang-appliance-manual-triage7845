"""Advance a version-bound diagnostic session and preserve observation receipts."""
import json

from . import intent, registry, tree


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS diagnostic_sessions(
            session TEXT PRIMARY KEY, model TEXT NOT NULL, revision INTEGER NOT NULL, route TEXT NOT NULL,
            node TEXT NOT NULL, position INTEGER NOT NULL, terminal TEXT,
            FOREIGN KEY(model,revision) REFERENCES appliance_manuals(model,revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS diagnostic_observations(
            session TEXT REFERENCES diagnostic_sessions(session), position INTEGER NOT NULL, node TEXT NOT NULL,
            answer TEXT NOT NULL, result_node TEXT NOT NULL, terminal TEXT, PRIMARY KEY(session,position)
        )
    """)


def identifier(data):
    return registry.key(data.get("session"), "session")


def existing(db, name):
    return db.execute("SELECT * FROM diagnostic_sessions WHERE session=?", (name,)).fetchone()


def terminal_reply(state):
    if state == "safety-escalation":
        return {"state": state, "reason": "reported-hazard", "advice": intent.SAFETY_ANSWER}
    return {"state": "support", "reason": "observation-uncertain", "advice": tree.USER_ACTIONS["contact-support"]}


def unavailable(item, manual):
    return {"session": item["session"], "model": item["model"], "state": "manual-changed",
            "old_revision": item["revision"], "current_revision": manual["revision"] if manual else None}


def session_status(item, manual):
    if manual is None or item["revision"] != manual["revision"]:
        return unavailable(item, manual)
    base = {"session": item["session"], "model": item["model"], "revision": item["revision"],
            "route": item["route"], "step": item["position"]}
    if item["terminal"]:
        return {**base, **terminal_reply(item["terminal"])}
    node = manual["routes"][item["route"]]["nodes"][item["node"]]
    return {**base, **intent.present(manual, node)}


def start(db, data, manual, selected):
    name = identifier(data)
    route = manual["routes"][selected["route"]]
    current = existing(db, name)
    if current:
        bound = (current["model"], current["revision"], current["route"])
        incoming = (manual["model"], manual["revision"], route["route"])
        if bound != incoming:
            raise ValueError("Use a new session for a different route or revision")
    else:
        db.execute("INSERT INTO diagnostic_sessions VALUES(?,?,?,?,?,1,NULL)", (
            name, manual["model"], manual["revision"], route["route"], route["start"],
        ))
        current = existing(db, name)
    evidence = session_status(current, manual)
    return {**evidence, "basis": selected["basis"]}


def advance(db, data):
    name = identifier(data)
    item = existing(db, name)
    if not item:
        raise ValueError("Unknown diagnosis session")
    manual = registry.current(db, item["model"])
    if manual is None or item["revision"] != manual["revision"]:
        return unavailable(item, manual)
    route = manual["routes"][item["route"]]
    expected = data.get("step")
    if type(expected) is not int or not 1 <= expected <= 12:
        raise ValueError("Supply the displayed step number")
    if expected < item["position"]:
        prior = db.execute("SELECT * FROM diagnostic_observations WHERE session=? AND position=?",
                           (name, expected)).fetchone()
        if not prior:
            raise ValueError("Observation is unavailable")
        choose = intent.observation(route["nodes"][prior["node"]], data)
        if json.loads(prior["answer"]) != choose or type(json.loads(prior["answer"])) is not type(choose):
            raise ValueError("The previous answer is immutable")
        return {**session_status(item, manual), "replayed_observation": True}
    if item["terminal"] or expected != item["position"]:
        raise ValueError("Diagnosis cannot advance this step")
    node = route["nodes"][item["node"]]
    if node["kind"] != "observe":
        raise ValueError("Diagnosis already reached a final result")
    choose = intent.observation(node, data)
    terminal = None
    successor = item["node"]
    if choose == "hazard":
        terminal = "safety-escalation"
    elif choose == "unsure":
        terminal = "support"
    else:
        successor = node["yes" if choose else "no"]
    db.execute("INSERT INTO diagnostic_observations VALUES(?,?,?,?,?,?)", (
        name, expected, item["node"], json.dumps(choose), successor, terminal,
    ))
    db.execute("UPDATE diagnostic_sessions SET node=?,position=position+1,terminal=? WHERE session=?",
               (successor, terminal, name))
    return {**session_status(existing(db, name), manual), "replayed_observation": False}


def progress(db, data):
    name = identifier(data)
    item = existing(db, name)
    if not item:
        raise ValueError("Unknown diagnosis session")
    manual = registry.current(db, item["model"])
    return session_status(item, manual)


def trace(db, data):
    name = identifier(data)
    item = existing(db, name)
    if not item:
        raise ValueError("Unknown diagnosis session")
    manual = registry.current(db, item["model"])
    state = session_status(item, manual)
    if state["state"] == "manual-changed":
        return {**state, "observations": []}
    route = manual["routes"][item["route"]]
    rows = db.execute("SELECT * FROM diagnostic_observations WHERE session=? ORDER BY position", (name,))
    records = []
    for row in rows:
        node = route["nodes"][row["node"]]
        records.append({"step": row["position"], "question": node["question"], "choice": json.loads(row["answer"]),
                        "evidence": tree.evidence(manual, node), "terminal": row["terminal"]})
    return {**state, "observations": records}


def discard(db, data):
    name = identifier(data)
    item = existing(db, name)
    if item is None:
        return {"session": name, "removed": False, "observations_removed": 0}
    removed = db.execute("DELETE FROM diagnostic_observations WHERE session=?", (name,)).rowcount
    db.execute("DELETE FROM diagnostic_sessions WHERE session=?", (name,))
    return {"session": name, "removed": True, "observations_removed": removed}
