"""Spec rule 3 + rule 4: every build is tested, each plugin off one at a
time must still work, and invalid combinations are refused in plain English."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import db
from engine.core.events import EventBus
from engine.core.jobs import create_job, set_status
from engine.plugins import install, validate_product

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def run_smoke(sample_on):
    with open(os.path.join(ROOT, "products", "first_call", "product.json"),
              encoding="utf-8") as fh:
        product = json.load(fh)
    product["plugins"]["sample"]["on"] = sample_on
    tmp = tempfile.TemporaryDirectory()
    con = db.connect(os.path.join(tmp.name, "t.db"))
    bus = EventBus()
    active = install(con, bus, product, os.path.join(ROOT, "plugins"))
    jid = create_job(con, bus, "smoke job")
    set_status(con, bus, jid, "completed")  # must never raise, plugin on or off
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if sample_on:
        self_rows = con.execute("SELECT note FROM sample_items").fetchall()
        assert self_rows, "plugin should have reacted to job.completed"
    else:
        assert "sample_items" not in tables, "removed plugin left its data behind"
    con.close()
    tmp.cleanup()

class SegregationTests(unittest.TestCase):
    def test_build_with_feature(self):
        run_smoke(True)

    def test_build_without_feature_breaks_nothing(self):
        run_smoke(False)

    def test_unknown_feature_refused(self):
        errors = validate_product(
            {"plugins": {"ghost": {"on": True}}}, {"sample": ("sample", {})})
        self.assertTrue(any("Unknown plugin" in e for e in errors))

    def test_undeclared_dependency_refused(self):
        discovered = {"a": ("a", {"id": "a", "name": "A", "requires": ["b"]}),
                      "b": ("b", {"id": "b", "name": "B"})}
        errors = validate_product({"plugins": {"a": {"on": True}}}, discovered)
        self.assertTrue(any("needs" in e for e in errors))

    def test_unknown_sub_feature_refused(self):
        discovered = {"a": ("a", {"id": "a", "name": "A",
                                  "options": [{"id": "real", "default": True}]})}
        errors = validate_product(
            {"plugins": {"a": {"on": True, "options": {"imagined": True}}}}, discovered)
        self.assertTrue(any("sub-plugin" in e for e in errors))

if __name__ == "__main__":
    unittest.main()
