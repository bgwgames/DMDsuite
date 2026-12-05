"""The website plugin - the platform's product website, served AS DATA (PLUGEN).

The site is a JSON document, not a pile of pages: the renderer (in the
DMDsuite dashboard's static folder) reads the document and paints whatever
sections it finds. That is what makes the UI universal and configurable as
plugins are added - a new part of the product is a new section in the
document, and the page grows with it. The owner edits the document from the
dashboard; the plugin stores each saved version in its own table, so every edit
is a revision and the default can always be restored.

What the plugin declares and does:
  * table   website_edits  - one row per saved version of the document
  * routes  GET  /api/website/site            the current document
            POST /api/website/site            save a new revision
            GET  /api/website/history         the revision list
            GET  /api/website/revision/<id>   one old revision, in full
            POST /api/website/reset           back to the shipped default
            GET  /api/website/info            what this plugin is and its rules
  * panel   the office "website" panel
  * rules   no events, no network, no core writes - the document is the only
            data it holds, and removal drops exactly that.
"""
import json
import os
import time

MAX_DOC_CHARS = 200_000


def _default_doc():
    """The shipped document, read from next to this file (a plugin is flat
    .json/.py only, and the default IS data)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "site_default.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _validate(doc):
    """Plain-English refusals, before anything is stored."""
    errors = []
    if not isinstance(doc, dict):
        return ["The document must be a JSON object."]
    brand = doc.get("brand")
    if brand is not None and not isinstance(brand, dict):
        errors.append("'brand' must be an object when it is present.")
    sections = doc.get("sections")
    if not isinstance(sections, list) or not sections:
        errors.append("The document needs a non-empty list of 'sections'.")
    else:
        for i, section in enumerate(sections):
            if not isinstance(section, dict):
                errors.append("Section %d is not an object." % (i + 1))
                continue
            kind = section.get("type")
            if not isinstance(kind, str) or not kind.strip():
                errors.append("Section %d has no 'type' - every section says "
                              "what kind of block it is." % (i + 1))
            for key in ("title", "intro", "body", "eyebrow"):
                value = section.get(key)
                if value is not None and not isinstance(value, str):
                    errors.append("Section %d: '%s' must be text." % (i + 1, key))
            items = section.get("items")
            if items is not None:
                if not isinstance(items, list):
                    errors.append("Section %d: 'items' must be a list." % (i + 1))
                else:
                    for j, item in enumerate(items):
                        if not isinstance(item, dict):
                            errors.append("Section %d, item %d is not an "
                                          "object." % (i + 1, j + 1))
    if len(json.dumps(doc)) > MAX_DOC_CHARS:
        errors.append("The document is larger than %d characters - keep the "
                      "site lean (D10)." % MAX_DOC_CHARS)
    return errors


def _latest(con):
    rows = con.execute(
        "SELECT id, doc, note, saved_at FROM website_edits "
        "ORDER BY id DESC LIMIT 1").fetchall()
    return dict(rows[0]) if rows else None


def install(plugin):
    plugin.table(
        "website_edits",
        "id INTEGER PRIMARY KEY AUTOINCREMENT, doc TEXT NOT NULL, "
        "note TEXT NOT NULL DEFAULT '', saved_at REAL NOT NULL")
    plugin.allow("website.view", role="owner")
    plugin.allow("website.edit", role="owner")
    plugin.panel("office", "website", "Product website")

    def get_site(call):
        row = _latest(call.con)
        if row:
            return {"doc": json.loads(row["doc"]), "edited": True,
                    "revision": row["id"], "saved_at": row["saved_at"],
                    "note": row["note"], "default": _default_doc()}
        return {"doc": _default_doc(), "edited": False, "revision": 0,
                "saved_at": None, "note": "", "default": _default_doc()}

    def save_site(call):
        doc = call.data.get("doc")
        note = str(call.data.get("note") or "")[:200]
        errors = _validate(doc)
        if errors:
            return {"error": "; ".join(errors)}
        call.con.execute(
            "INSERT INTO website_edits(doc, note, saved_at) VALUES (?,?,?)",
            (json.dumps(doc, ensure_ascii=False), note, time.time()))
        row = call.con.execute("SELECT last_insert_rowid() AS id").fetchone()
        return {"ok": True, "revision": row["id"]}

    def get_history(call):
        rows = call.con.execute(
            "SELECT id, note, saved_at, LENGTH(doc) AS size "
            "FROM website_edits ORDER BY id DESC LIMIT 50").fetchall()
        return {"history": [dict(r) for r in rows]}

    def get_revision(call):
        rows = call.con.execute(
            "SELECT id, doc, note, saved_at FROM website_edits WHERE id=?",
            (int(call.params["id"]),)).fetchall()
        if not rows:
            return {"error": "no revision with that number"}
        row = dict(rows[0])
        return {"id": row["id"], "doc": json.loads(row["doc"]),
                "note": row["note"], "saved_at": row["saved_at"]}

    def reset_site(call):
        call.con.execute("DELETE FROM website_edits")
        return {"ok": True, "doc": _default_doc()}

    def get_info(call):
        return {"box": "website", "name": "Product Website",
                "what": "the platform's product website, served as a JSON "
                        "document the renderer paints - editable from the "
                        "dashboard, every save a revision",
                "door": "/api/dmd/website/*  ->  the core's /api/website/*",
                "routes": 6, "panel": "office:website",
                "rules": "no events, no network, no core writes"}

    plugin.route("GET", "/api/website/site", get_site, "website.view")
    plugin.route("POST", "/api/website/site", save_site, "website.edit")
    plugin.route("GET", "/api/website/history", get_history, "website.view")
    plugin.route("GET", "/api/website/revision/<id>", get_revision,
                  "website.view")
    plugin.route("POST", "/api/website/reset", reset_site, "website.edit")
    plugin.route("GET", "/api/website/info", get_info, "website.view")
