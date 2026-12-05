"""Engine Knowledge System - retrieval (decision D15).

The point of the index is that an EXTERNAL AI building on the engine NEVER
reads the whole codebase: through AGENT it asks a question and receives only
the relevant entries. Simple, deterministic keyword scoring with inverse
document frequency - no third-party packages (D9), fast enough for retrieval
by any external AI (D15).
"""
import json
import math
import re


def _tokenize(text):
    return [t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) > 2]


def _entries(index):
    """Flatten the index into (section, id, text) triples."""
    out = []
    for b in index.get("plugins", []):
        out.append(("plugin", b["id"], json.dumps(b)))
    for table, info in index.get("schema", {}).items():
        out.append(("schema", table, "columns: %s; references: %s" % (
            ", ".join(info["columns"]),
            ", ".join(info["references"]) or "none")))
    for route in index.get("endpoints", {}).get("core", []):
        out.append(("endpoint", route, "core API endpoint " + route))
    for fid, pattern in index.get("endpoints", {}).get("plugins", {}).items():
        out.append(("endpoint", fid, "plugin API endpoints under " + pattern))
    ui = index.get("ui", {})
    if ui.get("design_tokens"):
        out.append(("ui", "design-tokens", json.dumps(ui["design_tokens"])))
    for fid, panels in ui.get("panels", {}).items():
        out.append(("ui", fid, json.dumps(panels)))
    for d in index.get("decisions", []):
        out.append(("decision", d["id"], d["title"] + " - " + d["body"]))
    for t in index.get("tests", []):
        out.append(("test", t["file"],
                    "%s (%d tests)" % (t["purpose"], t["test_count"])))
    for path, purpose in index.get("files", {}).items():
        out.append(("file", path, purpose))
    return out


def retrieve(index, query, limit=8):
    """Only the entries relevant to the query - never the whole codebase."""
    entries = _entries(index)
    terms = _tokenize(query)
    if not entries or not terms:
        return []
    docs = [set(_tokenize(eid + " " + text)) for _s, eid, text in entries]
    n = len(docs)
    df = {t: sum(1 for d in docs if t in d) for t in set(terms)}
    scored = []
    for (section, eid, text), doc in zip(entries, docs):
        score = sum(1 + math.log(n / max(1, df[t]))
                    for t in terms if t in doc)
        if score > 0:
            scored.append({"section": section, "id": eid,
                           "score": round(score, 3), "text": text})
    scored.sort(key=lambda e: (-e["score"], e["section"], e["id"]))
    return scored[:limit]


def context_pack(index, query, limit=8):
    """A plain-text slice of the engine for an external AI to work from (D15)."""
    hits = retrieve(index, query, limit)
    lines = ["# ENGINE KNOWLEDGE - retrieved for: %s" % query]
    if not hits:
        lines.append("(no relevant entries found)")
    for h in hits:
        lines.append("\n## [%s] %s\n%s" % (h["section"], h["id"], h["text"]))
    return "\n".join(lines)
