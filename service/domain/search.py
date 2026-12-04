"""Paginate the manuals that mention one fault code, freezing each issued page.

A search first fixes the matching model population. Later pages walk only that
population via an advancing model cursor. Issuing a page snapshots the manual
revision and page in force at confirmation time, so concurrent publications or
withdrawals never rewrite an issued page. Reads re-check the current catalog and
only return entries that still match, without refilling the page.
"""
import json

from . import registry, tree


MAX_PAGE_SIZE = 20


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS code_search_runs(
            search TEXT PRIMARY KEY, fault_code TEXT NOT NULL,
            next_model TEXT NOT NULL, exhausted INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS code_search_pages(
            search TEXT NOT NULL REFERENCES code_search_runs(search),
            page INTEGER NOT NULL, exhausted INTEGER NOT NULL,
            entries TEXT NOT NULL, PRIMARY KEY(search,page)
        )
    """)


def _identifier(data):
    return registry.key(data.get("search"), "search")


def _page_size(data):
    size = data.get("page_size", 10)
    if type(size) is not int or not 1 <= size <= MAX_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")
    return size


def _page_number(data):
    page = data.get("page")
    if type(page) is not int or not 1 <= page <= 10_000:
        raise ValueError("page must be a positive integer up to 10000")
    return page


def _load_run(db, name):
    run = db.execute("SELECT * FROM code_search_runs WHERE search=?", (name,)).fetchone()
    if run is None:
        raise ValueError("Unknown code search")
    return run


def _entries_via_content(db, fault_code, start_model, limit):
    sql = """
        SELECT c.model, c.revision, c.route, m.edition, m.content
        FROM appliance_publication p
        JOIN appliance_manual_codes c
          ON c.model = p.model AND c.revision = p.revision AND c.fault_code = ?
        JOIN appliance_manuals m ON m.model = c.model AND m.revision = c.revision
        WHERE p.active = 1 AND (? = '' OR c.model > ?)
        ORDER BY c.model
    """
    parameters = [fault_code, start_model, start_model]
    if limit is not None:
        sql += " LIMIT ?"
        parameters.append(limit)
    rows = db.execute(sql, parameters).fetchall()
    entries = []
    for row in rows:
        content = json.loads(row["content"])
        route = content["routes"][row["route"]]
        section = route["nodes"][route["start"]]["section"]
        source = content["sections"][section]
        entries.append({
            "model": row["model"], "revision": row["revision"], "edition": row["edition"],
            "fault_code": fault_code, "route": row["route"], "section": section,
            "page": source["page"], "title": source["title"],
        })
    return entries


def open_search(db, data):
    name = _identifier(data)
    fault_code = tree.clean_display(data.get("fault_code"))
    existing = db.execute(
        "SELECT fault_code,exhausted FROM code_search_runs WHERE search=?", (name,),
    ).fetchone()
    if existing:
        if existing["fault_code"] != fault_code:
            raise ValueError("A search is bound to one fault code")
        return {"search": name, "fault_code": fault_code, "created": False,
                "complete": bool(existing["exhausted"])}
    db.execute("INSERT INTO code_search_runs VALUES(?,?,?,?)",
               (name, fault_code, "", 0))
    return {"search": name, "fault_code": fault_code, "created": True, "complete": False}


def issue_page(db, data):
    name = _identifier(data)
    page = _page_number(data)
    size = _page_size(data)
    run = _load_run(db, name)
    stored = db.execute(
        "SELECT exhausted,entries FROM code_search_pages WHERE search=? AND page=?",
        (name, page),
    ).fetchone()
    if stored:
        return {"search": name, "page": page, "page_size": size, "issued": False,
                "exhausted": bool(stored["exhausted"]), "entries": json.loads(stored["entries"])}
    expected = db.execute(
        "SELECT count(*) FROM code_search_pages WHERE search=? AND page < ?", (name, page),
    ).fetchone()[0]
    if expected != page - 1:
        raise ValueError("Issue code search pages in order without skipping pages")
    remaining = _entries_via_content(db, run["fault_code"], run["next_model"], None)
    page_entries = remaining[:size]
    exhausted = len(remaining) <= size
    if page_entries:
        next_model = page_entries[-1]["model"]
        # Keyset cursor: only models strictly after the last emitted one remain.
        db.execute("UPDATE code_search_runs SET next_model=?, exhausted=? WHERE search=?",
                   (next_model, int(exhausted), name))
    else:
        db.execute("UPDATE code_search_runs SET exhausted=1 WHERE search=?", (name,))
    db.execute("INSERT INTO code_search_pages VALUES(?,?,?,?)",
               (name, page, int(exhausted), json.dumps(page_entries, ensure_ascii=False)))
    return {"search": name, "page": page, "page_size": size, "issued": True,
            "exhausted": exhausted, "entries": page_entries}


def read_page(db, data):
    name = _identifier(data)
    page = _page_number(data)
    _load_run(db, name)
    stored = db.execute(
        "SELECT entries FROM code_search_pages WHERE search=? AND page=?", (name, page),
    ).fetchone()
    if stored is None:
        raise ValueError("Unknown issued page")
    entries, dropped = [], []
    for entry in json.loads(stored["entries"]):
        reason = _stale_reason(db, entry)
        if reason:
            dropped.append({"model": entry["model"], "reason": reason})
        else:
            entries.append(_refresh(db, entry))
    return {"search": name, "page": page, "entries": entries,
            "dropped": dropped, "returned": len(entries)}


def _stale_reason(db, entry):
    active = db.execute("""
        SELECT p.revision FROM appliance_publication p
        WHERE p.model=? AND p.active=1
    """, (entry["model"],)).fetchone()
    if active is None:
        return "manual-withdrawn"
    present = db.execute("""
        SELECT 1 FROM appliance_manual_codes
        WHERE model=? AND revision=? AND fault_code=?
    """, (entry["model"], active["revision"], entry["fault_code"])).fetchone()
    if present is None:
        return "fault-code-removed"
    return None


def _refresh(db, entry):
    row = db.execute("""
        SELECT c.revision, c.route, m.edition, m.content
        FROM appliance_publication p
        JOIN appliance_manual_codes c
          ON c.model = p.model AND c.revision = p.revision AND c.fault_code = ?
        JOIN appliance_manuals m ON m.model = c.model AND m.revision = c.revision
        WHERE c.model=? AND p.active=1
    """, (entry["fault_code"], entry["model"])).fetchone()
    content = json.loads(row["content"])
    section = content["routes"][row["route"]]["nodes"][
        content["routes"][row["route"]]["start"]]["section"]
    source = content["sections"][section]
    return {**entry, "revision": row["revision"], "edition": row["edition"],
            "route": row["route"], "section": section,
            "page": source["page"], "title": source["title"]}
