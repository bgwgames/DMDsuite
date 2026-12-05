"""Core tests: job lifecycle, events, settings."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import db, jobs
from engine.core.events import EventBus

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        db.init(self.con)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_job_lifecycle_and_events(self):
        seen = []
        self.bus.subscribe("job.completed", lambda d: seen.append(d))
        jid = jobs.create_job(self.con, self.bus, "Test job")
        jobs.set_status(self.con, self.bus, jid, "completed")
        row = self.con.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()
        self.assertEqual(row["status"], "completed")
        self.assertEqual(seen, [{"job_id": jid}])

    def test_bad_status_rejected(self):
        jid = jobs.create_job(self.con, self.bus, "x")
        with self.assertRaises(ValueError):
            jobs.set_status(self.con, self.bus, jid, "bogus")

    def test_settings_roundtrip(self):
        db.set_setting(self.con, "k", {"a": 1})
        self.assertEqual(db.get_setting(self.con, "k"), {"a": 1})
        self.assertIsNone(db.get_setting(self.con, "missing"))

if __name__ == "__main__":
    unittest.main()
