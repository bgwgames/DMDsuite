"""The Engine Knowledge System (decision D15): the engine's permanent
memory of itself, and retrieval that hands an AI only what a task needs.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import knowledge

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class IndexBuilder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = knowledge.build_index(ROOT)

    def test_every_feature_box_is_indexed_with_its_purpose(self):
        plugins = {b["id"]: b for b in self.index["plugins"]}
        self.assertIn("sample", plugins)
        self.assertEqual(plugins["sample"]["scope"], "global")
        self.assertTrue(plugins["sample"]["purpose"])

    def test_schema_and_relationships_are_indexed(self):
        self.assertIn("jobs", self.index["schema"])
        self.assertIn("status", self.index["schema"]["jobs"]["columns"])
        # sessions references users - a relationship the AI can see
        self.assertTrue(any("users" in r for r in
                            self.index["schema"]["sessions"]["references"]))

    def test_core_and_feature_endpoints_are_indexed(self):
        core = self.index["endpoints"]["core"]
        self.assertIn("/api/health", core)
        self.assertIn("/api/auth/signin", core)
        self.assertEqual(self.index["endpoints"]["plugins"]["sample"],
                         "/api/sample/*")

    def test_ui_standards_and_locked_decisions_are_indexed(self):
        self.assertIsNotNone(self.index["ui"]["design_tokens"])   # D12
        ids = {d["id"] for d in self.index["decisions"]}
        self.assertTrue({"D8", "D9", "D12", "D13"} <= ids)

    def test_tests_and_file_locations_are_indexed(self):
        files = {t["file"] for t in self.index["tests"]}
        self.assertIn("tests/test_core.py", files)
        self.assertIn("engine/core/web.py", self.index["files"])


class Retrieval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = knowledge.build_index(ROOT)

    def test_retrieve_returns_the_right_decision_first(self):
        hits = knowledge.retrieve(self.index,
                                  "D8 PLUGEN plugin engine official name")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["section"], "decision")
        self.assertEqual(hits[0]["id"], "D8")

    def test_context_pack_is_plain_text_with_the_relevant_slice(self):
        pack = knowledge.context_pack(self.index, "design tokens UI system")
        self.assertIn("ENGINE KNOWLEDGE", pack)
        self.assertIn("[ui]", pack)

    def test_write_bundle_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bundle.json")
            knowledge.write_bundle(self.index, path)
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["version"], 1)
