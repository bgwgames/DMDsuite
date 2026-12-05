"""DMDsuite WORD AUDIT (decision D18) - type up to 5 words, get ONE brief.

The owner types up to FIVE words. The audit reads every text file it can
see in the engine - CORE, PLUGEN, AGENT, SGEN, the Engine Knowledge System,
DMDsuite's own Python and UI, every test, every plugin, every product
and both design documents - and answers one question per word:

    WHERE does this word live, and what may be removed without breaking
    anything?

The answer is returned twice: a machine-readable JSON payload for the
dashboard, and a plain-English BRIEF the owner pastes straight into an
EXTERNAL AI. The brief names each hit by file and line, groups hits by
AREA, labels every hit with a REMOVAL CLASS - what the AI is allowed to do
with THAT KIND of hit - and states the mechanical proof of "I broke nothing"
(the unittest suite, the DMDsuite suite, the PLUGEN guarantee for plugins).

READ-ONLY BY DESIGN (D13 + D18): the audit opens files and never writes a
byte, so it can be pointed at any folder. Junk, binary and live-data files
are never opened. Nothing here changes the engine: the CLEANUP is the
EXTERNAL AI's job, and the brief tells it exactly which rules it may not
break (D7 culture: cleanup is allowed, breakage is refused).

CLI (prints the brief):
    python -m dmdsuite.word_audit oldName anotherName
    python -m dmdsuite.word_audit --json oldName   (the raw payload)
Dashboard (D9 single door):
    POST /api/dmd/scan {"words": ["oldName", "anotherName"]}
"""
import io
import json
import os
import re
import sys
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MAX_WORDS = 5
MIN_WORD_LEN = 2
MAX_WORD_LEN = 40
WORD_SHAPE = re.compile(r"^[0-9A-Za-z_.\-]+$")

# never opened: caches, build output, live data, logs, third-party trees
SKIP_DIRS = {"__pycache__", ".git", ".hg", ".svn", ".idea", ".vscode",
             "node_modules", ".venv", "venv", "data", "dist", "logs",
             "unsloth-tmp", ".pytest_cache", ".mypy_cache", "backups"}
SKIP_SUFFIXES = (".db", ".db-wal", ".db-shm", ".zip", ".png", ".jpg",
                 ".jpeg", ".gif", ".ico", ".pdf", ".pyc", ".log", ".exe",
                 ".dll", ".pyd")
TEXT_EXT = {".py", ".js", ".ts", ".jsx", ".html", ".css", ".json", ".md",
            ".txt", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".csv"}
MAX_FILE_BYTES = 400_000
SNIPPET_CHARS = 150
TOP_FILES_SNIPPETED = 8
MAX_FILES_LISTED = 60

DESIGN_DOCS = ("ENGINE-SPEC.md", "HANDOFF.md")

AREAS = {
    "CORE": "CORE - the always-on heart. A name here is an API, schema or "
            "identity change, not a word.",
    "PLUGEN": "PLUGEN - the plugin engine. It is the only thing that talks to "
            "boxes; its rules are the promise 'removal breaks nothing'.",
    "AGENT": "AGENT - the standard an EXTERNAL AI builds to (design system, "
             "seven-agent hand-off, guarantee).",
    "SGEN": "SGEN - the server/platform layer: one process + DB per business.",
    "ENGINE KNOWLEDGE": "ENGINE KNOWLEDGE SYSTEM - rebuilt from source; fix "
                        "the source, never the index.",
    "ENGINE": "engine code (no pillar folder).",
    "DMDsuite UI": "DMDsuite UI - Language Pile; it may reach the engine only "
                   "through its JSON door (D9) and only design tokens (D12).",
    "DMDsuite": "DMDsuite - the maintenance dashboard's own code.",
    "TESTS": "tests/ - the mechanical proof. Deleting a test deletes the "
             "proof, so it goes only with the thing it proves.",
    "FEATURE BOXES": "plugins/ - plugins. Removal is a supported "
                     "operation (checkbox off + PLUGEN uninstall), not a "
                     "hand-delete.",
    "PRODUCTS": "products/ - per-product checkbox files and scoped plugins.",
    "BUILD TOOLING": "tools/ - the builder; a change here affects every "
                     "package built.",
    "DESIGN DOCS": "ENGINE-SPEC.md / HANDOFF.md - the shared memory; lines "
                   "naming a locked decision are history.",
    "OTHER": "outside the known layout - read it before touching it.",
}

# REMOVAL CLASS -> what the EXTERNAL AI may and may NOT do with this hit.
CLASSES = {
    "protected-history": "DO NOT ERASE. A locked decision (D<number>) or a "
                         "journal line is HISTORY. You may ADD a new record "
                         "and mark the old one retired - you may never delete "
                         "or rewrite what already happened.",
    "engine-code": "RENAME / REWIRE, never delete. This is live engine code: "
                   "change the definition AND every caller, endpoint, table, "
                   "permission and test in ONE pass, then prove both suites "
                   "green. If the rename touches a schema table or column, "
                   "it needs a migration (engine/core/migrate.py), not an "
                   "edit of existing data.",
    "ui-code": "Change the SCREEN and the JSON DOOR in the same pass. The "
               "D9 door check and the D12 token check must stay green, so "
               "no new endpoint, no off-token colors.",
    "plugin": "Do NOT hand-delete the folder. Switch the plugin off in "
                   "products/<name>/product.json (or remove it from the "
                   "checkbox file) and let PLUGEN uninstall it: its tables, "
                   "routes, panels, permissions, listeners and settings go, "
                   "then the segregation test proves the rest still works.",
    "test-or-suite": "Remove ONLY when the thing it proves is gone - and "
                     "update the check counts recorded in HANDOFF.md + "
                     "ENGINE-SPEC.md in the same pass. A red suite blocks "
                     "the build.",
    "code-comment": "SAFE. Rewrite or delete the comment/docstring; the code "
                    "around it is untouched and untested.",
    "docs-prose": "SAFE. Reword or delete in the design documents; keep any "
                  "line that names a locked decision (see protected-history).",
}
CLASS_PRIORITY = ["protected-history", "engine-code", "ui-code",
                  "plugin", "test-or-suite", "code-comment",
                  "docs-prose"]

VERDICTS = {
    "not-present": "NOT PRESENT - nothing to remove anywhere in the engine. "
                   "If you expected hits, the spelling differs or the word "
                   "lives outside this engine folder.",
    "prose-only": "SAFE TO CLEAN UP - every hit is prose. Reword or delete "
                  "freely; nothing mechanical depends on it.",
    "tests-only": "TESTS ONLY - the concept is already gone from the engine "
                  "and only its proof remains. Delete the test/check WITH "
                  "the check count update, then re-run both suites.",
    "box-only": "A FEATURE BOX - turn it off through the checkbox file and "
                "PLUGEN's uninstall; removal then breaks nothing by construction.",
    "live-code": "CODE IS LIVE - this is not a word, it is a name the engine "
                 "runs on. RENAME/REWIRE every caller in one pass; deleting "
                 "it outright WILL break something.",
    "mixed": "MIXED - apply the rule of each REMOVAL CLASS separately: clean "
             "the prose, rewire the code, unbox the plugin, keep the history.",
}


class AuditError(Exception):
    """Plain-English refusal - the dashboard shows it as-is (never a trace)."""


# ----------------------------------------------------------------- input
def clean_words(raw):
    """Accept a list, or one string of words separated by spaces/commas.
    Up to MAX_WORDS words, each 2-40 chars, letters/digits/._- only."""
    if isinstance(raw, str):
        parts = re.split(r"[,;\s]+", raw)
    else:
        parts = list(raw or [])
    words, seen = [], set()
    for part in parts:
        word = (part or "").strip()
        if not word:
            continue
        if len(word) < MIN_WORD_LEN:
            raise AuditError("a word must be at least %d characters: %r"
                             % (MIN_WORD_LEN, word))
        if len(word) > MAX_WORD_LEN:
            raise AuditError("%r is too long - a word is up to %d characters"
                             % (word, MAX_WORD_LEN))
        if not WORD_SHAPE.match(word):
            raise AuditError("%r is not a plain word - letters, digits and "
             "._- only (no spaces, punctuation or patterns)" % word)
        if word.lower() in seen:
            continue
        seen.add(word.lower())
        words.append(word)
    if not words:
        raise AuditError("type at least one word to look for")
    if len(words) > MAX_WORDS:
        raise AuditError("the audit takes at least ONE and at most %d words - "
                         "you gave %d: %s" % (MAX_WORDS, len(words),
                                              ", ".join(words)))
    return words


def _match(word, whole_word=True):
    body = re.escape(word)
    if whole_word:
        # a word boundary that also respects identifier middles (dmd_ping)
        return re.compile(r"(?<![0-9A-Za-z_])%s(?![0-9A-Za-z_])" % body,
                          re.IGNORECASE)
    return re.compile(body, re.IGNORECASE)


# ------------------------------------------------------------------ areas
def area_of(rel):
    path = rel.replace(os.sep, "/").split("/")
    top = path[0]
    if top == "engine":
        sub = path[1] if len(path) > 1 else ""
        return {"core": "CORE", "plugins": "PLUGEN", "agent": "AGENT",
                "fleet": "SGEN", "knowledge": "ENGINE KNOWLEDGE"}.get(
                    sub, "ENGINE")
    if top == "dmdsuite":
        return "DMDsuite UI" if len(path) > 1 and path[1] == "static" \
            else "DMDsuite"
    if top == "tests":
        return "TESTS"
    if top == "plugins":
        return "FEATURE BOXES"
    if top == "products":
        return "PRODUCTS"
    if top == "tools":
        return "BUILD TOOLING"
    if top in DESIGN_DOCS:
        return "DESIGN DOCS"
    return "OTHER"


# ------------------------------------------------- prose vs live code
def _py_prose_lines(src):
    """Line numbers in a .py file that are comments or docstrings.
    Returns None if the file cannot be tokenized (then every hit is
    treated as live code - the conservative choice)."""
    lines = set()
    try:
        prev = tokenize.NEWLINE
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                lines.add(tok.start[0])
            elif tok.type == tokenize.STRING and prev in (
                    tokenize.NEWLINE, tokenize.NL, tokenize.INDENT):
                # a statement-level string = a docstring
                for n in range(tok.start[0], tok.end[0] + 1):
                    lines.add(n)
            if tok.type not in (tokenize.INDENT, tokenize.DEDENT):
                prev = tok.type
    except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
        return None
    return lines


def _is_prose(rel, text, py_prose, lineno):
    ext = os.path.splitext(rel)[1].lower()
    if ext == ".py":
        if py_prose is None:
            return False
        return lineno in py_prose
    stripped = text.strip()
    if ext in (".md", ".txt"):
        return True          # prose files: every line is prose
    if ext in (".json", ".yaml", ".yml"):
        return False         # config values are live
    return stripped.startswith(("#", "//", "/*", "*", "/*=", "<!--", "-->",
                                "*/", " *"))


# ----------------------------------------------------------------- scan
def _iter_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                            if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, name), root)
            if os.path.splitext(name)[1].lower() not in TEXT_EXT:
                continue
            if name.lower().endswith(SKIP_SUFFIXES):
                continue
            path = os.path.join(dirpath, name)
            try:
                if os.path.getsize(path) > MAX_FILE_BYTES:
                    continue
                with open(path, "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue
            if b"\0" in raw[:4096]:
                continue
            try:
                yield rel, raw.decode("utf-8")
            except UnicodeDecodeError:
                continue


def audit(words_raw, root=None, whole_word=True):
    """The scan. Returns the payload the dashboard and the brief both use.
    READ-ONLY: files are opened, never written."""
    words = clean_words(words_raw)
    root = os.path.abspath(root or ROOT)
    patterns = {w: _match(w, whole_word) for w in words}
    per_word = {w: {"hits": 0, "files": {}, "code_hits": 0, "prose_hits": 0}
                for w in words}
    files_scanned = 0

    for rel, src in _iter_files(root):
        files_scanned += 1
        rel = rel.replace(os.sep, "/")
        area = area_of(rel)
        py_prose = _py_prose_lines(src) if rel.endswith(".py") else None
        in_doc = rel in DESIGN_DOCS
        lines = src.splitlines()
        doc_line_is_history = [bool(re.search(r"\bD\d+\b", ln))
                              for ln in lines] if in_doc else []
        for lineno, text in enumerate(lines, 1):
            for word in words:
                found = patterns[word].findall(text)
                if not found:
                    continue
                prose = _is_prose(rel, text, py_prose, lineno)
                if in_doc:
                    if doc_line_is_history[lineno - 1]:
                        cls = "protected-history"
                    elif prose:
                        cls = "docs-prose"
                    else:
                        cls = "docs-prose"
                else:
                    cls = _area_class(area, rel, prose)
                bucket = per_word[word]
                record = bucket["files"].get(rel)
                if record is None:
                    record = {"file": rel, "area": area, "hits": 0,
                              "code_hits": 0, "prose_hits": 0,
                              "classes": {}, "examples": []}
                    bucket["files"][rel] = record
                record["hits"] += len(found)
                bucket["hits"] += len(found)
                if prose:
                    record["prose_hits"] += len(found)
                    bucket["prose_hits"] += len(found)
                else:
                    record["code_hits"] += len(found)
                    bucket["code_hits"] += len(found)
                record["classes"][cls] = record["classes"].get(cls, 0) + len(
                    found)
                if len(record["examples"]) < 3:
                    stripped = " ".join(text.split())
                    record["examples"].append(
                        {"line": lineno, "kind": "prose" if prose else "code",
                         "class": cls,
                         "text": stripped[:SNIPPET_CHARS]})

    payload = {"mode": "word-audit", "root": root.replace(os.sep, "/"),
               "words": words, "whole_word": whole_word,
               "files_scanned": files_scanned,
               "read_only": True,
               "never_opened": sorted(SKIP_DIRS),
               "per_word": [], "totals": {}, "class_totals": {}}
    for word in words:
        bucket = per_word[word]
        files = sorted(bucket["files"].values(),
                       key=lambda r: (-r["hits"], r["file"]))
        areas, classes = {}, {}
        for rec in files:
            a = areas.setdefault(rec["area"], {"files": 0, "hits": 0})
            a["files"] += 1
            a["hits"] += rec["hits"]
            for cls, n in rec["classes"].items():
                classes[cls] = classes.get(cls, 0) + n
        present = sorted(classes)
        codeish = {"engine-code", "ui-code", "plugin", "test-or-suite"}
        live = sorted(set(present) & codeish)
        if not files:
            verdict = "not-present"
        elif set(present) <= {"docs-prose", "code-comment"}:
            verdict = "prose-only"
        elif set(present) <= {"test-or-suite"}:
            verdict = "tests-only"
        elif set(present) <= {"plugin"}:
            verdict = "box-only"
        elif live == ["engine-code"] or live == ["ui-code"]:
            verdict = "live-code"
        elif live:
            verdict = "mixed"
        else:
            verdict = "mixed"
        payload["per_word"].append({
            "word": word, "hits": bucket["hits"], "files": len(files),
            "verdict": VERDICTS[verdict], "verdict_id": verdict,
            "areas": sorted(areas.items(), key=lambda kv: (-kv[1]["hits"],
                                                          kv[0])),
            "classes": [{ "class": cls, "hits": n, "what": CLASSES[cls]}
                        for cls, n in sorted(classes.items(),
                                             key=lambda kv: (-kv[1], kv[0]))],
            "file_list": [{k: rec[k] for k in
                          ("file", "hits", "area", "code_hits", "prose_hits")}
                         for rec in files[:MAX_FILES_LISTED]],
            "truncated_files": max(0, len(files) - MAX_FILES_LISTED),
            "examples": [{ "file": rec["file"], "area": rec["area"],
                          "examples": rec["examples"]}
                         for rec in files[:TOP_FILES_SNIPPETED]],
        })
        for cls, n in classes.items():
            payload["class_totals"][cls] = payload["class_totals"].get(
                cls, 0) + n
    payload["totals"] = {
        "hits": sum(w["hits"] for w in payload["per_word"]),
        "files": len({rec["file"] for w in per_word.values()
                      for rec in w["files"].values()}),
        "words_found": sum(1 for w in payload["per_word"] if w["hits"]),
    }
    payload["brief_markdown"] = build_brief(payload)
    return payload


def _area_class(area, rel, prose):
    if area in ("CORE", "PLUGEN", "AGENT", "SGEN", "ENGINE KNOWLEDGE",
                "ENGINE", "DMDsuite", "BUILD TOOLING", "PRODUCTS"):
        return "code-comment" if prose else "engine-code"
    if area == "DMDsuite UI":
        return "code-comment" if prose else "ui-code"
    if area in ("TESTS",):
        return "code-comment" if prose else "test-or-suite"
    if area == "FEATURE BOXES":
        return "code-comment" if prose else "plugin"
    if rel.endswith(".md"):
        return "docs-prose"
    return "code-comment" if prose else "engine-code"


# ------------------------------------------------------------------ brief
VERIFY = [
    "python -m unittest discover -s tests   -> ALL green. A red suite blocks "
    "the build; tests/test_unbreakable.py is the engine's own promise, and "
    "tests/test_dmdsuite.py is what proves the DMDsuite suite itself is green.",
    "python -c \"from dmdsuite import suites; r = suites.run_all(); "
    "print(r['all_green'], r['summary'])\"   -> True with 0 fails (every pillar "
    "check on a synthetic instance; only the honest not-built-yet SGEN checks "
    "may skip).",
    "python -m dmdsuite.word_audit <the same words>   -> re-run the audit: the "
    "hits you meant to erase must be gone, and only protected history may "
    "remain.",
    "python tools\\build.py <product> --check   -> validate + test + package "
    "the product AFTER the change, and install it on a throw-away instance.",
    "FOR A FEATURE BOX: switch it off in products/<name>/product.json and let "
    "PLUGEN uninstall it, then run tests/test_segregation.py - removal is a "
    "supported operation, never a hand-delete.",
    "FINISH THE PASS: python -m unittest discover -s tests again + a fresh "
    "WORD AUDIT, then update ENGINE-SPEC.md and HANDOFF.md together.",
]

RULES = [
    "NOTHING MAY BREAK. 'It works' is not evidence here: after the change "
    "BOTH suites must be green (see VERIFY). If you cannot reach green, "
    "STOP and say what still depends on the word, in plain English.",
    "ONE PASS. A rename/rewrite must land with its callers, endpoints, "
    "permissions, tables, panels, tests and UI in the SAME change. Half a "
    "rename is worse than none (D7: never half-built).",
    "PROTECTED HISTORY IS NOT DEBT. Lines in ENGINE-SPEC.md / HANDOFF.md "
    "that name a locked decision (D<number>) or record a past session are "
    "history: add a new decision record and mark the old one retired; "
    "never delete or rewrite what happened.",
    "LIVE DATA IS OFF LIMITS. Never open, edit or delete data/, *.db, "
    "data/fleet/, dist/, backups, __pycache__ or build output. A schema "
    "name change needs a migration (engine/core/migrate.py), not an edit of "
    "existing rows.",
    "THE REFERENCE COPY IS READ-ONLY. 'First Call MDS - Copy' and any file "
    "outside this engine folder must not be touched.",
    "THE RULES OF THE PILLARS STILL APPLY: no third-party package ever (D9 "
    "stdlib lock-in, scanned on every run); a plugin never imports "
    "another plugin (rule 1) and owns only its declared tables (rule 2); the "
    "core stays generic - a new tool goes in engine/plugins/contract.py "
    "(D6); UIs stay HTML/CSS/JS/TS reaching the engine only through the JSON "
    "door (D9) painted only from the design tokens (D12).",
    "UPDATE THE SHARED MEMORY: ENGINE-SPEC.md and HANDOFF.md change "
    "together, and the check counts they record must match the suite you "
    "ship.",
    "REPORT IN PLAIN ENGLISH: what you removed, what you renamed, what you "
    "dared not touch and why, plus the diff and the green suite output.",
]


def build_brief(payload):
    words = payload["words"]
    out = []
    out.append("WORD AUDIT BRIEF - Dispatch Engine (DMDsuite, decision D18)")
    out.append("")
    out.append("Scanned read-only: %d text files under %s"
               % (payload["files_scanned"], payload["root"]))
    out.append("Words: %s" % ", ".join(payload["words"]))
    out.append("Total hits: %d in %d files (%d of %d words appear anywhere)."
               % (payload["totals"]["hits"], payload["totals"]["files"],
                  payload["totals"]["words_found"], len(words)))
    out.append("The audit changed NOTHING. It only read.")
    out.append("")
    out.append("MISSION: you are being asked to remove / clean up every trace "
               "of these words. Cleanup is allowed; breakage is refused.")
    out.append("")
    out.append("THE RULES YOU MUST FOLLOW")
    for i, rule in enumerate(RULES, 1):
        out.append("  %d. %s" % (i, rule))
    out.append("")
    out.append("REMOVAL CLASSES - what may be done with each KIND of hit")
    for cls in CLASS_PRIORITY:
        out.append("  - %s: %s" % (cls, CLASSES[cls]))
    out.append("")
    out.append("PER WORD")
    for entry in payload["per_word"]:
        out.append("")
        out.append('  WORD "%s" - %d hits in %d files - %s'
                   % (entry["word"], entry["hits"], entry["files"],
                      entry["verdict"]))
        if entry["areas"]:
            out.append("    areas: " + ", ".join(
                "%s %d hit(s) in %d file(s)"
                % (a[0], a[1]["hits"], a[1]["files"])
                for a in entry["areas"]))
            for a in entry["areas"]:
                out.append("      %s = %s" % (a[0], AREAS[a[0]]))
        for c in entry["classes"]:
            out.append("    %s (%d hit(s)) -> %s" % (c["class"], c["hits"],
                                                    c["what"]))
        if entry["file_list"]:
            out.append("    every file to clean: ")
            for rec in entry["file_list"]:
                out.append("      %s  (%s hits, %s)"
                          % (rec["file"], rec["hits"], rec["area"]))
            if entry["truncated_files"]:
                out.append("      ... and %d more file(s) - list them with a "
                            "re-run before you start."
                           % entry["truncated_files"])
        for rec in entry["examples"]:
            for ex in rec["examples"]:
                out.append('      %s:%d [%s/%s] "%s"'
                          % (rec["file"], ex["line"], rec["area"],
                             ex["class"], ex["text"]))
    out.append("")
    out.append("HIT COUNT BY CLASS ACROSS ALL WORDS")
    for cls, n in sorted(payload["class_totals"].items(),
                         key=lambda kv: (-kv[1], kv[0])):
        out.append("  %s: %d" % (cls, n))
    out.append("")
    out.append("VERIFY BEFORE YOU SUBMIT (all must pass)")
    for line in VERIFY:
        out.append("  %s" % line)
    out.append("")
    out.append("IF YOU CANNOT MAKE IT GREEN: do not half-delete. Leave the "
               "tree untouched, and report in plain English what still "
               "depends on each word, file by file.")
    out.append("")
    return "\n".join(out)


def main(argv=None):
    argv = list(sys.argv[1:]) if argv is None else list(argv)
    want_json = False
    words = []
    for arg in argv:
        if arg in ("-h", "--help"):
            print("usage: python -m dmdsuite.word_audit [--json] "
                  "word [word ...]  (1 to 5 words)")
            return 0
        if arg == "--json":
            want_json = True
        else:
            words.append(arg)
    try:
        result = audit(words)
    except AuditError as e:
        print("word audit refused: %s" % e)
        return 2
    if want_json:
        print(json.dumps(result, indent=2))
    else:
        print(result["brief_markdown"])
        print("\n(words: %s)" % ", ".join(result["words"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
