"""Compile finite yes/no observation trees with version-scoped manual anchors."""
import re
from unicodedata import normalize


SLUG = re.compile(r"[a-z][a-z0-9-]{1,47}\Z")
DISPLAY = re.compile(r"[A-Z0-9][A-Z0-9-]{1,31}\Z")
USER_ACTIONS = {
    "wipe-exterior": "If the unit is off and safely accessible, wipe accessible exterior surfaces with a dry cloth.",
    "check-settings": "Review the normal settings on the user-facing control panel.",
    "check-load": "Compare the ordinary load with the user handbook's stated load limit.",
    "leave-clear": "Keep the area around the appliance clear and leave normal ventilation openings unobstructed.",
    "contact-support": "Stop ordinary troubleshooting and contact the appliance support service.",
}
TERMINALS = {"ordinary-check", "support", "resolved"}


def text(value, name, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f"{name} needs 1 to {maximum} characters")
    return value.strip()


def slug(value, name):
    if not isinstance(value, str) or not SLUG.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase identifier")
    return value


def clean_display(value):
    raw = normalize("NFKC", text(value, "fault code", 32)).strip().upper()
    if not DISPLAY.fullmatch(raw):
        raise ValueError("Fault code contains invalid characters")
    return raw


def list_strings(values, name, limit, size, formatter=None):
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"{name} needs at most {limit} items")
    clean = [formatter(value) if formatter else text(value, name, size) for value in values]
    if len(set(clean)) != len(clean):
        raise ValueError(f"Duplicate {name} values")
    return clean


def compile_sections(raw):
    sections = {}
    if not isinstance(raw, list) or not 1 <= len(raw) <= 40:
        raise ValueError("Provide one to forty manual references")
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Manual reference must be an object")
        section = slug(item.get("section"), "section identifier")
        if section in sections:
            raise ValueError("Repeated section identifier")
        sections[section] = {"section": section, "page": text(item.get("page"), "page label", 20),
                             "title": text(item.get("title"), "section title", 100)}
    return sections


def node_values(raw, sections):
    if not isinstance(raw, dict):
        raise ValueError("Tree node must be an object")
    identifier = slug(raw.get("node"), "node identifier")
    section = slug(raw.get("section"), "node section")
    if section not in sections:
        raise ValueError("Node has no matching manual reference")
    if raw.get("kind") == "observe":
        question = slug(raw.get("question"), "observation identifier")
        return identifier, {"kind": "observe", "section": section, "question": question,
                            "yes": slug(raw.get("yes"), "positive branch"),
                            "no": slug(raw.get("no"), "negative branch")}
    outcome = raw.get("kind")
    action = raw.get("action")
    if not isinstance(outcome, str) or outcome not in TERMINALS:
        raise ValueError("Unsupported diagnosis outcome")
    if outcome == "resolved" and action is not None:
        raise ValueError("Resolved observations require no further action")
    if outcome != "resolved" and (not isinstance(action, str) or action not in USER_ACTIONS):
        raise ValueError("Advice must reference a predefined user-safe action")
    if outcome == "support" and action != "contact-support":
        raise ValueError("Support outcomes must escalate directly")
    if outcome == "ordinary-check" and action == "contact-support":
        raise ValueError("Escalation must be represented by a support outcome")
    return identifier, {"kind": outcome, "section": section, "action": action}


def check_graph(nodes, start):
    active = set()
    visited = set()

    def visit(identifier, depth):
        if depth > 12:
            raise ValueError("Decision tree paths cannot exceed twelve steps")
        if identifier in active:
            raise ValueError("Decision tree contains a cycle")
        if identifier not in nodes:
            raise ValueError("Decision branch points to a missing node")
        active.add(identifier)
        visited.add(identifier)
        node = nodes[identifier]
        if node["kind"] == "observe":
            visit(node["yes"], depth + 1)
            visit(node["no"], depth + 1)
        active.remove(identifier)

    visit(start, 1)
    if set(nodes) != visited:
        raise ValueError("Manual contains unreachable decision nodes")


def compile_route(raw, sections):
    if not isinstance(raw, dict):
        raise ValueError("Diagnosis route must be an object")
    route = slug(raw.get("route"), "route identifier")
    codes = list_strings(raw.get("codes", []), "fault codes", 10, 32, clean_display)
    hints = list_strings(raw.get("terms", []), "symptom terms", 16, 80)
    if not codes and not hints:
        raise ValueError("Route requires a fault code or symptom phrase")
    nodes_raw = raw.get("nodes")
    if not isinstance(nodes_raw, list) or not 1 <= len(nodes_raw) <= 28:
        raise ValueError("A route requires one to twenty-eight decision nodes")
    nodes = {}
    for entry in nodes_raw:
        identifier, node = node_values(entry, sections)
        if identifier in nodes:
            raise ValueError("Repeated tree node identifier")
        nodes[identifier] = node
    questions = [node["question"] for node in nodes.values() if node["kind"] == "observe"]
    if len(questions) != len(set(questions)):
        raise ValueError("Each observation code must identify one decision node")
    start = slug(raw.get("start"), "initial node")
    check_graph(nodes, start)
    return route, {"route": route, "codes": sorted(codes), "terms": sorted(hints), "start": start, "nodes": nodes}


def compile_manual(raw_sections, raw_routes):
    sections = compile_sections(raw_sections)
    if not isinstance(raw_routes, list) or not 1 <= len(raw_routes) <= 16:
        raise ValueError("Provide one to sixteen routes")
    routes = {}
    code_targets = set()
    for raw in raw_routes:
        identifier, record = compile_route(raw, sections)
        if identifier in routes or code_targets.intersection(record["codes"]):
            raise ValueError("Route identifiers and fault codes must be unique in a manual")
        routes[identifier] = record
        code_targets.update(record["codes"])
    return {"sections": sections, "routes": routes}


def evidence(manual, node):
    source = manual["sections"][node["section"]]
    return {**source, **{field: manual[field] for field in ("model", "revision", "edition", "checksum")}}


def describe(manual, node):
    reply = {"state": node["kind"], "evidence": evidence(manual, node)}
    if node["kind"] == "observe":
        return {**reply, "question": node["question"], "answers": [True, False]}
    action = node["action"]
    return {**reply, "action": action, "advice": USER_ACTIONS.get(action)}
