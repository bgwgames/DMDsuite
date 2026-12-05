"""Identity layer: passwords, 2FA (TOTP), recovery codes, lockout, sessions, permissions."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import accounts, auth, db, perms, totp
from engine.core.events import EventBus

class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        db.init(self.con)
        perms.seed(self.con)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def _owner(self, password="hunter-2-secret"):
        uid = accounts.create_user(self.con, "boss", "The Boss", "owner",
                                   email="boss@example.com", password=password)
        secret, codes = accounts.enroll_2fa(self.con, uid)
        return uid, secret, codes

    def test_password_roundtrip(self):
        h = accounts.hash_password("s3cret-pass")
        self.assertTrue(accounts.verify_password("s3cret-pass", h))
        self.assertFalse(accounts.verify_password("wrong", h))
        self.assertFalse(accounts.verify_password("x", "garbage"))

    def test_signin_with_2fa_app(self):
        uid, secret, _ = self._owner()
        token = auth.sign_in(self.con, self.bus, "boss", "hunter-2-secret",
                             totp.totp_code(secret))
        user = auth.current_user(self.con, token)
        self.assertEqual(user["username"], "boss")
        self.assertIn("jobs.create", perms.permissions_for(self.con, uid))

    def test_signin_with_recovery_code_works_once(self):
        uid, _, codes = self._owner()
        token = auth.sign_in(self.con, self.bus, "boss", "hunter-2-secret", codes[0])
        self.assertTrue(auth.current_user(self.con, token))
        with self.assertRaises(auth.AuthError):
            auth.sign_in(self.con, self.bus, "boss", "hunter-2-secret", codes[0])
        self.assertEqual(accounts.remaining_recovery_codes(self.con, uid), 9)

    def test_wrong_password_rejected_and_counted(self):
        self._owner()
        with self.assertRaises(auth.AuthError):
            auth.sign_in(self.con, self.bus, "boss", "nope", "000000")
        rows = self.con.execute("SELECT COUNT(*) n FROM failed_logins").fetchone()
        self.assertEqual(rows["n"], 1)

    def test_five_failures_lock_the_account(self):
        uid, secret, _ = self._owner()
        for _ in range(5):
            try:
                auth.sign_in(self.con, self.bus, "boss", "hunter-2-secret", "000000")
            except auth.AuthError:
                pass
        # now even the CORRECT password AND code are refused while locked
        with self.assertRaises(auth.AuthError) as ctx:
            auth.sign_in(self.con, self.bus, "boss", "hunter-2-secret",
                         totp.totp_code(secret))
        self.assertIn("Too many failed attempts", str(ctx.exception))

    def test_session_expiry(self):
        uid, secret, _ = self._owner()
        token = auth.sign_in(self.con, self.bus, "boss", "hunter-2-secret",
                             totp.totp_code(secret))
        self.con.execute("UPDATE sessions SET expires_at=? WHERE token=?",
                         (time.time() - 1, token))
        self.con.commit()
        self.assertIsNone(auth.current_user(self.con, token))

    def test_new_role_has_nothing_until_granted(self):
        perms.ensure_role(self.con, "dispatcher")
        uid = accounts.create_user(self.con, "dispatch", "Dee", "dispatcher",
                                   password="pw-pw-pw-123")
        self.assertEqual(perms.permissions_for(self.con, uid), [])
        perms.grant(self.con, "dispatcher", "jobs.view")
        self.assertEqual(perms.permissions_for(self.con, uid), ["jobs.view"])
        self.assertFalse(perms.has_perm(self.con, uid, "jobs.create"))

if __name__ == "__main__":
    unittest.main()
