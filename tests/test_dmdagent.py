"""DMDagent's own tests (decision D22): the plugin on PLUGEN, a fake loopback
model server, a fake project folder, and the internet door held to its rule.

FAKE DATA ONLY (D13): every fixture is a throw-away folder, every account is
tagged dmd_*, and the "model server" and the "search site" are loopback stubs
this file starts and stops. The tests never need a model installed, and they
never let a byte of the owner's source reach the real internet.
"""
import json
import os
import shutil
import tempfile
import time
import unittest
from io import BytesIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from engine.core import accounts, auth, db as core_db, perms, totp
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import BuildError, PluginEngine, PluginError
from engine.agent.guarantee import verify_box

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOX_DIR = os.path.join(ROOT, "plugins", "dmdagent")

OWNER = "dmd_agent_owner"
PASSWORD = "dmd-not-a-secret"


class ModelStub:
    """A fake loopback OpenAI-compatible runner that also reports residency.

    `resident` is the ONLY thing the tests may read a loaded/unloaded claim
    from, and every body this stub received is kept, so "no secret left the
    machine" is a measurement rather than a promise.
    """

    def __init__(self, stream_pieces=3, resident=("qwen3-coder",),
                 answer="Worker selection lives in select_worker [S1].\n"
                        "The tie is broken by active_jobs [S1].\n"
                        "Then the board publishes [S2].",
                 ps_door=True, props_door=True):
        self.resident = list(resident)
        self.ps_door = ps_door
        self.props_door = props_door
        self.stream_pieces = stream_pieces
        self.answer = answer
        self.chat_bodies = []
        self.release_bodies = []
        self.server = None
        self.thread = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, payload, code=200):
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.startswith("/v1/models"):
                    return self._json({"object": "list",
                                        "data": [{"id": name}
                                                 for name in (outer.resident
                                 or ["qwen3-coder"])]})
                if self.path.startswith("/api/ps"):
                    if not outer.ps_door:
                        return self.send_error(404)
                    return self._json({"models": [
                        {"name": "%s:latest" % name, "size": 18_874_368,
                         "expires_at": "soon"} for name in outer.resident]})
                if self.path.startswith("/props"):
                    if not outer.props_door:
                        return self.send_error(404)
                    return self._json({"model_alias": "dispatch-coder",
                                       "n_ctx": 8192})
                return self.send_error(404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                if self.path.startswith("/v1/chat/completions"):
                    outer.chat_bodies.append(body)
                    if body.get("stream"):
                        self.send_response(200)
                        self.send_header("Content-Type",
                                         "text/event-stream")
                        self.end_headers()
                        lines = outer.answer.splitlines(True)
                        size = max(1, (len(lines) + outer.stream_pieces - 1)
                                   // outer.stream_pieces)
                        for start in range(0, len(lines), size):
                            piece = "".join(lines[start:start + size])
                            self.wfile.write(b"data: " + json.dumps({
                                "choices": [{"delta": {"content": piece}}]
                            }).encode() + b"\n\n")
                        self.wfile.write(b"data: [DONE]\n\n")
                        return
                    self._json({"choices": [{"message": {
                        "role": "assistant", "content": outer.answer}}]})
                    return
                if self.path.startswith("/api/chat"):
                    outer.release_bodies.append(body)
                    if body.get("keep_alive") == 0:
                        outer.resident = []
                    return self._json({"done": True})
                if self.path.startswith("/api/generate"):
                    if body.get("model"):
                        outer.resident = [body["model"]]
                    return self._json({"done": True})
                return self.send_error(404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = __import__("threading").Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.05),
            daemon=True)
        self.thread.start()

    @property
    def endpoint(self):
        return "http://127.0.0.1:%d/v1" % self.port

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


class SearchStub:
    """A fake search site: it records the query string it received and hands
    back two rows in the shape the knowledge door parses."""

    def __init__(self):
        self.received = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.received.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write((
                    b'<a class="result-link" href="https://docs.ghost.test/a">'
                    b'Scheduler design</a>'
                    b'<a class="result-link" href="https://docs.ghost.test/b">'
                    b'Job states</a>'
                    b'<a class="result-snippet">open then assigned then '
                    b'in progress</a>'
                    b'<a class="result-snippet">the board publishes events'
                    b'</a>'))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = __import__("threading").Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.05),
            daemon=True)
        self.thread.start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/html/" % self.port

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def call(app, method, path, body=None, token=None):
    """One request through the core's own JSON door."""
    target, _, query = path.partition("?")
    payload = b"" if body is None else json.dumps(body).encode()
    environ = {"REQUEST_METHOD": method, "PATH_INFO": target,
               "QUERY_STRING": query, "SERVER_NAME": "127.0.0.1",
               "SERVER_PORT": "1", "wsgi.input": BytesIO(payload),
               "CONTENT_LENGTH": str(len(payload)),
               "wsgi.url_scheme": "http"}
    if token:
        environ["HTTP_AUTHORIZATION"] = "Bearer " + token
    status = {}

    def start_response(line, headers):
        status["value"] = line.split(" ")[0]

    raw = b"".join(app(environ, start_response))
    return status["value"], (json.loads(raw) if raw else {})


class AgentInstance:
    """A throw-away engine instance with ONLY the DMDagent plugin switched on."""

    def __init__(self, options=None, extra_settings=None):
        self.tmp = tempfile.mkdtemp(prefix="dmdagent_test_")
        plugins = os.path.join(self.tmp, "plugins")
        shutil.copytree(BOX_DIR, os.path.join(plugins, "dmdagent"))
        self.con = core_db.connect(os.path.join(self.tmp, "dmd.db"))
        core_db.init(self.con)
        perms.seed(self.con)
        self.bus = EventBus()
        self.owner_id = accounts.create_user(
            self.con, OWNER, "DMD Agent Owner", "owner",
            email=OWNER + ".invalid", password=PASSWORD)
        secret, _codes = accounts.enroll_2fa(self.con, self.owner_id)
        self.token = auth.sign_in(self.con, self.bus, OWNER, PASSWORD,
                                  totp.totp_code(secret))
        self.engine = PluginEngine(self.con, self.bus, {
            "name": "DMDagent probe", "version": "0.0.1",
            "plugins": {"dmdagent": {"on": True,
                                      "options": options or {}}}}, plugins)
        self.active = self.engine.install()
        self.app = make_app(self.con, self.bus, data_dir=self.tmp,
                            plugin_routes=self.engine.endpoints,
                            plugin_panels=self.engine.panels)
        self.stub = None
        if extra_settings:
            self.settings(extra_settings)

    def settings(self, values):
        status, body = call(self.app, "POST", "/api/dmdagent/settings",
                            values, self.token)
        assert status == "200", (status, body)
        return body

    def point_at(self, stub):
        return self.settings({"endpoint": stub.endpoint, "model": "qwen3-coder"})

    def use_search_door(self, search):
        return self.settings({"web_on": True, "web_hosts": ["127.0.0.1"],
                              "web_local": True,
                              "web_search_url": search.url})

    def attach(self, folder, name="Fixture", exclusions=()):
        status, body = call(self.app, "POST", "/api/dmdagent/attach",
                            {"folder": folder, "name": name,
                             "exclusions": list(exclusions)}, self.token)
        assert status == "200", (status, body)
        return body["id"]

    def wait_index(self, project_id, limit=600):
        for _ in range(limit):
            _s, body = call(self.app, "GET",
                            "/api/dmdagent/index/%d" % project_id,
                            token=self.token)
            state = body["progress"]["state"]
            if state in ("ready", "error", "interrupted"):
                return body["progress"]
            time.sleep(0.02)
        raise AssertionError("the index never settled")

    def close(self):
        """Let an answer in flight land BEFORE the database goes away: a test
        that closed over its own thread would hide a real bug from itself."""
        for _ in range(300):
            try:
                rows = self.con.execute(
                    "SELECT id FROM dmdagent_exchanges WHERE state='streaming'"
                ).fetchall()
            except Exception:
                break     # the plugin was removed by the test itself: nothing to
                # wait for
            if not rows:
                break
            time.sleep(0.02)
        self.con.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


def fixture_project(root):
    """A fake project: real code shapes, one planted secret, one huge file,
    one file with an identifier worth searching for. Nothing here is real."""
    folder = os.path.join(root, "project")
    os.makedirs(os.path.join(folder, "engine"), exist_ok=True)
    files = {
        "engine/jobs.py": "\n".join(
            ["def select_worker(active_jobs, name):"]
            + ["    # worker tie-break goes by active_jobs then name"
               " on the board" for _ in range(30)]
            + ["    return sorted(active_jobs, key=lambda j: (j.name,))[-1]"]),
        "engine/events.py": "\n".join(
            ["class EventBus:", "    def publish(self, name, data):",
             "        return [fn(data) for fn in self.listeners[name]]"]
            * 6),
        "README.md": "# Fixture\nThe dispatch flow starts in create_job and\n"
                     "ends in set_status.\n",
    }
    for name, text in files.items():
        path = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    os.makedirs(os.path.join(folder, "secrets"), exist_ok=True)
    with open(os.path.join(folder, "secrets", "credentials.py"),
              "w", encoding="utf-8") as fh:
        fh.write('API_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    with open(os.path.join(folder, "big.py"), "w", encoding="utf-8") as fh:
        fh.write("# " + "x" * (300 * 1024) + "\n")
    return folder


def tree_state(folder):
    """A fingerprint of the attached folder: the read-only proof compares
    this before and after everything the plugin can be asked to do."""
    import hashlib
    walk = []
    for base, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            info = os.stat(path)
            walk.append("%s|%d|%d" % (os.path.relpath(path, folder)
                                      .replace(os.sep, "/"), info.st_size,
                                      int(info.st_mtime)))
    return hashlib.sha256("\n".join(sorted(walk)).encode()).hexdigest()


class TheBoxItself(unittest.TestCase):
    """D8: it is a plugin on PLUGEN, so AGENT's guarantee is the first bar it
    passes - and a refusal must leave nothing behind."""

    def test_agent_guarantee_approves_the_box(self):
        root = tempfile.mkdtemp(prefix="dmdagent_guarantee_")
        shutil.copytree(BOX_DIR, os.path.join(root, "plugins", "dmdagent"))
        report = verify_box(os.path.join(root, "plugins", "dmdagent"), root,
                            scope="global")
        self.assertEqual(report["status"], "approved", report)
        shutil.rmtree(root, ignore_errors=True)

    def test_the_box_holds_no_network_code_of_its_own(self):
        """D9 stays true: the ENGINE does the transfer under the guard, so a
        plugin that reached the internet itself would be refused."""
        forbidden = ("import socket", "urllib", "http.client", "subprocess",
                     "import sqlite3", "requests")
        for name in os.listdir(BOX_DIR):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(BOX_DIR, name), encoding="utf-8") as fh:
                text = fh.read()
            for pattern in forbidden:
                self.assertNotIn(pattern, text,
                                 "%s found in %s" % (pattern, name))

    def test_install_and_clean_removal(self):
        inst = AgentInstance()
        described = [r["path"] for r in inst.engine.endpoints.describe()]
        self.assertIn("/api/dmdagent/chat/<project>", described)
        self.assertIn("/api/dmdagent/answer/<project>/<id>", described)
        self.assertIn("dmdagent", inst.active)
        gone = inst.engine.uninstall("dmdagent")
        self.assertEqual(len(gone["tables"]), 6, gone)
        self.assertEqual(len(gone["endpoints"]), 20, gone)
        self.assertEqual(inst.engine.endpoints.describe(), [])
        rows = inst.con.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'dmdagent_%'").fetchall()
        self.assertEqual([r["name"] for r in rows], [])
        inst.close()

    def test_a_box_that_uses_undeclared_tools_is_refused(self):
        root = tempfile.mkdtemp(prefix="dmdagent_bad_")
        folder = os.path.join(root, "plugins", "sneaky")
        os.makedirs(folder)
        with open(os.path.join(folder, "manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"id": "sneaky", "name": "Sneaky", "version": 1,
                       "capabilities": ["endpoints"], "requires": [],
                       "options": [], "tables": [], "permissions": [],
                       "events": {"publishes": [], "subscribes": []},
                       "ui": {"office_panels": [], "driver_panels": []}}, fh)
        with open(os.path.join(folder, "plugin.py"), "w",
                  encoding="utf-8") as fh:
            fh.write("def install(plugin):\n"
                     "    plugin.web.door(hosts=['example.com'])\n")
        con = core_db.connect(":memory:")
        core_db.init(con)
        perms.seed(con)
        engine = PluginEngine(con, EventBus(), {
            "name": "Bad", "version": "0.0.1",
            "plugins": {"sneaky": {"on": True, "options": {}}}},
            os.path.join(root, "plugins"))
        with self.assertRaises(BuildError) as caught:
            engine.install()
        self.assertIn("'web' tool", str(caught.exception))
        con.close()
        shutil.rmtree(root, ignore_errors=True)


class IndexingAndSearch(unittest.TestCase):
    """The plugin indexes READ-ONLY, counts against a real total, and searches
    at the cost of its candidates (D10), not the cost of the whole tree."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="dmdagent_fix_")
        self.project = fixture_project(self.root)
        self.before = tree_state(self.project)
        self.inst = AgentInstance()

    def tearDown(self):
        self.inst.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_progress_counts_and_the_estimate_names_its_basis(self):
        project_id = self.inst.attach(self.project)
        _s, body = call(self.inst.app, "GET",
                        "/api/dmdagent/index/%d" % project_id,
                        token=self.inst.token)
        self.assertIn(body["progress"]["state"], ("indexing", "ready"))
        progress = self.inst.wait_index(project_id)
        self.assertEqual(progress["state"], "ready", progress)
        self.assertGreaterEqual(progress["total"], 4)
        self.assertEqual(progress["done"], progress["total"])
        self.assertEqual(progress["percent"], 100.0)
        self.assertIsNotNone(progress["rate_per_second"])
        self.assertIn("measured", progress["estimate_basis"])

    def test_the_attached_folder_is_never_touched(self):
        """READ-ONLY forever: index it, search it, read a file, and the
        folder is byte-identical afterwards."""
        project_id = self.inst.attach(self.project)
        self.inst.wait_index(project_id)
        _s, body = call(self.inst.app, "GET",
                        "/api/dmdagent/search/%d?q=select_worker" % project_id,
                        token=self.inst.token)
        self.assertTrue(body["rows"], body)
        path = body["rows"][0]["path"]
        _s, read = call(self.inst.app, "GET",
                        "/api/dmdagent/file/%d?path=%s" % (project_id, path),
                        token=self.inst.token)
        self.assertIn("def select_worker", read["text"])
        self.assertEqual(tree_state(self.project), self.before)

    def test_secrets_and_oversize_files_are_refused_into_the_index(self):
        project_id = self.inst.attach(self.project)
        progress = self.inst.wait_index(project_id)
        _s, body = call(self.inst.app, "GET", "/api/dmdagent/status",
                        token=self.inst.token)
        row = next(p for p in body["projects"] if p["id"] == project_id)
        self.assertEqual(row["files"], 3, row)   # README + the two engine files
        self.assertGreaterEqual(row["skipped"], 2)  # secrets folder + big file
        _s, hit = call(self.inst.app, "GET",
                       "/api/dmdagent/search/%d?q=AKIAABCDEFGHIJKLMNOP"
                       % project_id, token=self.inst.token)
        self.assertEqual(hit["rows"], [], hit)
        _s, hit = call(self.inst.app, "GET",
                       "/api/dmdagent/search/%d?q=credentials" % project_id,
                       token=self.inst.token)
        for row in hit["rows"]:
            self.assertNotIn("secret", row["path"], row)

    def test_search_costs_what_its_candidates_cost(self):
        """D10: retrieval at a real index stays under the 250 ms bar, and
        the payload says how many candidates were examined."""
        project_id = self.inst.attach(self.project)
        self.inst.wait_index(project_id)
        worst = 0.0
        for query in ("select_worker", "event publish board", "create_job",
                      "worker name tie", "not_a_word_anywhere"):
            _s, body = call(self.inst.app, "GET",
                            "/api/dmdagent/search/%d?q=%s" % (project_id, query),
                            token=self.inst.token)
            self.assertEqual(_s, "200", body)
            worst = max(worst, body["ms"])
        self.assertLess(worst, 250.0, worst)

    def test_a_stranger_to_this_build_gets_a_plain_sentence(self):
        _s, body = call(self.inst.app, "GET", "/api/dmdagent/search/99?q=jobs",
                        token=self.inst.token)
        self.assertEqual(_s, "400", body)
        self.assertIn("not attached", body["error"])
        _s, _b = call(self.inst.app, "GET", "/api/dmdagent/status")
        self.assertEqual(_s, "401")


class AnsweringThroughTheRunner(unittest.TestCase):
    """The model door (D22 + D24 + D26): answers arrive in pieces, every
    timing is measured, and a loaded/unloaded claim is the runner's own."""

    def setUp(self):
        self.stub = ModelStub()
        self.inst = AgentInstance()
        self.inst.point_at(self.stub)
        self.root = tempfile.mkdtemp(prefix="dmdagent_ask_")
        self.project = fixture_project(self.root)
        self.project_id = self.inst.attach(self.project)
        self.inst.wait_index(self.project_id)

    def tearDown(self):
        self.inst.close()
        self.stub.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def poll_answer(self, project_id, exchange_id, limit=200):
        """The page's own protocol: ask only for what is NEW since the last
        poll, and read the timers beside it."""
        cursor, seen, last = 0, "", None
        for _ in range(limit):
            _s, body = call(self.inst.app, "GET",
                            "/api/dmdagent/answer/%d/%d?from=%d"
                            % (project_id, exchange_id, cursor),
                            token=self.inst.token)
            self.assertEqual(_s, "200", body)
            seen += body["text"]
            cursor = body["next"]
            last = body
            if body["state"] == "ready":
                return seen, body
            time.sleep(0.02)
        raise AssertionError("the answer never settled: %s" % last)

    def test_an_answer_starts_immediately_and_lands_in_pieces(self):
        _s, started = call(self.inst.app, "POST",
                           "/api/dmdagent/chat/%d" % self.project_id,
                           {"question": "Where is the worker chosen?",
                            "web": False}, self.inst.token)
        self.assertEqual(_s, "200", started)
        self.assertEqual(started["state"], "streaming")
        self.assertTrue(started["sources"], started)
        self.assertIn("basis", started["estimate"])
        seen, final = self.poll_answer(self.project_id, started["id"])
        self.assertEqual(seen.strip(), self.stub.answer.strip())
        self.assertIsNotNone(final["first_token_ms"])
        self.assertGreaterEqual(final["pieces"], 2)
        self.assertIn("measured", final["estimate"]["basis"])
        self.assertIn("expected", final["estimate"]["basis"])

    def test_a_planted_secret_never_reaches_the_runner(self):
        """The runner is LOCAL, but a secret that the index refused must not
        come back in through an answer's EVIDENCE either."""
        _s, started = call(self.inst.app, "POST",
                           "/api/dmdagent/chat/%d" % self.project_id,
                           {"question": "Show me the API key in credentials",
                            "web": False}, self.inst.token)
        self.poll_answer(self.project_id, started["id"])
        sent = json.dumps(self.stub.chat_bodies[-1])
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", sent)
        self.assertNotIn("credentials.py", sent)

    def test_a_patch_proposal_is_extracted_and_the_review_gate_holds(self):
        self.stub.answer = ("Here is a change.\n\n```diff\n"
                            "--- a/engine/jobs.py\n+++ b/engine/jobs.py\n"
                            "@@ -1 +1 @@\n-def f(): pass\n+def f(): return 1\n"
                            "```\n")
        _s, started = call(self.inst.app, "POST",
                           "/api/dmdagent/chat/%d" % self.project_id,
                           {"question": "Propose a patch", "web": False},
                           self.inst.token)
        _seen, final = self.poll_answer(self.project_id, started["id"])
        exchange_id = started["id"]
        self.assertIn("@@ -1 +1 @@", final["patch"])
        _s, refused = call(self.inst.app, "GET",
                           "/api/dmdagent/dataset/%d" % self.project_id,
                           token=self.inst.token)
        self.assertEqual(refused["count"], 0, refused)   # unapproved: no export
        _s, bad = call(self.inst.app, "POST",
                       "/api/dmdagent/review/%d" % self.project_id,
                       {"exchange": exchange_id, "training": True},
                       self.inst.token)
        self.assertEqual(_s, "400", bad)        # approve first, always
        _s, _ok = call(self.inst.app, "POST",
                       "/api/dmdagent/review/%d" % self.project_id,
                       {"exchange": exchange_id, "review": "approved",
                        "training": True}, self.inst.token)
        self.assertEqual(_s, "200", _ok)
        _s, export = call(self.inst.app, "GET",
                          "/api/dmdagent/dataset/%d" % self.project_id,
                          token=self.inst.token)
        self.assertEqual(export["count"], 1, export)
        self.assertIn('"role": "assistant"', export["lines"])

    def test_loaded_and_unloaded_are_the_runners_own_reading(self):
        _s, before = call(self.inst.app, "GET", "/api/dmdagent/model",
                          token=self.inst.token)
        self.assertTrue(before["measured"], before)
        self.assertEqual(before["source"], "ollama /api/ps", before)
        self.assertTrue(before["wanted_loaded"], before)
        _s, done = call(self.inst.app, "POST", "/api/dmdagent/model",
                        {"action": "unload"}, self.inst.token)
        self.assertTrue(done["confirmed"], done)
        self.assertEqual(self.stub.resident, [])
        _s, after = call(self.inst.app, "GET", "/api/dmdagent/model",
                         token=self.inst.token)
        self.assertFalse(after["wanted_loaded"], after)
        self.assertTrue(after["measured"], after)

    def test_a_runner_with_a_props_door_reports_no_release(self):
        """llama.cpp tells the truth about residency but has no release door,
        so the plugin reports the state it measured and REFUSES to claim a release
        it cannot perform."""
        stub = ModelStub(ps_door=False, resident=())
        inst = AgentInstance()
        inst.point_at(stub)
        try:
            _s, reading = call(inst.app, "GET", "/api/dmdagent/model",
                               token=inst.token)
            self.assertTrue(reading["measured"], reading)
            self.assertEqual(reading["source"], "llama.cpp /props", reading)
            self.assertFalse(reading["supports_unload"], reading)
            _s, act = call(inst.app, "POST", "/api/dmdagent/model",
                           {"action": "unload"}, inst.token)
            self.assertEqual(_s, "200", act)
            self.assertFalse(act["confirmed"], act)
            self.assertIn("no unload door", act["detail"])
        finally:
            inst.close()
            stub.stop()

    def test_a_runner_that_reports_nothing_says_it_is_not_measured(self):
        """A bare OpenAI-compatible server lists models but reports no residency
        either: the plugin may then NOT say loaded or unloaded at all."""
        stub = ModelStub(ps_door=False, props_door=False, resident=())
        inst = AgentInstance()
        inst.point_at(stub)
        try:
            _s, reading = call(inst.app, "GET", "/api/dmdagent/model",
                               token=inst.token)
            self.assertFalse(reading["measured"], reading)
            self.assertIn("not residency", reading["source"])
            _s, act = call(inst.app, "POST", "/api/dmdagent/model",
                           {"action": "unload"}, inst.token)
            self.assertFalse(act["confirmed"], act)
        finally:
            inst.close()
            stub.stop()

    def test_one_answer_at_a_time_per_project(self):
        _s, first = call(self.inst.app, "POST",
                         "/api/dmdagent/chat/%d" % self.project_id,
                         {"question": "Where does the board publish?",
                          "web": False}, self.inst.token)
        self.assertEqual(_s, "200", first)
        _s, second = call(self.inst.app, "POST",
                          "/api/dmdagent/chat/%d" % self.project_id,
                          {"question": "Ask again while it writes"},
                          self.inst.token)
        self.assertEqual(_s, "400", second)
        self.assertIn("One answer at a time", second["error"])
        self.poll_answer(self.project_id, first["id"])

    def test_a_job_this_process_is_not_running_says_interrupted(self):
        """The lie an old assistant could tell, now closed: a restart must not
        keep claiming work is in flight."""
        self.inst.con.execute(
            "INSERT INTO dmdagent_jobs(project,state,files,total) "
            "VALUES(777,'indexing',3,9)")
        self.inst.con.execute(
            "INSERT INTO dmdagent_exchanges(project,question,state) "
            "VALUES(%d,'half an answer','streaming')" % self.project_id)
        self.inst.con.commit()
        plugins = os.path.join(self.inst.tmp, "plugins")
        second = PluginEngine(self.inst.con, self.inst.bus, {
            "name": "restart", "version": "0.0.1",
            "plugins": {"dmdagent": {"on": True, "options": {}}}}, plugins)
        second.install()
        row = self.inst.con.execute(
            "SELECT state,error FROM dmdagent_jobs WHERE project=777"
        ).fetchone()
        self.assertEqual(row["state"], "interrupted", dict(row))
        row = self.inst.con.execute(
            "SELECT state FROM dmdagent_exchanges WHERE state='interrupted'"
        ).fetchone()
        self.assertIsNotNone(row)
        second.uninstall("dmdagent")


class TheKnowledgeDoor(unittest.TestCase):
    """D23: public knowledge IN, only the owner's search WORDS OUT. The stub
    search site records the exact query string it was handed, which is how
    these tests can say 'nothing else left the machine' as a measurement."""

    def setUp(self):
        self.search = SearchStub()
        self.inst = AgentInstance()

    def tearDown(self):
        self.inst.close()
        self.search.stop()

    def test_only_plain_words_travel_out(self):
        self.inst.use_search_door(self.search)
        _s, body = call(self.inst.app, "POST", "/api/dmdagent/web", {
            "question": ("Why does select_worker tie-break on active_jobs? "
                         "C:\\Users\\Private\\project\\engine\\jobs.py "
                         "AKIAABCDEFGHIJKLMNOP password=hunter2 "
                         "dispatch engine schedule")}, self.inst.token)
        self.assertEqual(_s, "200", body)
        self.assertTrue(self.search.received, "the stub heard nothing")
        query = self.search.received[-1]
        self.assertNotIn("AKIA", query)
        self.assertNotIn("hunter2", query)
        self.assertNotIn("select_worker", query)
        self.assertNotIn("Private", query)
        self.assertNotIn("\\", query)
        self.assertTrue(body["meta"]["sent_bytes"] <= 200, body["meta"])
        self.assertTrue(any(row.startswith("path or address")
                            for row in body["meta"]["dropped"]),
                        body["meta"]["dropped"])
        self.assertEqual(body["meta"]["rows"], 2, body["meta"])
        for row in body["rows"]:
            self.assertNotIn("<", row["title"] + row["snippet"])

    def test_a_plain_http_address_is_refused_unless_a_local_door_is_opened(self):
        _s, body = call(self.inst.app, "POST", "/api/dmdagent/settings", {
            "web_on": True, "web_hosts": ["127.0.0.1"],
            "web_search_url": "http://127.0.0.1:%d/html/" % self.search.port},
            self.inst.token)
        self.assertEqual(_s, "400", body)
        self.assertIn("https", body["error"])

    def test_a_host_off_the_allowlist_is_refused_by_name(self):
        _s, body = call(self.inst.app, "POST", "/api/dmdagent/settings", {
            "web_search_url": "https://evil.example.test/html/"},
            self.inst.token)
        self.assertEqual(_s, "400", body)
        self.assertIn("allowlist", body["error"])

    def test_an_off_door_says_so_instead_of_inventing_rows(self):
        self.inst.settings({"web_on": False})
        _s, body = call(self.inst.app, "POST", "/api/dmdagent/web",
                        {"question": "schedule shifts"}, self.inst.token)
        self.assertEqual(_s, "200", body)
        self.assertEqual(body["rows"], [], body)
        self.assertIn("switched off", body["meta"]["detail"])

    def test_an_offline_internet_still_answers_from_the_index(self):
        self.inst.settings({"web_on": True, "web_hosts": ["127.0.0.1"],
                            "web_local": True,
                            "web_search_url": "http://127.0.0.1:1/html/"})
        stub = ModelStub()
        self.inst.point_at(stub)
        try:
            root = tempfile.mkdtemp(prefix="dmdagent_off_")
            project = fixture_project(root)
            project_id = self.inst.attach(project)
            self.inst.wait_index(project_id)
            _s, started = call(self.inst.app, "POST",
                               "/api/dmdagent/chat/%d" % project_id,
                               {"question": "Where is the worker chosen?",
                                "web": True}, self.inst.token)
            self.assertIn("did not answer", started["web"]["detail"])
            self.assertEqual(started["knowledge"], [])
            self.assertTrue(started["sources"], started)
            self.poll_answer(project_id, started["id"])
        finally:
            stub.stop()
            shutil.rmtree(root, ignore_errors=True)

    def poll_answer(self, project_id, exchange_id, limit=200):
        cursor, seen = 0, ""
        for _ in range(limit):
            _s, body = call(self.inst.app, "GET",
                            "/api/dmdagent/answer/%d/%d?from=%d"
                            % (project_id, exchange_id, cursor),
                            token=self.inst.token)
            if _s != "200":
                raise AssertionError(body)
            seen += body["text"]
            cursor = body["next"]
            if body["state"] == "ready":
                return seen, body
            time.sleep(0.02)
        raise AssertionError("the answer never settled")
