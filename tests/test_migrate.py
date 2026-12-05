"""Spec 8b: move-to-another-device package - export, verify, import, refuse corruption."""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import db, jobs
from engine.core.events import EventBus
from engine.core import migrate

class MigrateTests(unittest.TestCase):
    def _make_install(self, root):
        con = db.connect(os.path.join(root, "data", "t.db"))
        bus = EventBus()
        db.init(con)
        jobs.create_job(con, bus, "job that must survive the move")
        with open(os.path.join(root, "product.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "Test Product"}, fh)
        return con

    def test_roundtrip(self):
        a = tempfile.TemporaryDirectory()
        b = tempfile.TemporaryDirectory()
        con = self._make_install(a.name)
        pkg = os.path.join(a.name, "move.zip")
        migrate.export_package(con, a.name, pkg)
        con.close()
        restored = migrate.import_package(b.name, pkg)
        self.assertIn("data/t.db", restored)
        self.assertIn("product.json", restored)
        con2 = db.connect(os.path.join(b.name, "data", "t.db"))
        rows = con2.execute("SELECT title FROM jobs").fetchall()
        self.assertEqual([r["title"] for r in rows], ["job that must survive the move"])
        con2.close()
        a.cleanup(); b.cleanup()

    def test_corrupted_file_refused_and_nothing_written(self):
        a = tempfile.TemporaryDirectory()
        b = tempfile.TemporaryDirectory()
        con = self._make_install(a.name)
        pkg = os.path.join(a.name, "move.zip")
        migrate.export_package(con, a.name, pkg)
        con.close()
        del con
        # flip one byte inside the database copy of the zip
        with zipfile.ZipFile(pkg) as zin:
            manifest = zin.read("manifest.json")
            others = {i: zin.read(i) for i in zin.namelist() if i not in ("data/t.db", "manifest.json")}
            bad_db = bytearray(zin.read("data/t.db"))
            bad_db[-1] ^= 0xFF
        with zipfile.ZipFile(pkg + ".bad", "w") as zout:
            zout.writestr("manifest.json", manifest)
            zout.writestr("data/t.db", bytes(bad_db))
            for name, data in others.items():
                zout.writestr(name, data)
        with self.assertRaises(ValueError):
            migrate.import_package(b.name, pkg + ".bad")
        self.assertFalse(os.path.exists(os.path.join(b.name, "data")),
                         "a failed integrity check must not write anything")
        a.cleanup(); b.cleanup()

if __name__ == "__main__":
    unittest.main()
