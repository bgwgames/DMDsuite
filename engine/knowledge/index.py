"""Engine Knowledge System - the index builder (decision D15).

The engine keeps its own machine-readable memory of itself: every plugin
plugin and its purpose, the core schema and its relationships, every API
endpoint, the UI design standards, dependencies between plugins, the
locked decisions, the tests, and where every file lives. UGEN AI retrieves
only the slice it needs for a task (retrieve.py) instead of reading the
whole codebase - which keeps token use low, makes development faster and
makes small local models useful (D16).

Pure Python 3 standard library (D9). Read-only: the schema is read from a
throw-away in-memory database, so building the index never touches
customer data.
"""
import ast
import json
import os
import re

from ..core import db as core_db

SCAN_DIRS = ["engine", "plugins", "dmdsuite", "tools", "tests", "products"]
SKIP_DIRS = {"__pycache__", "data", "dist", "unsloth-tmp", ".git"}


def _purpose(path):
    """One-line purpose of a file: its docstring, heading or name."""
    ext = os.path.splitext(path)[1].lower()
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read(20000)
    except (OSError, UnicodeDecodeError):
        return os.path.basename(path)
    if ext == ".py":
        try:
            doc = ast.get_docstring(ast.parse(text))
        except SyntaxError:
            doc = None
        if doc:
            return doc.strip().splitlines()[0].strip()
    if ext in (".md", ".txt"):
        for line in text.splitlines():
            line = line.strip()
            if line:
                return line.lstrip("#").strip() or os.path.basename(path)
    return os.path.basename(path)


def file_map(root):
    """Every source file and its one-line purpose (D15: file locations)."""
    found = {}
    for name in sorted(os.listdir(root)):
        full = os.path.join(root, name)
        if os.path.isfile(full):
            found[name] = _purpose(full)
    for top in SCAN_DIRS:
        base = os.path.join(root, top)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                found[rel] = _purpose(full)
    return found


def plugin_roots(root):
    """The global plugin folder plus any per-product plugin folders (D14 scope)."""
    roots = [("global", os.path.join(root, "plugins"))]
    products = os.path.join(root, "products")
    if os.path.isdir(products):
        for name in sorted(os.listdir(products)):
            sub = os.path.join(products, name, "plugins")
            if os.path.isdir(sub):
                roots.append((name, sub))
    return [(scope, path) for scope, path in roots if os.path.isdir(path)]


def feature_index(root):
    """Every plugin and its purpose (D15: plugins + dependencies)."""
    plugins = []
    for scope, path in plugin_roots(root):
        for folder in sorted(os.listdir(path)):
            man_path = os.path.join(path, folder, "manifest.json")
            if not os.path.isfile(man_path):
                continue
            with open(man_path, encoding="utf-8") as fh:
                man = json.load(fh)
            plugins.append({
                "id": man["id"],
                "name": man.get("name", man["id"]),
                "version": man.get("version"),
                "scope": scope,   # "global" or the product name (D14)
                "purpose": man.get("description")
                            or man.get("kind")
                            or "(no description yet)",
                "tools": sorted(man.get("capabilities", [])),
                "requires": man.get("requires", []),
                "tables": man.get("tables", []),
                "permissions": man.get("permissions", []),
                "events": man.get("events", {}),
                "panels": man.get("ui", {}),
            })
    return plugins


def schema_index():
    """Core schema + relationships, read from a throw-away in-memory DB."""
    con = core_db.connect(":memory:")
    try:
        core_db.init(con)
        tables = {}
        for (name,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            cols = [r[1] for r in con.execute("PRAGMA table_info(%s)" % name)]
            refs = ["%s(%s)" % (r[2], r[3]) for r in
                    con.execute("PRAGMA foreign_key_list(%s)" % name)]
            tables[name] = {"columns": cols, "references": refs}
        return tables
    finally:
        con.close()


def endpoint_index(root):
    """Every API endpoint: core routes read from web.py + the plugin pattern."""
    path = os.path.join(root, "engine", "core", "web.py")
    core_routes = set()
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for m in re.finditer(r'["\'](/api/[A-Za-z0-9_/*<>\-]+)["\']', text):
            core_routes.add(m.group(1))
    return {
        "core": sorted(core_routes),
        "plugins": {b["id"]: "/api/%s/*" % b["id"]
                     for b in feature_index(root)},
    }


def ui_index(root):
    """AGENT design standards (D12) + every panel any plugin can offer."""
    out = {"design_tokens": None, "standards": [], "panels": {}}
    tokens_path = os.path.join(root, "dmdsuite", "static", "tokens.json")
    if os.path.isfile(tokens_path):
        with open(tokens_path, encoding="utf-8") as fh:
            tokens = json.load(fh)
        out["design_tokens"] = {
            k: (sorted(v) if isinstance(v, dict) else v)
            for k, v in tokens.items()}
    readme = os.path.join(root, "engine", "agent", "README.md")
    if os.path.isfile(readme):
        out["standards"].append(_purpose(readme))
    for plugin in feature_index(root):
        ui = plugin.get("panels") or {}
        office = ui.get("office_panels", [])
        driver = ui.get("driver_panels", [])
        if office or driver:
            out["panels"][plugin["id"]] = {"office": office, "driver": driver}
    return out


def decision_index(root):
    """The locked D decisions, parsed from ENGINE-SPEC.md (D15: previous
    development decisions - the AI is always told what is already locked)."""
    path = os.path.join(root, "ENGINE-SPEC.md")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    start = text.find("2. DECISIONS")
    end = text.find("3. LAYERS")
    section = text[start:end] if start != -1 and end != -1 else text
    blocks = re.split(r"(?m)^(D\d+)\.\s*", section)
    decisions = []
    for i in range(1, len(blocks), 2):
        lines = [l.strip() for l in blocks[i + 1].strip().splitlines()
                 if l.strip()]
        decisions.append({"id": blocks[i],
                          "title": lines[0] if lines else "",
                          "body": " ".join(lines)})
    return decisions


def test_index(root):
    """Every test file, its purpose and how many tests it holds (D15)."""
    tests = []
    tdir = os.path.join(root, "tests")
    if not os.path.isdir(tdir):
        return tests
    for name in sorted(os.listdir(tdir)):
        if not name.endswith(".py") or name == "__init__.py":
            continue
        full = os.path.join(tdir, name)
        with open(full, encoding="utf-8") as fh:
            text = fh.read()
        tests.append({"file": "tests/" + name,
                      "purpose": _purpose(full),
                      "test_count": len(re.findall(r"def test_", text))})
    return tests


def build_index(root):
    """The full Engine Knowledge System index (D15). Rebuilt from source -
    never hand-edited, so it can never drift from the truth."""
    plugins = feature_index(root)
    return {
        "version": 1,
        "plugins": plugins,
        "dependencies": {b["id"]: b["requires"] for b in plugins},
        "schema": schema_index(),
        "endpoints": endpoint_index(root),
        "ui": ui_index(root),
        "decisions": decision_index(root),
        "tests": test_index(root),
        "files": file_map(root),
    }


def write_bundle(index, path):
    """Persist the index as a JSON knowledge bundle (the Support App's AI
    seed per spec section 9)."""
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=2)
    return path
