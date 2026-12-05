"""Tablet authentication: pairing is the credential; scope is one vehicle."""
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wsgiref.util import setup_testing_defaults

from engine.core import chat, db, jobs, vehicles
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import install

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

class TabletAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with open(os.path.join(ROOT, "products", "first_call", "product.json"),
                  encoding="utf-8") as fh:
            product = json.load(fh)
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        install(self.con, self.bus, product, os.path.join(ROOT, "plugins"))
        self.app = make_app(self.con, self.bus)
        v1 = vehicles.create_vehicle(self.con, self.bus, "Van One")
        v2 = vehicles.create_vehicle(self.con, self.bus, "Van Two")
        code = vehicles.make_pairing_code(self.con, self.bus, v1)
        vehicles.pair_tablet(self.con, self.bus, code, "TAB-77")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, tablet=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        env["wsgi.input"] = io.BytesIO(json.dumps(body or {}).encode())
        if tablet:
            env["HTTP_X_TABLET_ID"] = tablet
        status = {}
        chunks = self.app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], json.loads(b"".join(chunks).decode() or b"null")

    def test_unpaired_tablet_gets_nothing(self):
        self.assertEqual(self.call("GET", "/api/t/jobs", tablet="TAB-99")[0], "403 Forbidden")
        self.assertEqual(self.call("GET", "/api/t/jobs")[0], "403 Forbidden")  # no id at all

    def test_tablet_sees_only_its_own_vehicle(self):
        chat.send(self.con, self.bus, "office", 1, "for van one")
        chat.send(self.con, self.bus, "office", 2, "for van two")
        _, own = self.call("GET", "/api/t/chat", tablet="TAB-77")
        self.assertEqual([m["body"] for m in own], ["for van one"])

    def test_tablet_cannot_touch_another_vehicles_job(self):
        jobs.create_job(self.con, self.bus, "job on van two", vehicle_id=2)
        self.assertEqual(self.call("PUT", "/api/t/jobs/1", {"status": "completed"},
                                   tablet="TAB-77")[0], "404 Not Found")

    def test_tablet_can_advance_its_own_job(self):
        jid = jobs.create_job(self.con, self.bus, "job on van one", vehicle_id=1)
        s, _ = self.call("PUT", "/api/t/jobs/%d" % jid, {"status": "in_progress"},
                         tablet="TAB-77")
        self.assertEqual(s, "200 OK")
        row = self.con.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()
        self.assertEqual(row["status"], "in_progress")

if __name__ == "__main__":
    unittest.main()
