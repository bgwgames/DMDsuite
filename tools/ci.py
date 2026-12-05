"""CI gate - one command that must be green before anything may be called an
official plugin of Dispatch Engine (decision D27).

    python tools/ci.py            every gate, in order
    python tools/ci.py --only unittest|suite|guarantee|build|segregation
    python tools/ci.py --json     machine-readable, for a CI host

What runs, and why it is in the gate:

  unittest     the engine's own suite: python -B -m unittest discover -s tests
  suite        DMDsuite's registry (every registered check, on a throw-away
               synthetic instance, FAKE DATA ONLY - D13). The DMDagent checks
               live here, so an owner watching the dashboard sees the same
               truth a CI host sees.
  guarantee    AGENT's mechanical bar (verify_box) over EVERY plugin in plugins/:
               structure, forbidden patterns, scope, then the PLUGEN contract
               check -> install on a throw-away instance -> clean removal.
               Each plugin is copied to a temp root FIRST, so the refusal's
               deletion is proved harmless and can never eat the work.
  build        the builder's contract check for every product in products/.
  segregation  rule 3 at plugin level: switch every plugin OFF one at a time and
               prove the core still installs, answers /api/health and runs a
               job; then prove each plugin also works ALONE and removes cleanly.

Standard library only (D9). Nothing here touches data/, dist/ or a live
instance database. The report is plain English; the exit code is what a CI
host or a launcher acts on.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dmdsuite import suites as dmd_suites                      # noqa: E402
from engine.agent.guarantee import verify_box                 # noqa: E402
from engine.core import db as core_db, jobs as core_jobs, perms  # noqa: E402
from engine.core.events import EventBus                       # noqa: E402
from engine.core.web import make_app                          # noqa: E402
from engine.plugins import PluginEngine                       # noqa: E402

PLUGINS_ROOT = os.path.join(ROOT, "plugins")
PRODUCTS_ROOT = os.path.join(ROOT, "products")


def boxes_in(root=PLUGINS_ROOT):
    """The plugins a build can switch on. A folder starting with "_" is NOT a
    plugin: `plugins/_template` is the copy-me scaffold, and its manifest id
    (my_feature) deliberately does not match its folder."""
    return sorted(name for name in os.listdir(root)
                  if not name.startswith("_")
                  and os.path.isfile(os.path.join(root, name, "manifest.json")))


# ======================================================== the gates ========
def gate_unittest():
    started = time.time()
    done = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover",
                           "-s", "tests"], cwd=ROOT, capture_output=True,
                           text=True, timeout=1800, encoding="utf-8",
                           errors="replace")
    tail = "\n".join(((done.stdout or "") + "\n" + (done.stderr or "")
                     ).strip().splitlines()[-12:])
    return {"name": "engine unittest suite",
            "ok": done.returncode == 0,
            "detail": ("exit %d" % done.returncode) if done.returncode
                      else "green",
            "ms": round((time.time() - started) * 1000.0, 1), "tail": tail}


def gate_suite():
    """DMDsuite's registry, in-process, and the failing check is NAMED."""
    started = time.time()
    result = dmd_suites.run_all()
    bad = [row for row in result["checks"] if row["status"] != "pass"]
    return {"name": "DMDsuite registry (D13)",
            "ok": result["all_green"],
            "detail": ("%d check(s): %s"
                       % (len(result["checks"]), result["summary"])),
            "ms": round((time.time() - started) * 1000.0, 1),
            "tail": "; ".join("%s [%s] %s" % (row["id"], row["pillar"],
                                              row["detail"][:180])
                              for row in bad) or "none",
            "counts_by_pillar": result["counts_by_pillar"]}


def gate_guarantee():
    """AGENT's bar over every plugin, against a COPY so a refusal cannot delete
    the real work - and the gate proves afterwards that the live folders are
    all still there."""
    started = time.time()
    names = boxes_in()
    root = tempfile.mkdtemp(prefix="dmd_ci_")
    plugins = os.path.join(root, "plugins")
    os.makedirs(plugins)
    report = []
    for name in names:
        target = os.path.join(plugins, name)
        shutil.copytree(os.path.join(PLUGINS_ROOT, name), target)
        out = verify_box(target, root, scope="global")
        report.append({"box": name, "status": out["status"],
                       "detail": out["detail"][:300]})
    still = [name for name in names
             if os.path.isdir(os.path.join(PLUGINS_ROOT, name))]
    ok = (all(row["status"] == "approved" for row in report)
          and sorted(still) == names)
    shutil.rmtree(root, ignore_errors=True)
    return {"name": "AGENT guarantee over every plugin (D8 + D7 culture)",
            "ok": ok,
            "detail": "%d plugin(es) verified; live folders: %d/%d"
                      % (len(report), len(still), len(names)),
            "ms": round((time.time() - started) * 1000.0, 1),
            "tail": "; ".join("%s: %s" % (row["box"], row["detail"])
                              for row in report if row["status"] != "approved")
                   or "all approved",
            "boxes": report}


def _health_answered(app):
    """One request through the core's own door: the open GET /api/health."""
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/health",
               "QUERY_STRING": "", "SERVER_NAME": "127.0.0.1",
               "SERVER_PORT": "1", "wsgi.input": None,
               "CONTENT_LENGTH": "0", "wsgi.url_scheme": "http"}
    status = {}
    body = b"".join(app(environ, lambda line, headers: status.setdefault(
        "value", line.split(" ")[0])))
    return status["value"], json.loads(body)


def gate_build():
    started = time.time()
    problems = []
    for product_name in sorted(os.listdir(PRODUCTS_ROOT)):
        manifest = os.path.join(PRODUCTS_ROOT, product_name, "product.json")
        if not os.path.isfile(manifest):
            continue
        done = subprocess.run([sys.executable, "tools/build.py", product_name,
                               "--check"], cwd=ROOT, capture_output=True,
                              text=True, timeout=1800, encoding="utf-8",
                              errors="replace")
        if done.returncode != 0:
            problems.append("%s: %s" % (product_name,
                                        ((done.stdout or "") + "\n"
                                         + (done.stderr or "")).strip()[-400:]))
    return {"name": "builder contract check for every product (rule 3)",
            "ok": not problems, "detail": "products checked",
            "ms": round((time.time() - started) * 1000.0, 1),
            "tail": "\n".join(problems)[:1200] or "all products valid"}


def gate_segregation():
    """Rule 3, at plugin level: EVERY plugin off one at a time, then EACH plugin alone.
    A plugin that breaks the core when it is removed can never pass this gate."""
    started = time.time()
    names = boxes_in()
    failures = []
    for off in names:
        selected = [name for name in names if name != off]
        con, bus, engine, active, tmp = _install(selected)
        try:
            if off in active:
                failures.append("%s OFF: still marked active" % off)
            _smoke_run(con, bus, active, failures, "%s off" % off)
            own = [row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE ?",
                (off + "_%",)).fetchall()]
            if own:
                failures.append("%s OFF: its tables are still in the build: %s"
                               % (off, own))
        finally:
            con.close()
            shutil.rmtree(tmp, ignore_errors=True)
    for only in names:
        con, bus, engine, active, tmp = _install([only])
        try:
            if only not in active:
                failures.append("%s ALONE: not active" % only)
            _smoke_run(con, bus, active, failures, "%s alone" % only)
            gone = engine.uninstall(only)
            tables_left = [row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE ?",
                (only + "_%",)).fetchall()]
            if tables_left:
                failures.append("%s: removal left tables %s" % (only,
                                                               tables_left))
            if engine.endpoints.describe():
                failures.append("%s: removal left endpoints" % only)
        finally:
            con.close()
            shutil.rmtree(tmp, ignore_errors=True)
    return {"name": "segregation: each plugin off, and each plugin alone (rule 3)",
            "ok": not failures,
            "detail": "%d plugin(es) toggled one at a time" % len(names),
            "ms": round((time.time() - started) * 1000.0, 1),
            "tail": "; ".join(failures) or "nothing broke, nothing left behind"}


def _install(selected):
    tmp = tempfile.mkdtemp(prefix="dmd_ci_seg_")
    con = core_db.connect(os.path.join(tmp, "seg.db"))
    core_db.init(con)
    perms.seed(con)
    bus = EventBus()
    engine = PluginEngine(con, bus, {
        "name": "CI segregation", "version": "0.0.1",
        "plugins": {name: {"on": True, "options": {}} for name in selected}},
        PLUGINS_ROOT)
    active = engine.install()
    return con, bus, engine, active, tmp


def _smoke_run(con, bus, active, failures, label):
    """The same three moves in every combination: a job is born, it moves,
    and the core still answers over its own door."""
    try:
        jid = core_jobs.create_job(con, bus, "[CI-TEST] %s" % label)
        core_jobs.set_status(con, bus, jid, "completed")
        app = make_app(con, bus, plugin_routes=None, plugin_panels=None)
        status, body = _health_answered(app)
        if status != "200":
            failures.append("%s: /api/health answered %s" % (label, status))
        if body.get("status") != "ok":
            failures.append("%s: health not ok: %s" % (label, body))
    except Exception as error:
        failures.append("%s: smoke failed: %s: %s" % (label, type(error).__name__,
                                                      error))


GATES = {"unittest": gate_unittest, "suite": gate_suite,
         "guarantee": gate_guarantee, "build": gate_build,
         "segregation": gate_segregation}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="CI gate for Dispatch Engine: the commands that must all "
                    "be green before a plugin may be called an official plugin "
                    "(D27).")
    parser.add_argument("--only", default=None, choices=sorted(GATES))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    names = [args.only] if args.only else list(GATES)
    results, started = [], time.time()
    for name in names:
        row = GATES[name]()
        results.append(row)
        print("  %-52s %s" % (name, "green" if row["ok"] else "RED"),
              flush=True)
    wall = round((time.time() - started) * 1000.0, 1)
    green = all(row["ok"] for row in results)
    log_dir = os.path.join(ROOT, "launchers", "logs")
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "ci-last.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"green": green, "wall_ms": wall, "at": time.time(),
                   "gates": results}, fh, indent=2)
    if args.json:
        print(json.dumps({"green": green, "wall_ms": wall, "gates": results}))
    else:
        print("CI gate: %s in %s ms - %d gate(s) run"
              % ("ALL GREEN" if green else "RED", wall, len(results))
              + " (written to launchers\\logs\\ci-last.json)")
        for row in results:
            if not row["ok"]:
                print("\n%s -> %s\n%s" % (row["name"], row["detail"],
                                          row["tail"]))
    return 0 if green else 1


if __name__ == "__main__":
    sys.exit(main())
