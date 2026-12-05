"""AGENT's guarantee - the mechanical bar a plugin must pass (D7 culture).

The model-calling pipeline is gone (D17): an EXTERNAL AI writes the plugin,
guided by AGENT's hand-off (agents.agent_brief). AGENT's job is the part that
can never be trusted to a stranger - the MECHANICAL verification that the plugin
holds the same D bar hand-written code passes, and the refusal that leaves
nothing behind.

verify_box() is what an external AI (or a CI step) calls on a plugin folder after
writing it. It checks, in order:

    1. structure - the plugin is flat .json/.py only, and its manifest id matches
       its folder name;
    2. security  - the forbidden-pattern scan (D9: no raw sqlite3/socket/network/
       subprocess/eval in a plugin);
    3. scope     - the plugin sits exactly where its scope says: "global" in
       plugins/, "product" in products/<name>/plugins/ and never the other;
    4. PLUGEN guarantee - contract check -> install on a throw-away in-memory
       instance -> clean removal (the same bar every hand-written plugin passes).

A plugin that fails ANY check is DELETED and the request is refused in plain
English, so an external AI can never leave a half-built or rule-breaking plugin
on a live engine.
"""
import json
import os
import shutil
import tempfile

from ..core import db as core_db
from ..core.events import EventBus
from ..plugins import BuildError, PluginEngine

# Patterns a plugin may never contain (D9 + rules 1/2). Kept here so the
# external AI and the tests share one source of truth.
FORBIDDEN = ["import sqlite3", "import socket", "urllib", "subprocess",
             "os.system", "eval(", "exec(", "http.client", "requests"]


def target_root(root, product=None, scope="global"):
    """Where a plugin of this scope belongs. Global plugins go in plugins/ (any
    product may switch them on); product plugins go in products/<name>/plugins/
    and are only ever visible to that one product."""
    if scope not in ("global", "product"):
        raise ValueError("scope must be 'global' or 'product'.")
    if scope == "product":
        if not product:
            raise ValueError("a product-scoped plugin needs a product name.")
        return os.path.join(root, "products", product, "plugins")
    return os.path.join(root, "plugins")


def _read_box(box_dir):
    out = {}
    for name in sorted(os.listdir(box_dir)):
        if name.endswith((".json", ".py")):
            with open(os.path.join(box_dir, name), encoding="utf-8") as fh:
                out[name] = fh.read()
    return out


def _structure_check(box_dir):
    """Flat .json/.py only, a manifest.json whose id matches the folder."""
    reasons = []
    if not os.path.isdir(box_dir):
        return ["'%s' is not a folder." % box_dir]
    if not os.path.isfile(os.path.join(box_dir, "manifest.json")):
        reasons.append("A plugin must contain a manifest.json.")
    for name in os.listdir(box_dir):
        if os.path.isdir(os.path.join(box_dir, name)):
            continue   # __pycache__ and friends are not the plugin's own files
        if not (name.endswith(".json") or name.endswith(".py")):
            reasons.append("A plugin may hold only .json and .py files, not "
                           "'%s'." % name)
    if os.path.isfile(os.path.join(box_dir, "manifest.json")):
        try:
            with open(os.path.join(box_dir, "manifest.json"),
                      encoding="utf-8") as fh:
                man = json.load(fh)
        except ValueError:
            reasons.append("manifest.json is not valid JSON.")
        else:
            if man.get("id") != os.path.basename(box_dir):
                reasons.append("The manifest id '%s' does not match its folder "
                               "'%s'." % (man.get("id"),
                                           os.path.basename(box_dir)))
    return reasons


def _security_scan(box_dir):
    problems = []
    for name in sorted(os.listdir(box_dir)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(box_dir, name), encoding="utf-8") as fh:
            code = fh.read()
        for pattern in FORBIDDEN:
            if pattern in code:
                problems.append("'%s' in %s" % (pattern, name))
    return problems


def _fgen_guarantee(box_dir, root, product, scope):
    """The PLUGEN guarantee tests on a throw-away in-memory instance:
    contract check -> install -> clean removal. Returns (ok, detail)."""
    fid = os.path.basename(box_dir)
    target = os.path.dirname(os.path.abspath(box_dir))
    other = os.path.join(root, "plugins")
    roots = [r for r in (other,) if os.path.isdir(r)
             and os.path.abspath(r) != os.path.abspath(target)]
    probe = {"name": "Guarantee probe", "version": "0.0.1",
             "plugins": {fid: {"on": True, "options": {}}}}
    engine = PluginEngine(None, None, probe, target, extra_roots=roots)
    errors = engine.check()
    if errors:
        return False, ("PLUGEN contract check refused the plugin: %s"
                       % "; ".join(errors))
    for req in engine.discovered[fid][1].get("requires", []):
        if req != fid and req in engine.discovered:
            probe["plugins"][req] = {"on": True, "options": {}}
    con = core_db.connect(":memory:")
    try:
        engine = PluginEngine(con, EventBus(), probe, target, extra_roots=roots)
        active = engine.install()
        if fid not in active:
            return False, "The plugin installed but is not active."
        gone = engine.uninstall(fid)
    except Exception as broken:
        return False, "Install/removal failed: %s" % broken
    finally:
        con.close()
    return True, ("Contract check passed; installed on a throw-away instance "
                  "and removed cleanly (tables: %d, permissions: %d, panels: %d)."
                  % (len(gone["tables"]), len(gone["permissions"]),
                     len(gone["panels"])))


def verify_box(box_dir, root, product=None, scope="global"):
    """Run AGENT's guarantee on one plugin folder. See the module docstring for
    the four checks. Returns a report dict; a REFUSED plugin is DELETED.

    report = {status: "approved"|"refused", feature_id, box_path,
              reasons:[...], detail}
    """
    fid = os.path.basename(os.path.abspath(box_dir))
    report = {"status": "refused", "feature_id": fid, "box_path": None,
              "reasons": [], "detail": ""}
    reasons = []

    # 1 + 2: structure and forbidden patterns (safe to run on any folder).
    reasons += _structure_check(box_dir)
    reasons += _security_scan(box_dir)

    # 3: scope - the plugin must sit exactly where its scope declares.
    if not reasons:
        try:
            expected = os.path.abspath(target_root(root, product, scope))
        except ValueError as bad_scope:
            reasons.append(str(bad_scope))
        else:
            where = ("products/%s/plugins/" % product
                     if scope == "product" else "plugins/")
            if os.path.abspath(box_dir) != os.path.join(expected, fid):
                reasons.append("A %s plugin must live in %s - '%s' is the wrong "
                               "place for it."
                               % (scope, where,
                                  os.path.relpath(box_dir, root).replace(os.sep, "/")))

    if reasons:
        report["reasons"] = reasons
        report["detail"] = "Refused: " + "; ".join(reasons)
        shutil.rmtree(box_dir, ignore_errors=True)   # refuse leaves nothing
        return report

    # 4: the PLUGEN guarantee (the plugin is exactly where its scope says).
    ok, detail = _fgen_guarantee(box_dir, root, product, scope)
    if not ok:
        report["reasons"] = [detail]
        report["detail"] = detail
        shutil.rmtree(box_dir, ignore_errors=True)
        return report

    report["status"] = "approved"
    report["box_path"] = os.path.relpath(box_dir, root).replace(os.sep, "/")
    report["detail"] = detail
    return report
