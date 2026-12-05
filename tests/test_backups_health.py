"""Bounded backups (keep 10, auto-prune, snapshots really openable) and
health/diagnostics API."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wsgiref.util import setup_testing_defaults

from engine.core import accounts, auth, backups, db, health, jobs, totp
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import install

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

class BackupAndHealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with open(os.path.join(ROOT, "products", "first_call", "product.json"),
                  encoding="utf-8") as fh:
            product = json.load(fh)
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        install(self.con, self.bus, product, os.path.join(ROOT, "plugins"))
        self.events_seen = []
        self.bus.subscribe("backup.created", lambda d: self.events_seen.append(d))

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_backup_is_a_real_openable_copy(self):
        jobs.create_job(self.con, self.bus, "real job")
        path = backups.create_backup(self.con, self.tmp.name, self.bus)
        self.assertTrue(os.path.exists(path))
        # the snapshot must open standalone and contain the same data
        snap = sqlite3.connect(path)
        n = snap.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        title = snap.execute("SELECT title FROM jobs LIMIT 1").fetchone()[0]
        snap.close()
        self.assertEqual((n, title), (1, "real job"))
        # and the event fired with the bound
        self.assertEqual(self.events_seen[0]["kept"], backups.BACKUP_KEEP)

    def test_backups_bounded_to_ten_oldest_pruned(self):
        paths = [backups.create_backup(self.con, self.tmp.name, self.bus)
                 for _ in range(12)]
        listing = backups.list_backups(self.tmp.name)
        self.assertEqual(len(listing), 10)  # the two oldest were deleted
        keys = [backups._sort_key(b["name"]) for b in listing]
        self.assertEqual(keys, sorted(keys, reverse=True))    # newest first
        kept = {b["name"] for b in listing}
        self.assertNotIn(os.path.basename(paths[0]), kept)    # oldest gone
        self.assertNotIn(os.path.basename(paths[1]), kept)    # 2nd oldest gone
        self.assertIn(os.path.basename(paths[-1]), kept)      # newest kept
        # a returned backup path must never point at a pruned (gone) file
        for pth in paths[-10:]:
            self.assertTrue(os.path.exists(pth))

    def test_maybe_backup_respects_max_age(self):
        path = backups.create_backup(self.con, self.tmp.name)
        self.assertIsNone(backups.maybe_backup(self.con, self.tmp.name),
                          "a fresh backup means no new one is taken")
        os.remove(path)
        self.assertIsNotNone(backups.maybe_backup(self.con, self.tmp.name),
                             "no backups at all forces a new one")

    def test_diagnostics_shape_and_counts(self):
        accounts.create_user(self.con, "boss", "The Boss", "owner", password="pw-12345678")
        jobs.create_job(self.con, self.bus, "job one")
        report = health.diagnose(self.con, self.tmp.name)
        self.assertIn(report["status"], ("ok", "degraded"))
        self.assertEqual(report["counts"]["users"], 1)
        self.assertEqual(report["counts"]["jobs_by_status"].get("open"), 1)
        self.assertTrue(any(c["name"] == "database_integrity" and c["ok"]
                            for c in report["checks"]))
        self.assertIn("sample", report["plugins"])

    def test_diagnostics_flags_missing_owner(self):
        accounts.create_user(self.con, "staff", "Stevie", "dispatcher", password="pw-12345678")
        report = health.diagnose(self.con, self.tmp.name)
        owner_check = [c for c in report["checks"] if c["name"] == "owner_account"][0]
        self.assertFalse(owner_check["ok"])
        self.assertEqual(report["status"], "degraded")

class BackupHealthApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with open(os.path.join(ROOT, "products", "first_call", "product.json"),
                  encoding="utf-8") as fh:
            product = json.load(fh)
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        install(self.con, self.bus, product, os.path.join(ROOT, "plugins"))
        self.app = make_app(self.con, self.bus)  # noqa - used by both tests

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, token=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        env["wsgi.input"] = io.BytesIO(json.dumps(body or {}).encode())
        if token:
            env["HTTP_AUTHORIZATION"] = "Bearer " + token
        status = {}
        chunks = self.app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], json.loads(b"".join(chunks).decode() or b"null")

    def _owner_token(self):
        accounts.create_user(self.con, "boss", "The Boss", "owner", password="pw-12345678")
        secret, _ = accounts.enroll_2fa(self.con, 1)
        return auth.sign_in(self.con, self.bus, "boss", "pw-12345678", totp.totp_code(secret))

    def test_diagnostics_requires_settings_permission(self):
        s, _ = self.call("GET", "/api/diagnostics")
        self.assertEqual(s, "401 Unauthorized")  # signed out
        token = self._owner_token()
        s, body = self.call("GET", "/api/diagnostics", token=token)
        self.assertEqual(s, "200 OK")
        self.assertIn("checks", body)

    def test_backup_routes_roundtrip(self):
        token = self._owner_token()
        s, made = self.call("POST", "/api/backups", {}, token=token)
        self.assertEqual(s, "200 OK")
        s, listing = self.call("GET", "/api/backups", token=token)
        self.assertEqual(s, "200 OK")
        self.assertEqual([b["name"] for b in listing], [made["backup"]])

if __name__ == "__main__":
    unittest.main()
