"""Core trusted-device pairing: pair to user OR vehicle, one-time codes,
owner remote-unpair kills access instantly."""
import io
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wsgiref.util import setup_testing_defaults

from engine.core import accounts, auth, db, devices, perms, totp, vehicles
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import install

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

class TrustedDeviceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with open(os.path.join(ROOT, "products", "first_call", "product.json"),
                  encoding="utf-8") as fh:
            product = json.load(fh)
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        install(self.con, self.bus, product, os.path.join(ROOT, "plugins"))
        self.app = make_app(self.con, self.bus)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, tablet=None, token=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        env["wsgi.input"] = io.BytesIO(json.dumps(body or {}).encode())
        if tablet:
            env["HTTP_X_TABLET_ID"] = tablet
        if token:
            env["HTTP_AUTHORIZATION"] = "Bearer " + token
        status = {}
        chunks = self.app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], json.loads(b"".join(chunks).decode() or b"null")

    def _owner(self):
        uid = accounts.create_user(self.con, "boss", "The Boss", "owner", password="pw-12345678")
        secret, _ = accounts.enroll_2fa(self.con, uid)
        return uid, secret

    def test_device_paired_to_user_acts_as_that_user(self):
        uid, secret = self._owner()
        code = devices.make_pairing_code(self.con, self.bus, "user", uid)
        devices.pair_device(self.con, self.bus, code, "LAPTOP-1", label="office laptop")
        # no password, no session token - the device id alone is enough
        s, me = self.call("GET", "/api/me", tablet="LAPTOP-1")
        self.assertEqual(s, "200 OK")
        self.assertEqual(me["username"], "boss")
        self.assertIn("jobs.create", me["permissions"])

    def test_user_paired_device_still_bound_by_permissions(self):
        self._owner()
        perms.ensure_role(self.con, "dispatcher")
        did = accounts.create_user(self.con, "dispatch", "Dee", "dispatcher", password="pw-12345678")
        code = devices.make_pairing_code(self.con, self.bus, "user", did)
        devices.pair_device(self.con, self.bus, code, "PHONE-9")
        s, _ = self.call("POST", "/api/jobs", {"title": "nope"}, tablet="PHONE-9")
        self.assertEqual(s, "404 Not Found")  # dispatcher lacks jobs.create

    def test_owner_unpair_kills_access_instantly(self):
        uid, secret = self._owner()
        code = devices.make_pairing_code(self.con, self.bus, "user", uid)
        devices.pair_device(self.con, self.bus, code, "LAPTOP-1")
        self.assertEqual(self.call("GET", "/api/me", tablet="LAPTOP-1")[0], "200 OK")
        # owner (signed in normally) revokes it remotely
        token = auth.sign_in(self.con, self.bus, "boss", "pw-12345678", totp.totp_code(secret))
        s, _ = self.call("POST", "/api/devices/LAPTOP-1/unpair", {}, token=token)
        self.assertEqual(s, "200 OK")
        self.assertEqual(self.call("GET", "/api/me", tablet="LAPTOP-1")[0], "401 Unauthorized")

    def test_unpair_requires_owner_permission(self):
        uid, secret = self._owner()
        code = devices.make_pairing_code(self.con, self.bus, "user", uid)
        devices.pair_device(self.con, self.bus, code, "LAPTOP-1")
        perms.ensure_role(self.con, "billing")
        bid = accounts.create_user(self.con, "bill", "Bea", "billing", password="pw-12345678")
        bsecret, _ = accounts.enroll_2fa(self.con, bid)
        btoken = auth.sign_in(self.con, self.bus, "bill", "pw-12345678", totp.totp_code(bsecret))
        s, _ = self.call("POST", "/api/devices/LAPTOP-1/unpair", {}, token=btoken)
        self.assertEqual(s, "404 Not Found")  # not users.manage -> route invisible
        self.assertEqual(self.call("GET", "/api/me", tablet="LAPTOP-1")[0], "200 OK")

    def test_owner_issues_user_pairing_code_via_api(self):
        uid, secret = self._owner()
        token = auth.sign_in(self.con, self.bus, "boss", "pw-12345678", totp.totp_code(secret))
        s, body = self.call("POST", "/api/users/%d/pairing-code" % uid, {}, token=token)
        self.assertEqual(s, "200 OK")
        # the tablet redeems it through the open pairing endpoint - no password anywhere
        s, body = self.call("POST", "/api/pair",
                            {"code": body["code"], "tablet_id": "TAB-42",
                             "label": "dispatch van laptop"})
        self.assertEqual(s, "200 OK")
        self.assertEqual(body["target_type"], "user")
        s, me = self.call("GET", "/api/me", tablet="TAB-42")
        self.assertEqual((s, me["username"]), ("200 OK", "boss"))

    def test_pair_endpoint_rejects_bad_code(self):
        s, body = self.call("POST", "/api/pair", {"code": "ZZZZZZ", "tablet_id": "TAB-43"})
        self.assertEqual(s, "400 Bad Request")
        self.assertIn("error", body)

    def test_codes_are_one_time_and_expire(self):
        uid, _ = self._owner()
        code = devices.make_pairing_code(self.con, self.bus, "user", uid)
        devices.pair_device(self.con, self.bus, code, "DEV-A")
        with self.assertRaises(devices.DeviceError):
            devices.pair_device(self.con, self.bus, code, "DEV-B")  # reuse
        code2 = devices.make_pairing_code(self.con, self.bus, "user", uid)
        self.con.execute("UPDATE pairing SET expires_at=? WHERE code=?", (time.time() - 1, code2))
        self.con.commit()
        with self.assertRaises(devices.DeviceError):
            devices.pair_device(self.con, self.bus, code2, "DEV-C")  # expired

    def test_repairing_moves_the_binding(self):
        uid, _ = self._owner()
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        c1 = devices.make_pairing_code(self.con, self.bus, "user", uid)
        devices.pair_device(self.con, self.bus, c1, "TAB-5")
        self.assertEqual(devices.resolve(self.con, "TAB-5"), ("user", uid))
        c2 = vehicles.make_pairing_code(self.con, self.bus, vid)
        vehicles.pair_tablet(self.con, self.bus, c2, "TAB-5")  # tablet moves to a van
        self.assertEqual(devices.resolve(self.con, "TAB-5"), ("vehicle", vid))

    def test_user_code_cannot_pair_a_van_tablet(self):
        uid, _ = self._owner()
        code = devices.make_pairing_code(self.con, self.bus, "user", uid)
        with self.assertRaises(vehicles.PairingError):
            vehicles.pair_tablet(self.con, self.bus, code, "TAB-5")

    def test_vehicle_list_reports_the_paired_device(self):
        token = auth.sign_in(self.con, self.bus, "boss", "pw-12345678",
                            totp.totp_code(self._owner()[1]))
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        code = vehicles.make_pairing_code(self.con, self.bus, vid)
        vehicles.pair_tablet(self.con, self.bus, code, "TAB-88")
        s, rows = self.call("GET", "/api/vehicles", token=token)
        self.assertEqual(s, "200 OK")
        self.assertEqual(rows[0]["name"], "Van One")
        self.assertEqual(rows[0]["paired_device"], "TAB-88")

if __name__ == "__main__":
    unittest.main()
