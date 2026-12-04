"""Route model-specific appliance observations to verified manual sections."""
from . import intent, journey, registry, search, tree


def configure(db):
    registry.configure(db)
    journey.configure(db)
    search.configure(db)


def model_lookup(db, data):
    state, candidates = registry.resolve(db, data.get("model"))
    return {"model_status": state, "models": candidates}


def begin_or_preview(db, data, start=False):
    phrase = intent.symptoms(data)
    if intent.hazard(phrase):
        return {"state": "safety-escalation", "reason": "reported-hazard", "advice": intent.SAFETY_ANSWER}
    resolution, matches = registry.resolve(db, data.get("model"))
    if resolution in {"unknown", "ambiguous"}:
        return {"state": "needs-model", "reason": resolution, "candidates": [item["model"] for item in matches]}
    model = matches[0]["model"]
    manual = registry.current(db, model)
    if manual is None:
        return {"state": "support", "reason": "manual-unavailable", "model": model,
                "advice": tree.USER_ACTIONS["contact-support"]}
    selected = intent.detect(manual, data)
    base = {"model": model, "revision": manual["revision"], "model_status": resolution}
    if selected["state"] != "matched":
        return {**base, **selected}
    if start:
        return {**base, **journey.start(db, data, manual, selected)}
    route = manual["routes"][selected["route"]]
    root = route["nodes"][route["start"]]
    return {**base, **selected, **intent.present(manual, root)}


def preview(db, data):
    return begin_or_preview(db, data)


def start(db, data):
    return begin_or_preview(db, data, start=True)


def current_manual(db, data):
    state, options = registry.resolve(db, data.get("model"))
    if state in {"unknown", "ambiguous"}:
        return {"state": "needs-model", "reason": state, "candidates": [option["model"] for option in options]}
    identifier = options[0]["model"]
    item = registry.current(db, identifier)
    if not item:
        return {"state": "unavailable", "model": identifier}
    return {"state": "published", "model": identifier, "revision": item["revision"], "edition": item["edition"],
            "checksum": item["checksum"], "sections": [item["sections"][ref] for ref in sorted(item["sections"])]}


def verify_evidence(db, data):
    model, revision = registry.version(data)
    manual = registry.current(db, model)
    section = tree.slug(data.get("section"), "section")
    checksum = data.get("checksum")
    if manual and manual["revision"] == revision and manual["checksum"] == checksum and section in manual["sections"]:
        source = manual["sections"][section]
        supplied_page = data.get("page", source["page"])
        if supplied_page == source["page"]:
            return {"verified": True, "evidence": tree.evidence(manual, {"section": section})}
    return {"verified": False, "evidence": None}


def routes(db, data):
    identifier = registry.code(data.get("model"), "model")
    manual = registry.current(db, identifier)
    if not manual:
        return {"routes": [], "revision": None}
    summaries = []
    for route in manual["routes"].values():
        first = route["nodes"][route["start"]]
        summaries.append({"route": route["route"], "fault_codes": route["codes"],
                          "evidence": tree.evidence(manual, first), "initial_state": first["kind"]})
    return {"routes": summaries, "revision": manual["revision"]}


def manual_revisions(db, data):
    model = registry.code(data.get("model"), "model")
    versions = db.execute("""
        SELECT m.revision,m.edition,m.checksum,p.active
        FROM appliance_manuals m LEFT JOIN appliance_publication p USING(model,revision)
        WHERE m.model=? ORDER BY m.revision DESC
    """, (model,))
    output = [
        {"revision": row["revision"], "edition": row["edition"], "checksum": row["checksum"],
         "state": ("staged" if row["active"] is None else "published" if row["active"] else "withdrawn")}
        for row in versions
    ]
    current = db.execute("SELECT revision FROM appliance_publication WHERE model=?", (model,)).fetchone()
    if current:
        for version in output:
            if version["revision"] < current["revision"]:
                version["state"] = "superseded"
    return {"model": model, "versions": output}


def open_observations(db, data):
    model = registry.code(data.get("model"), "model")
    manual = registry.current(db, model)
    if manual is None:
        return {"model": model, "observations": []}
    keys = sorted({node["question"] for route in manual["routes"].values()
                   for node in route["nodes"].values() if node["kind"] == "observe"})
    return {"model": model, "revision": manual["revision"], "observations": [
        {"question": question, "prompt": intent.OBSERVATIONS[question]} for question in keys
    ]}


def evidence_locator(db, data):
    model = registry.code(data.get("model"), "model")
    section = tree.slug(data.get("section"), "section")
    manual = registry.current(db, model)
    if manual is None or section not in manual["sections"]:
        return {"model": model, "evidence": None, "routes": []}
    matches = []
    for route in manual["routes"].values():
        nodes = [node for node, definition in route["nodes"].items() if definition["section"] == section]
        if nodes:
            matches.append({"route": route["route"], "nodes": sorted(nodes)})
    return {"model": model, "evidence": tree.evidence(manual, {"section": section}), "routes": matches}


def symptom_candidates(db, data):
    model = registry.code(data.get("model"), "model")
    item = registry.current(db, model)
    if item is None:
        return {"state": "unavailable", "model": model}
    return {"model": model, "revision": item["revision"], **intent.explain_matches(item, data)}


ACTIONS = {
    "register_model": registry.device,
    "resolve_model": model_lookup,
    "model_catalog": registry.catalog,
    "stage_manual": registry.stage,
    "publish_manual": registry.publish,
    "withdraw_manual": registry.withdraw,
    "current_manual": current_manual,
    "manual_revisions": manual_revisions,
    "manual_routes": routes,
    "listed_observations": open_observations,
    "verify_manual_evidence": verify_evidence,
    "locate_manual_evidence": evidence_locator,
    "preview_diagnosis": preview,
    "symptom_candidates": symptom_candidates,
    "start_diagnosis": start,
    "record_observation": journey.advance,
    "diagnosis_progress": journey.progress,
    "diagnosis_trace": journey.trace,
    "discard_diagnosis": journey.discard,
    "open_code_search": search.open_search,
    "issue_code_search_page": search.issue_page,
    "read_code_search_page": search.read_page,
}

REPLAY_ACTIONS = ("register_model", "stage_manual", "open_code_search")
