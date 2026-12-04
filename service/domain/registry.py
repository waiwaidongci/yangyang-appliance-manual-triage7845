"""Keep appliance identities and published manual revisions independent of search input."""
import json
import re
from hashlib import sha256
from unicodedata import normalize

from . import intent, tree


MODEL = re.compile(r"[A-Z0-9][A-Z0-9-]{1,31}\Z")
KEY = re.compile(r"[a-z][a-z0-9-]{1,47}\Z")
MANUAL_TYPES = {"washer", "humidifier", "air-purifier", "dishwasher", "vacuum"}


def code(value, name):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text")
    clean = normalize("NFKC", value).strip().upper()
    if not MODEL.fullmatch(clean):
        raise ValueError(f"{name} must be a bounded display code")
    return clean


def key(value, name):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase identifier")
    return value


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS appliance_models(
            model TEXT PRIMARY KEY, category TEXT NOT NULL, label TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS appliance_aliases(
            alias TEXT NOT NULL, model TEXT NOT NULL REFERENCES appliance_models(model),
            PRIMARY KEY(alias,model)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS appliance_manuals(
            model TEXT NOT NULL REFERENCES appliance_models(model), revision INTEGER NOT NULL,
            edition TEXT NOT NULL, checksum TEXT NOT NULL, content TEXT NOT NULL,
            PRIMARY KEY(model,revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS appliance_publication(
            model TEXT PRIMARY KEY, revision INTEGER NOT NULL, active INTEGER NOT NULL,
            FOREIGN KEY(model,revision) REFERENCES appliance_manuals(model,revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS appliance_manual_codes(
            model TEXT NOT NULL, revision INTEGER NOT NULL, fault_code TEXT NOT NULL,
            route TEXT NOT NULL,
            PRIMARY KEY(model,revision,fault_code),
            FOREIGN KEY(model,revision) REFERENCES appliance_manuals(model,revision)
        )
    """)


def device(db, data):
    model = code(data.get("model"), "model")
    category = data.get("category")
    if not isinstance(category, str) or category not in MANUAL_TYPES:
        raise ValueError("Unknown appliance category")
    label = tree.text(data.get("label"), "model label", 100)
    aliases = data.get("aliases", [])
    if not isinstance(aliases, list) or len(aliases) > 12:
        raise ValueError("Provide up to twelve display aliases")
    aliases = sorted({code(alias, "alias") for alias in aliases} - {model})
    previous = db.execute("SELECT category,label FROM appliance_models WHERE model=?", (model,)).fetchone()
    if previous and tuple(previous) != (category, label):
        raise ValueError("Model identity is immutable")
    db.execute("INSERT OR IGNORE INTO appliance_models VALUES(?,?,?)", (model, category, label))
    db.executemany("INSERT OR IGNORE INTO appliance_aliases VALUES(?,?)", [(alias, model) for alias in aliases])
    return {"model": model, "category": category, "aliases": aliases}


def resolve(db, requested):
    model = code(requested, "model")
    real = db.execute("SELECT * FROM appliance_models WHERE model=?", (model,)).fetchone()
    if real:
        return "exact", [dict(real)]
    candidates = [dict(row) for row in db.execute("""
        SELECT m.* FROM appliance_aliases a JOIN appliance_models m USING(model)
        WHERE a.alias=? ORDER BY model
    """, (model,))]
    return ("alias" if len(candidates) == 1 else "ambiguous" if candidates else "unknown"), candidates


def version(data):
    model = code(data.get("model"), "model")
    revision = data.get("revision")
    if type(revision) is not int or not 1 <= revision <= 10_000:
        raise ValueError("revision must be a positive integer up to 10000")
    return model, revision


def stage(db, data):
    model, revision = version(data)
    if not db.execute("SELECT 1 FROM appliance_models WHERE model=?", (model,)).fetchone():
        raise ValueError("Unknown model")
    edition = tree.text(data.get("edition"), "edition label", 100)
    sections = tree.compile_manual(data.get("sections"), data.get("routes"))
    intent.known_questions(sections)
    content = json.dumps(sections, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    checksum = sha256((edition + "\x00" + content).encode()).hexdigest()
    previous = db.execute("SELECT checksum FROM appliance_manuals WHERE model=? AND revision=?",
                          (model, revision)).fetchone()
    if previous and previous["checksum"] != checksum:
        raise ValueError("Manual editions cannot be overwritten")
    db.execute("INSERT OR IGNORE INTO appliance_manuals VALUES(?,?,?,?,?)", (model, revision, edition, checksum, content))
    for identifier, record in sections["routes"].items():
        for fault_code in record["codes"]:
            db.execute(
                "INSERT OR IGNORE INTO appliance_manual_codes VALUES(?,?,?,?)",
                (model, revision, fault_code, identifier),
            )
    return {"model": model, "revision": revision, "checksum": checksum, "routes": len(sections["routes"])}


def publish(db, data):
    model, revision = version(data)
    exists = db.execute("SELECT 1 FROM appliance_manuals WHERE model=? AND revision=?", (model, revision)).fetchone()
    if not exists:
        raise ValueError("Unknown manual edition")
    active = db.execute("SELECT revision,active FROM appliance_publication WHERE model=?", (model,)).fetchone()
    if active and (revision < active["revision"] or (revision == active["revision"] and not active["active"])):
        raise ValueError("Publication requires a fresh revision")
    db.execute("""
        INSERT INTO appliance_publication VALUES(?,?,1)
        ON CONFLICT(model) DO UPDATE SET revision=excluded.revision,active=1
    """, (model, revision))
    return {"model": model, "revision": revision, "state": "published"}


def withdraw(db, data):
    model, revision = version(data)
    result = db.execute("UPDATE appliance_publication SET active=0 WHERE model=? AND revision=?", (model, revision))
    if result.rowcount != 1:
        raise ValueError("Only the current manual edition can be withdrawn")
    return {"model": model, "revision": revision, "state": "withdrawn"}


def current(db, model):
    row = db.execute("""
        SELECT m.* FROM appliance_manuals m JOIN appliance_publication p USING(model,revision)
        WHERE m.model=? AND p.active=1
    """, (model,)).fetchone()
    if row is None:
        return None
    return {field: row[field] for field in ("model", "revision", "edition", "checksum")} | json.loads(row["content"])


def catalog(db, data):
    category = data.get("category")
    if category is not None and (not isinstance(category, str) or category not in MANUAL_TYPES):
        raise ValueError("Unknown appliance category")
    rows = db.execute("""
        SELECT m.model,m.category,m.label,p.revision,p.active
        FROM appliance_models m LEFT JOIN appliance_publication p USING(model)
        WHERE (? IS NULL OR m.category=?) ORDER BY m.model
    """, (category, category))
    return {"models": [dict(row) for row in rows]}
