"""The unbreakability suite: the four questions outsiders asked, plus the
real one - remove a plugin that three others depend on.

  * chaos          a crash mid-write must never leave a half-done job
  * poison plugin     a broken plugin listener must not stop core or other plugins
  * the real test  diamond dependency (A <- B,C <- D): removal is refused in
                   plain English; ordered removal degrades gracefully, core
                   untouched throughout
  * concurrency    two admins change the same row at once -> no corruption,
                   a clean winner
  * golden trace   the canonical job flow emits an EXACT event sequence -
                   any new vertical that changes core behaviour fails here
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import db, jobs
from engine.core.events import EventBus
from engine.plugins import BuildError, PluginEngine


def manifest(fid, requires=()):
    return {"id": fid, "name": fid.title(), "version": 1,
            "capabilities": ["events"], "requires": list(requires),
            "options": [], "tables": [], "permissions": [],
            "events": {"publishes": [fid + ".ok"],
                       "subscribes": ["job.created"]},
            "ui": {}}


CODE = ("def install(plugin):\n"
        "    plugin.on('job.created', lambda d: plugin.emit('%s.ok', d))\n")


class UnbreakableFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "plugins")
        os.makedirs(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def plugin(self, fid, requires=()):
        folder = os.path.join(self.root, fid)
        os.makedirs(folder)
        with open(os.path.join(folder, "manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(manifest(fid, requires), fh)
        with open(os.path.join(folder, "plugin.py"), "w",
                  encoding="utf-8") as fh:
            fh.write(CODE % fid)

    def product(self, *ids):
        return {"name": "U", "version": "0.0.1",
                "plugins": {fid: {"on": True, "options": {}} for fid in ids}}


class ChaosTest(UnbreakableFixture):
    """Kill a dependency mid-operation: recover, never silently drop jobs."""

    def test_a_crash_mid_write_leaves_no_half_done_job(self):
        path = os.path.join(self.tmp.name, "t.db")
        con = db.connect(path)
        db.init(con)
        bus = EventBus()
        job_id = jobs.create_job(con, bus, "Fragile")
        # a second process starts changing the job, then DIES before it can
        # commit - power failure style, no cleanup of any kind
        script = (
            "import sqlite3, os\n"
            "con = sqlite3.connect(r%r)\n"
            "con.execute('BEGIN IMMEDIATE')\n"
            "con.execute('UPDATE jobs SET status=? WHERE id=?', ('assigned', %d))\n"
            "os._exit(1)  # crash: no commit, no rollback, no goodbye\n"
        ) % (path, job_id)
        subprocess.run([sys.executable, "-c", script], check=False)
        row = con.execute("SELECT status FROM jobs WHERE id=?",
                          (job_id,)).fetchone()
        self.assertEqual(row["status"], "open")  # the change vanished atomically
        self.assertEqual([r[0] for r in con.execute("PRAGMA quick_check")],
                         ["ok"])
        con.close()  # release the file lock before tearDown deletes the dir

    def test_a_broken_listener_cannot_stop_the_core_or_other_boxes(self):
        bus = EventBus()
        seen = []
        def bad(data):
            raise RuntimeError("the plugin's database handle died")
        bus.subscribe("job.completed", bad)
        bus.subscribe("job.completed", lambda d: seen.append(d))
        con = db.connect(":memory:")
        db.init(con)
        job_id = jobs.create_job(con, bus, "Pickup")
        jobs.set_status(con, bus, job_id, "completed")  # must NOT raise
        self.assertEqual(seen, [{"job_id": job_id}])    # the good plugin got it
        self.assertEqual(len(bus.errors), 1)            # and the failure is visible
        self.assertEqual(bus.errors[0]["event"], "job.completed")
        row = con.execute("SELECT status FROM jobs WHERE id=?",
                          (job_id,)).fetchone()
        self.assertEqual(row["status"], "completed")    # nothing silently dropped


class TheRealTest(UnbreakableFixture):
    """Remove a plugin that three others depend on: refused in plain
    English; ordered removal degrades gracefully with the core untouched."""

    def test_diamond_dependency_removal(self):
        self.plugin("base")
        self.plugin("mid_b", requires=["base"])
        self.plugin("mid_c", requires=["base"])
        self.plugin("top_d", requires=["mid_b", "mid_c"])
        con = db.connect(os.path.join(self.tmp.name, "t.db"))
        engine = PluginEngine(con, EventBus(),
                               self.product("base", "mid_b", "mid_c", "top_d"),
                               self.root)
        engine.install()
        # removing 'base' while three plugins depend on it (two directly, one
        # through them) is REFUSED - no silent wrong assignments possible
        with self.assertRaises(BuildError) as ctx:
            engine.uninstall("base")
        self.assertIn("mid_b", str(ctx.exception))
        self.assertIn("mid_c", str(ctx.exception))
        # graceful degradation: turn the dependents off, one at a time, and
        # the core keeps working after every single step
        for fid in ("top_d", "mid_c", "mid_b"):
            engine.uninstall(fid)
            self.assertEqual([r[0] for r in con.execute(
                "PRAGMA quick_check")], ["ok"])
            self.assertIn("jobs", {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")})
        gone = engine.uninstall("base")  # now it is safe, and exact
        self.assertEqual(gone["tables"], [])
        con.close()  # release the file lock before tearDown deletes the dir


class ConcurrentMutation(UnbreakableFixture):
    """Two admins change the same row at the same time: no corruption, a
    clean winner (first commit wins; the other waits or gets a clean error)."""

    def test_two_admins_on_the_same_job(self):
        path = os.path.join(self.tmp.name, "t.db")
        con = db.connect(path)
        db.init(con)
        bus = EventBus()
        job_id = jobs.create_job(con, bus, "Contested")
        errors = []
        def admin(status):
            try:
                c2 = db.connect(path)  # a second session, like a second admin
                jobs.set_status(c2, bus, job_id, status)
                c2.close()
            except Exception as e:
                errors.append(e)
        threads = [threading.Thread(target=admin, args=(s,))
                   for s in ("assigned", "in_progress")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])  # serialized by SQLite - both got through
        final = con.execute("SELECT status FROM jobs WHERE id=?",
                            (job_id,)).fetchone()["status"]
        self.assertIn(final, jobs.STATUSES)  # a valid state, never garbage
        self.assertEqual([r[0] for r in con.execute("PRAGMA quick_check")],
                         ["ok"])
        con.close()  # release the file lock before tearDown deletes the dir


class GoldenTrace(UnbreakableFixture):
    """Regression baseline: the canonical job flow is a FIXED sequence of
    events. Add any new vertical module and this test proves core still
    behaves identically - or fails loudly."""

    def test_the_canonical_job_flow_is_exact(self):
        con = db.connect(":memory:")
        db.init(con)
        bus = EventBus()
        trace = []
        for ev in ("job.created", "job.status_changed", "job.completed"):
            bus.subscribe(ev, lambda d, e=ev: trace.append((e, sorted(d.items()))))
        job_id = jobs.create_job(con, bus, "Golden")
        for status in ("assigned", "in_progress", "completed"):
            jobs.set_status(con, bus, job_id, status)
        self.assertEqual(trace, [
            ("job.created", [("job_id", 1), ("title", "Golden")]),
            ("job.status_changed", [("job_id", 1), ("status", "assigned")]),
            ("job.status_changed", [("job_id", 1), ("status", "in_progress")]),
            ("job.status_changed", [("job_id", 1), ("status", "completed")]),
            ("job.completed", [("job_id", 1)]),
        ])
