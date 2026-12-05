"""DMDsuite itself must be proven: its pillar suites run green on a
synthetic instance, it uses fake data only, the dashboard serves and runs,
the AGENT pillar is served through the dashboard, and the live client works
against a running (but synthetic) instance."""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from wsgiref.simple_server import make_server
from wsgiref.util import setup_testing_defaults

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dmdsuite import live_client, suites
from dmdsuite.dashboard import make_dmd_app


class SyntheticSuites(unittest.TestCase):
    def test_all_pillar_suites_pass_on_synthetic_instance(self):
        result = suites.run_all()
        fails = [c for c in result["checks"] if c["status"] == "fail"]
        self.assertEqual(fails, [], json.dumps(fails, indent=2))
        self.assertTrue(result["all_green"])
        pillars = {c["pillar"] for c in result["checks"]}
        self.assertIn("CORE", pillars)
        self.assertIn("PLUGEN", pillars)
        self.assertIn("JSON API", pillars)
        self.assertIn("AGENT", pillars)
        self.assertIn("SGEN", pillars)
        self.assertNotIn("UGEN", pillars)
        self.assertNotIn("UGEN AI", pillars)

    def test_fake_data_only(self):
        from engine.core import jobs
        inst = suites.SyntheticInstance()
        try:
            users = [r[0] for r in inst.con.execute(
                "SELECT username FROM users")]
            self.assertTrue(users and all(u.startswith("dmd_") for u in users),
                            users)
            jobs.create_job(inst.con, inst.bus, suites.fake_job_title(7))
            titles = [r[0] for r in inst.con.execute(
                "SELECT title FROM jobs")]
            self.assertTrue(titles and
                            all(t.startswith("[DMD-TEST]") for t in titles),
                            titles)
        finally:
            inst.close()


class DashboardApp(unittest.TestCase):
    def call(self, app, method, path, body=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        payload = json.dumps(body or {}).encode()
        env["wsgi.input"] = io.BytesIO(payload)
        env["CONTENT_LENGTH"] = str(len(payload))
        status = {}
        chunks = app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], b"".join(chunks)

    def test_dashboard_serves_the_ui(self):
        status, raw = self.call(make_dmd_app(), "GET", "/")
        self.assertEqual(status, "200 OK")
        self.assertIn(b"DMDsuite", raw)

    def test_dashboard_runs_synthetic_suites(self):
        status, raw = self.call(
            make_dmd_app(), "POST", "/api/dmd/run", {"mode": "synthetic"})
        result = json.loads(raw)
        self.assertEqual(status, "200 OK")
        self.assertTrue(result["all_green"], result["summary"])


class LiveClient(unittest.TestCase):
    def test_live_checks_against_a_running_synthetic_instance(self):
        inst = suites.SyntheticInstance()
        server = make_server("127.0.0.1", 0, inst.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            result = live_client.run_live_checks(base, inst.token,
                                                 do_roundtrip=True)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            inst.close()
        fails = [c for c in result["checks"] if c["status"] == "fail"]
        self.assertEqual(fails, [], json.dumps(fails))
        self.assertTrue(result["all_green"])


class RegistryEndpoints(unittest.TestCase):
    """The Swagger-style registry: a catalog, single calls, group calls -
    every check independently runnable, and the engine info endpoint."""

    def call(self, app, method, path, body=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        payload = json.dumps(body or {}).encode()
        env["wsgi.input"] = io.BytesIO(payload)
        env["CONTENT_LENGTH"] = str(len(payload))
        status = {}
        chunks = app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], b"".join(chunks)

    def test_every_registered_check_runs_on_its_own(self):
        # independence is the point: any check must be runnable alone,
        # in any order, without the rest of the suite having run first
        for entry in suites.TESTS:
            result = suites.run_one(entry["id"])
            check = result["checks"][0]
            # 'skip' is honest (SGEN awaits Phase 5); only 'fail' is wrong
            self.assertIn(check["status"], ("pass", "skip"),
                          "%s failed standalone: %s"
                          % (entry["id"], check["detail"]))

    def test_catalog_endpoint_lists_every_check(self):
        status, raw = self.call(make_dmd_app(), "GET", "/api/dmd/tests")
        self.assertEqual(status, "200 OK")
        data = json.loads(raw)
        self.assertEqual(data["count"], len(suites.TESTS))
        self.assertEqual(set(data["pillars"]), set(suites.PILLARS))
        for item in data["tests"]:
            for key in ("id", "name", "pillar", "category",
                        "description", "api"):
                self.assertIn(key, item)

    def test_run_endpoint_single_test_and_pillar(self):
        app = make_dmd_app()
        status, raw = self.call(app, "POST", "/api/dmd/run",
                                {"test": "core.integrity"})
        result = json.loads(raw)
        self.assertEqual(status, "200 OK")
        self.assertEqual([c["id"] for c in result["checks"]],
                         ["core.integrity"])
        self.assertTrue(result["all_green"], result)
        status, raw = self.call(app, "POST", "/api/dmd/run",
                                {"pillar": "JSON API"})
        result = json.loads(raw)
        self.assertEqual(status, "200 OK")
        self.assertTrue(result["checks"])
        self.assertTrue(all(c["pillar"] == "JSON API"
                            for c in result["checks"]))
        status, raw = self.call(app, "POST", "/api/dmd/run",
                                {"test": "no.such.test"})
        self.assertEqual(status, "404 Not Found")
        status, raw = self.call(app, "POST", "/api/dmd/run",
                                {"pillar": "NOPE"})
        self.assertEqual(status, "404 Not Found")

    def test_info_endpoint_reports_languages_pillars_and_the_agent_pillar(self):
        status, raw = self.call(make_dmd_app(), "GET", "/api/dmd/info")
        self.assertEqual(status, "200 OK")
        data = json.loads(raw)
        langs = {l["name"]: l for l in data["languages"]}
        self.assertIn("CPython", langs)
        self.assertTrue(langs["CPython"]["version"].startswith("3."))
        self.assertIn("SQLite", langs)
        self.assertTrue(langs["SQLite"]["version"])
        agent = data["agent"]
        self.assertEqual(len(agent["agents"]), 7)
        self.assertEqual([a["role"] for a in agent["agents"]][0], "architect")
        self.assertTrue(all(a["responsibility"] for a in agent["agents"]))
        self.assertFalse(agent["runs_a_model"])   # D17: no model in the engine
        self.assertTrue(agent["guarantee"]["checks"])
        self.assertIn("verify_box", agent["guarantee"]["verify"])
        ids = {d["id"] for d in data["locked_decisions"]}
        self.assertTrue({"D1", "D6", "D9", "D12", "D14", "D17",
                         "D18"} <= ids)
        self.assertNotIn("D16", ids)              # retired
        self.assertEqual({p["id"] for p in data["pillars"]},
                         {"CORE", "PLUGEN", "JSON API", "AGENT", "SGEN"})


class WordAudit(unittest.TestCase):
    """The WORD AUDIT (D18): the OWNER types up to five plain words; the
    audit sweeps EVERY area (pillar code, the UI, tests, plugins,
    products, design documents) and returns one plain-English brief an
    EXTERNAL AI can act on. It is READ-ONLY and refuses nonsense."""

    def call(self, app, method, path, body=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        payload = json.dumps(body or {}).encode()
        env["wsgi.input"] = io.BytesIO(payload)
        env["CONTENT_LENGTH"] = str(len(payload))
        status = {}
        chunks = app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], b"".join(chunks)

    def absent_word(self):
        # built at runtime on purpose: spelled whole in this file it WOULD
        # exist, and the audit would honestly report it as present
        return "zzqx_" + "gone_" + "nowhere"

    def test_scan_door_returns_the_payload_and_remembers_it(self):
        word = self.absent_word()
        status, raw = self.call(make_dmd_app(), "POST", "/api/dmd/scan",
                                {"words": [word]})
        self.assertEqual(status, "200 OK")
        data = json.loads(raw)
        self.assertEqual(data["mode"], "word-audit")
        self.assertTrue(data["read_only"])
        self.assertEqual([w["word"] for w in data["per_word"]], [word])
        self.assertEqual(data["per_word"][0]["verdict_id"], "not-present")
        # the dashboard may show the last audit again without re-scanning
        status, raw = self.call(make_dmd_app(), "GET", "/api/dmd/scan/last")
        self.assertEqual(status, "200 OK")
        self.assertEqual(json.loads(raw)["per_word"][0]["word"], word)

    def test_the_door_is_post_only_and_a_bad_word_list_is_400(self):
        status, _ = self.call(make_dmd_app(), "GET", "/api/dmd/scan")
        self.assertEqual(status, "404 Not Found")
        status, raw = self.call(make_dmd_app(), "POST", "/api/dmd/scan",
                                {"words": ["a1", "b2", "c3", "d4", "e5", "f6"]})
        self.assertEqual(status, "400 Bad Request")
        self.assertIn("5", json.loads(raw)["error"])

    def test_the_sweep_reaches_code_ui_tests_boxes_and_documents(self):
        from dmdsuite import word_audit
        res = word_audit.audit(["engine", "core"])
        self.assertGreater(res["files_scanned"], 60,
                           "the audit is not sweeping the whole engine")
        areas = {a for w in res["per_word"] for a, _hits in w["areas"]}
        for wanted in ("CORE", "PLUGEN", "AGENT", "SGEN", "TESTS",
                       "DMDsuite UI", "DESIGN DOCS"):
            self.assertIn(wanted, areas, sorted(areas))
        for w in res["per_word"]:
            self.assertGreater(w["hits"], 0)
            for c in w["classes"]:
                self.assertIn(c["class"], word_audit.CLASSES, c["class"])
                self.assertTrue(c["what"], "a REMOVAL CLASS without an "
                                          "instruction for the AI")
            for rec in w["file_list"]:
                self.assertNotIn("\\", rec["file"],
                                 "file paths must travel as plain forward-slash "
                                 "paths: %s" % rec["file"])
                parts = rec["file"].split("/")
                self.assertFalse([p for p in parts if p in word_audit.SKIP_DIRS],
                                 "the audit opened a closed area: %s"
                                 % rec["file"])
        self.assertLessEqual(len(res["per_word"]), word_audit.MAX_WORDS)

    def test_words_are_cleaned_deduped_and_nonsense_refused(self):
        from dmdsuite import word_audit
        self.assertEqual(word_audit.clean_words("One, two;three  ONE"),
                         ["One", "two", "three"])
        self.assertEqual(len(word_audit.clean_words("w0 w1 w2 w3 w4")),
                         word_audit.MAX_WORDS)
        for bad, why in ((None, "no words"),
                         (["x"], "one character"),
                         (["bad word"], "a space inside a word"),
                         (["drop; table"], "punctuation that could hide a "
                          "command"),
                         (["a"] * 6, "six words")):
            with self.assertRaises(word_audit.AuditError,
                                   msg="accepted %r (%s)" % (bad, why)):
                word_audit.clean_words(bad)

    def test_closed_areas_are_never_opened_and_live_data_untouched(self):
        from dmdsuite import word_audit
        res = word_audit.audit(["business", "job"])
        self.assertIn("data", res["never_opened"])
        self.assertIn("__pycache__", res["never_opened"])
        for w in res["per_word"]:
            for rec in w["file_list"]:
                self.assertNotIn("/data/", "/" + rec["file"],
                                 "live business data was read: %s" % rec["file"])

    def test_the_audit_changes_nothing_and_marks_locked_history(self):
        import shutil
        from dmdsuite import word_audit
        root = tempfile.mkdtemp(prefix="dmdsuite_wordaudit_")
        try:
            os.makedirs(os.path.join(root, "data"))
            with open(os.path.join(root, "core.py"), "w",
                      encoding="utf-8") as fh:
                fh.write("needle = 'live code'\n# needle in a comment\n")
            with open(os.path.join(root, "ENGINE-SPEC.md"), "w",
                      encoding="utf-8") as fh:
                fh.write("needle in ordinary prose\nD9. needle was retired by "
                         "decision D9.\n")
            with open(os.path.join(root, "data", "business.db"), "w",
                      encoding="utf-8") as fh:
                fh.write("needle inside a live database\n")

            def snapshot():
                seen = set()
                for dirpath, _dirs, filenames in os.walk(root):
                    for name in filenames:
                        path = os.path.join(dirpath, name)
                        st = os.stat(path)
                        seen.add((os.path.relpath(path, root), st.st_size,
                                  st.st_mtime_ns))
                return seen

            before = snapshot()
            res = word_audit.audit("needle", root=root)
            self.assertEqual(before, snapshot(),
                               "the audit touched the tree it may only read")
            entry = res["per_word"][0]
            self.assertEqual(sorted(r["file"] for r in entry["file_list"]),
                             sorted(["core.py", "ENGINE-SPEC.md"]))
            classes = {c["class"] for c in entry["classes"]}
            self.assertIn("protected-history", classes)
            self.assertIn("engine-code", classes)
            self.assertIn("code-comment", classes)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_the_brief_is_the_thing_the_ai_reads(self):
        from dmdsuite import word_audit
        res = word_audit.audit(["engine", "core"])
        brief = res["brief_markdown"]
        self.assertIn("WORD AUDIT BRIEF", brief.splitlines()[0])
        for word in res["words"]:
            self.assertIn(word, brief)
        for needed in ("NOTHING MAY BREAK", "REMOVAL CLASS",
                       "protected-history", "DO NOT ERASE",
                       "LIVE DATA IS OFF LIMITS",
                       "python -m unittest discover -s tests"):
            self.assertIn(needed, brief,
                          "the brief is missing its instruction %r" % needed)

    def test_cli_refuses_a_bad_word_in_plain_english(self):
        import contextlib
        from dmdsuite import word_audit
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = word_audit.main(["drop; table"])
        self.assertEqual(code, 2)
        self.assertIn("word audit refused:", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
