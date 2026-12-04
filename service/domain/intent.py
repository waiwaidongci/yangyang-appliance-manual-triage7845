"""Resolve fault codes and compatible observation phrases within one manual."""
from collections import Counter
from fractions import Fraction
import re
from unicodedata import normalize

from . import tree


CHINESE = re.compile(r"[\u3400-\u9fff]+")
WORDS = re.compile(r"[a-z0-9]+")
CAUTION_TERMS = (
    "smoke", "burning smell", "electrical shock", "sparks", "exposed wire", "flooded socket",
    "冒烟", "焦糊味", "漏电", "电火花", "触电", "插座进水",
)
SAFETY_ANSWER = (
    "Stop ordinary troubleshooting and keep clear of the appliance. "
    "Contact local emergency services if there is immediate danger, otherwise contact appliance support."
)
OBSERVATIONS = {
    "display-repeats": "Does the same code still appear on the normal display?",
    "setting-selected": "Is the expected setting shown on the normal control panel?",
    "large-load": "Does the ordinary load exceed the limit printed in the user guide?",
    "vent-covered": "Is anything placed in front of the external ventilation openings?",
    "symptom-persists": "Is the same symptom still visible without opening or moving the unit?",
}
OBSERVATION_CHOICES = {"unsure", "hazard"}


def normalized(value):
    return normalize("NFKC", value).casefold()


def tokens(value):
    words = WORDS.findall(normalized(value))
    for phrase in CHINESE.findall(normalized(value)):
        words.extend(phrase[i:i + 2] for i in range(len(phrase) - 1))
        if len(phrase) == 1:
            words.append(phrase)
    return set(words)


def hazard(value):
    rendered = normalized(value)
    return any(
        term in rendered if CHINESE.search(term) else
        re.search(r"(?<![a-z0-9])" + r"\s+".join(term.split()) + r"(?![a-z0-9])", rendered)
        for term in CAUTION_TERMS
    )


def symptoms(data):
    raw = data.get("symptom")
    if raw is None:
        return ""
    return tree.text(raw, "symptom description", 450)


def score_routes(manual, phrase, threshold=Fraction(2, 5)):
    query = tokens(phrase)
    if not query:
        return []
    source = {}
    for identifier, definition in manual["routes"].items():
        source[identifier] = [tokens(item) for item in definition["terms"]]
    frequency = Counter(term for values in source.values()
                        for term in set().union(*values))
    weights = {term: Fraction(1, frequency[term]) for term in frequency}
    results = []
    for identifier, possible in source.items():
        best = Fraction()
        match = []
        for terms in possible:
            if not terms:
                continue
            hits = sorted(query & terms)
            denominator = sum(weights[term] for term in terms)
            score = sum((weights[term] for term in hits), start=Fraction()) / denominator
            if score > best or (score == best and hits < match):
                best, match = score, hits
        if best >= threshold:
            results.append((identifier, best, match))
    return sorted(results, key=lambda candidate: (-candidate[1], candidate[0]))


def detect(manual, data):
    phrase = symptoms(data)
    if hazard(phrase):
        return {"state": "safety-escalation", "reason": "reported-hazard", "advice": SAFETY_ANSWER}
    raw_code = data.get("fault_code")
    if raw_code is not None:
        code = tree.clean_display(raw_code)
        for identifier, record in manual["routes"].items():
            if code in record["codes"]:
                return {"state": "matched", "route": identifier, "basis": "display-code", "fault_code": code}
        return {"state": "support", "reason": "unknown-code", "fault_code": code,
                "advice": tree.USER_ACTIONS["contact-support"]}
    if not phrase:
        return {"state": "needs-symptom"}
    ranked = score_routes(manual, phrase)
    if not ranked:
        return {"state": "support", "reason": "no-supported-symptom",
                "advice": tree.USER_ACTIONS["contact-support"]}
    route, score, matching = ranked[0]
    competing = [identifier for identifier, rank, _ in ranked if score - rank <= Fraction(1, 10)]
    if len(competing) > 1:
        return {"state": "needs-display-code", "reason": "ambiguous-symptom", "candidates": competing}
    return {"state": "matched", "route": route, "basis": "symptom", "matching_terms": matching,
            "confidence": round(float(score), 4)}


def known_questions(manual):
    for route in manual["routes"].values():
        for node in route["nodes"].values():
            if node["kind"] == "observe" and node["question"] not in OBSERVATIONS:
                raise ValueError("Use a predefined safe observation question")


def explain_matches(manual, data):
    phrase = symptoms(data)
    if hazard(phrase):
        return {"state": "safety-escalation", "reason": "reported-hazard", "advice": SAFETY_ANSWER}
    ranked = score_routes(manual, phrase)
    return {"state": "ranked" if ranked else "no-match", "matches": [
        {"route": identifier, "score": round(float(score), 4), "matching_terms": matched}
        for identifier, score, matched in ranked
    ]}


def observation(node, data):
    if data.get("question") != node["question"]:
        raise ValueError("Answer the current observation")
    choice = data.get("choice")
    if type(choice) is bool or (isinstance(choice, str) and choice in OBSERVATION_CHOICES):
        return choice
    raise ValueError("choice must be true, false, unsure, or hazard")


def present(manual, node):
    descriptor = tree.describe(manual, node)
    if node["kind"] != "observe":
        return descriptor
    return {**descriptor, "prompt": OBSERVATIONS[node["question"]],
            "answers": [True, False, "unsure", "hazard"]}
