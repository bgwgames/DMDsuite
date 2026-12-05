"""Operations core: vehicles + one-time tablet pairing, drivers, shifts, chat."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import accounts, auth, chat, db, drivers, perms, schedule, totp, vehicles
from engine.core.events import EventBus

class OpsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.bus = EventBus()
        db.init(self.con)
        perms.seed(self.con)
        self.events_seen = []
        for name in ("vehicle.paired", "driver.added", "shift.added", "chat.message"):
            self.bus.subscribe(name, lambda d, n=name: self.events_seen.append(n))

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_vehicle_autocodes_and_events(self):
        v1 = vehicles.create_vehicle(self.con, self.bus, "Van One")
        v2 = vehicles.create_vehicle(self.con, self.bus, "Van Two")
        rows = {r["id"]: r["code"] for r in self.con.execute("SELECT id, code FROM vehicles")}
        self.assertEqual(rows[v1], "VAN-01")
        self.assertEqual(rows[v2], "VAN-02")

    def test_pairing_full_lifecycle(self):
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        code = vehicles.make_pairing_code(self.con, self.bus, vid)
        got = vehicles.pair_tablet(self.con, self.bus, code.lower(), "tablet-abc")
        self.assertEqual(got, vid)
        self.assertIn("vehicle.paired", self.events_seen)
        # one-time: the same code cannot be reused by another tablet
        with self.assertRaises(vehicles.PairingError):
            vehicles.pair_tablet(self.con, self.bus, code, "tablet-evil")
        # pairing is visible to the tablet
        self.assertEqual(vehicles.tablet_for(self.con, "tablet-abc")["id"], vid)

    def test_pairing_expiry(self):
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        code = vehicles.make_pairing_code(self.con, self.bus, vid)
        self.con.execute("UPDATE pairing SET expires_at=? WHERE code=?",
                         (time.time() - 1, code))
        self.con.commit()
        with self.assertRaises(vehicles.PairingError):
            vehicles.pair_tablet(self.con, self.bus, code, "tablet-abc")

    def test_unpair_releases_the_tablet(self):
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        code = vehicles.make_pairing_code(self.con, self.bus, vid)
        vehicles.pair_tablet(self.con, self.bus, code, "tablet-abc")
        vehicles.unpair(self.con, self.bus, vid)
        self.assertIsNone(vehicles.tablet_for(self.con, "tablet-abc"))

    def test_driver_with_home_vehicle(self):
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        did = drivers.create_driver(self.con, self.bus, "Sam", vehicle_id=vid)
        listing = drivers.list_drivers(self.con)
        self.assertEqual(listing[0]["name"], "Sam")
        self.assertEqual(listing[0]["vehicle_code"], "VAN-01")
        self.assertIn("driver.added", self.events_seen)

    def test_shift_validation_and_lookup(self):
        did = drivers.create_driver(self.con, self.bus, "Sam")
        now = time.time()
        with self.assertRaises(ValueError):
            schedule.add_shift(self.con, self.bus, did, now + 100, now)  # ends before start
        sid = schedule.add_shift(self.con, self.bus, did, now - 3600, now + 3600)
        covering = schedule.shifts_for(self.con, did)
        self.assertEqual(len(covering), 1)
        self.assertIn("shift.added", self.events_seen)

    def test_chat_window_and_events(self):
        vid = vehicles.create_vehicle(self.con, self.bus, "Van One")
        chat.send(self.con, self.bus, "office", vid, "heading out?")
        # a message from 25 hours ago must NOT appear in the 24h window
        self.con.execute(
            "INSERT INTO chat_messages(sender, vehicle_id, body, at) VALUES(?,?,?,?)",
            ("office", vid, "ancient", time.time() - 90000))
        self.con.commit()
        msgs = chat.recent(self.con, vid)
        self.assertEqual([m["body"] for m in msgs], ["heading out?"])
        self.assertIn("chat.message", self.events_seen)
        with self.assertRaises(ValueError):
            chat.send(self.con, self.bus, "office", vid, "   ")

if __name__ == "__main__":
    unittest.main()
