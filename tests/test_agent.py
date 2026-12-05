"""AGENT (decisions D14 + D17): the seven-agent standard an EXTERNAL AI must
follow, the guarantee its work is verified against, and the Engine Knowledge
System AGENT reads from.

There is no model in the software: AGENT holds the standard, the guarantee
and the memory. An external AI does the building; verify_box does the checking.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.agent import (AGENTS, ORDER, STAGES, RULES, FORBIDDEN,
                          agent_brief, agent_prompt, target_root, verify_box)
from engine import knowledge

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE_ID = "agent_probe"


def probe_manifest(fid=PROBE_ID, **over):
    man = {"id": fid, "name": "Agent Probe", "version": "0.1.0",
           "description": "Probe plugin used by the AGENT guarantee tests.",
           "capabilities": ["events"], "requires": [], "options": [],
           "tables": [], "permissions": [],
           "events": {"publishes": [PROBE_ID + ".pinged"],
                      "subscribes": ["job.completed"]},
           "ui": {}}
    man.update(over)
    return man


PROBE_CODE = (
    "def install(plugin):\n"
    "    def on_done(data):\n"
    "        plugin.emit('agent_probe.pinged', {'ok': True})\n"
    "    plugin.on('job.completed', on_done)\n")


def write_box(parent, fid, manifest, code=PROBE_CODE):
    folder = os.path.join(parent, fid)
    os.makedirs(folder)
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as fh:
        fh.write(code)
    return folder


class SevenAgentsStandard(unittest.TestCase):
    def test_the_seven_agents_exist_in_the_locked_order(self):
        self.assertEqual(ORDER, ["architect", "designer", "developer", "qa",
                                 "security", "reviewer", "documentation"])
        self.assertEqual(STAGES, ["context"] + ORDER)
        self.assertEqual(len(AGENTS), 7)
        for role in ORDER:
            self.assertTrue(AGENTS[role]["responsibility"])
            self.assertTrue(AGENTS[role]["system"])
        self.assertEqual(AGENTS["documentation"]["responsibility"],
                         "Maintains engine knowledge.")

    def test_agent_prompt_hands_off_one_locked_agent(self):
        built = agent_prompt("developer", "the retrieved knowledge",
                             "build the plugin")
        self.assertEqual(built["role"], "developer")
        self.assertEqual(built["responsibility"], "Implements functionality.")
        self.assertEqual(built["task"], "build the plugin")
        self.assertIn("DEVELOPER", built["system"])
        self.assertIn("THE ENGINE RULES", built["system"])
        self.assertIn("the retrieved knowledge", built["system"])

    def test_an_unknown_role_is_refused(self):
        with self.assertRaises(KeyError):
            agent_prompt("wizard", "", "task")


class PromptsAreLockedToTheRules(unittest.TestCase):
    def test_the_team_prompts_carry_the_d_rules(self):
        team = "".join(AGENTS[r]["system"] for r in ORDER)
        for needle in ("D6", "D8", "D9", "D12", "RULES 1-4", "PLUGEN",
                       "JSON API"):
            self.assertIn(needle, team)
        for role in ORDER:
            self.assertIn(role.upper(), AGENTS[role]["system"])
        for role in ORDER[:-1]:      # every working agent gets the rules block
            self.assertIn("THE ENGINE RULES", AGENTS[role]["system"])
        self.assertIn(RULES, AGENTS["architect"]["system"])
        self.assertIn("design tokens", AGENTS["designer"]["system"].lower())

    def test_no_model_adapters_or_pipeline_survive_anywhere(self):
        # D17: the AI runtime was removed from the software, not hidden.
        for mod in ("engine.ai", "engine.ai.model", "engine.ai.pipeline",
                    "engine.ai.agents"):
            with self.assertRaises(ImportError):
                __import__(mod)
            self.assertFalse(os.path.exists(os.path.join(
                ROOT, "engine", "ai", mod.split(".")[-1] + ".py")))
        self.assertTrue(os.path.isfile(
            os.path.join(ROOT, "engine", "agent", "agents.py")))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "dmdsuite",
                                                     "studio.py")))


class Guarantee(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.feats = os.path.join(self.root, "plugins")
        self.prod = os.path.join(self.root, "products", "towing", "plugins")
        os.makedirs(self.feats)
        os.makedirs(self.prod)
        with open(os.path.join(self.root, "products", "towing",
                               "product.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "Towing", "version": "0.0.1", "plugins": {}},
                      fh)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_good_box_is_approved_and_left_in_place(self):
        plugin = write_box(self.feats, PROBE_ID, probe_manifest())
        report = verify_box(plugin, self.root, scope="global")
        self.assertEqual(report["status"], "approved", report)
        self.assertEqual(report["feature_id"], PROBE_ID)
        self.assertEqual(report["box_path"], "plugins/" + PROBE_ID)
        self.assertTrue(os.path.isdir(plugin))
        self.assertIn("removed cleanly", report["detail"])

    def test_a_wrong_id_box_is_refused_and_deleted(self):
        plugin = write_box(self.feats, PROBE_ID,
                        probe_manifest(id="not_the_folder"))
        report = verify_box(plugin, self.root, scope="global")
        self.assertEqual(report["status"], "refused")
        self.assertIn("does not match its folder", report["detail"])
        self.assertFalse(os.path.isdir(plugin))

    def test_a_stray_file_is_refused(self):
        plugin = write_box(self.feats, PROBE_ID, probe_manifest())
        with open(os.path.join(plugin, "notes.txt"), "w", encoding="utf-8") as fh:
            fh.write("stray\n")
        report = verify_box(plugin, self.root, scope="global")
        self.assertEqual(report["status"], "refused")
        self.assertIn("notes.txt", report["detail"])
        self.assertFalse(os.path.isdir(plugin))

    def test_claiming_a_core_table_beats_any_say_so(self):
        man = probe_manifest(capabilities=["data", "events"], tables=["jobs"])
        plugin = write_box(self.feats, PROBE_ID, man)
        report = verify_box(plugin, self.root, scope="global")
        self.assertEqual(report["status"], "refused")
        self.assertIn("jobs", report["detail"])
        self.assertFalse(os.path.isdir(plugin))

    def test_a_forbidden_import_is_caught_by_name(self):
        plugin = write_box(self.feats, PROBE_ID, probe_manifest(),
                        "import sqlite3\n\n"
                        "def install(plugin):\n    pass\n")
        report = verify_box(plugin, self.root, scope="global")
        self.assertEqual(report["status"], "refused")
        self.assertIn("import sqlite3", report["detail"])
        self.assertFalse(os.path.isdir(plugin))

    def test_product_boxes_stay_in_their_product(self):
        plugin = write_box(self.prod, PROBE_ID, probe_manifest())
        report = verify_box(plugin, self.root, product="towing", scope="product")
        self.assertEqual(report["status"], "approved", report)
        self.assertEqual(report["box_path"],
                         "products/towing/plugins/" + PROBE_ID)
        self.assertFalse(os.path.exists(os.path.join(self.feats, PROBE_ID)))
        stray = write_box(self.feats, PROBE_ID, probe_manifest())
        second = verify_box(stray, self.root, product="towing", scope="product")
        self.assertEqual(second["status"], "refused")
        self.assertIn("products/towing/plugins", second["detail"])
        self.assertFalse(os.path.isdir(stray))

    def test_target_root_validates_the_scope(self):
        self.assertEqual(os.path.basename(target_root(self.root)), "plugins")
        self.assertEqual(os.path.relpath(
            target_root(self.root, "towing", "product"), self.root)
            .replace("\\", "/"), "products/towing/plugins")
        with self.assertRaises(ValueError):
            target_root(self.root, scope="galaxy")
        with self.assertRaises(ValueError):
            target_root(self.root, scope="product")


class ExternalAIHandoff(unittest.TestCase):
    def test_agent_hands_over_knowledge_prompts_and_guarantee(self):
        brief = agent_brief(ROOT, "add a towing plugin that pings on job done")
        self.assertEqual(brief["stages"], ["context"] + ORDER)
        self.assertEqual([a["role"] for a in brief["agents"]], ORDER)
        self.assertTrue(all(a["system"] and a["task"] for a in brief["agents"]))
        self.assertEqual(brief["rules"], RULES)
        self.assertIn("ENGINE KNOWLEDGE", brief["context_pack"])
        self.assertTrue(any("PLUGEN contract" in check
                            for check in brief["guarantee"]["checks"]))
        self.assertIn("verify_box", brief["guarantee"]["verify"])
        # no model is called: a brief is pure assembled text
        self.assertNotIn("model", brief)
        self.assertNotIn("adapter", brief)


class EngineKnowledgeServesAGENTSlice(unittest.TestCase):
    def setUp(self):
        self.idx = knowledge.build_index(ROOT)

    def test_the_index_is_rebuilt_from_source(self):
        self.assertIn("sample", {b["id"] for b in self.idx["plugins"]})
        self.assertTrue(self.idx["endpoints"])
        self.assertIn("engine/agent/agents.py", self.idx["files"])
        self.assertIn("engine/agent/guarantee.py", self.idx["files"])
        self.assertNotIn("engine/ai/model.py", self.idx["files"])

    def test_the_locked_decisions_include_the_merge(self):
        dec_ids = {d["id"] for d in self.idx["decisions"]}
        for wanted in ("D8", "D9", "D12", "D13", "D15", "D16", "D17"):
            self.assertIn(wanted, dec_ids)

    def test_a_query_gets_only_the_slice_it_needs(self):
        hits = knowledge.retrieve(self.idx, "D8 PLUGEN plugin engine official name")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["section"], "decision")
        self.assertEqual(hits[0]["id"], "D8")
        pack = knowledge.context_pack(self.idx, "design tokens UI system")
        self.assertIn("ENGINE KNOWLEDGE", pack)
        self.assertIn("D12", pack)
        # a slice, not the whole index: well under half the full dump.
        whole = json.dumps(self.idx, sort_keys=True)
        self.assertLess(len(pack), len(whole) // 2)


if __name__ == "__main__":
    unittest.main()
