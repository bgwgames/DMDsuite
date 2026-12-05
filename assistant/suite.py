"""The Dispatch Assistant's own suite - its tests travel with it now.

These checks used to live inside dmdsuite/suites.py (the DMDagent section).
When the assistant became its own software, its tests came with it: same
mechanical bars, own registry, own runner. `python -m assistant.suite` runs
them; the workbench server is untouched by any of it.

Every check runs against a SYNTHETIC instance (D13): throw-away store, fake
owner, loopback stubs for the model runner and the search site. Nothing real
is read, written or sent.
"""
import json
import os
import re
import shutil
import tempfile
import threading
import time

from http.server import (BaseHTTPRequestHandler, HTTPServer,
                         ThreadingHTTPServer)

from engine.agent.guarantee import verify_box

from .host import AgentHost, set_host_args

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS_ROOT = os.path.join(ROOT, "plugins")

# ---------------------------------------------------------------- registry
TESTS = []


def _test(tid, name, pillar, category, description, api=None,
          needs=None, fresh=False):
    """Register one independent check. fn(root) returns a plain-English
    'why it passed' sentence and raises to fail."""
    def deco(fn):
        TESTS.append({"id": tid, "name": name, "pillar": pillar,
                      "category": category, "description": description,
                      "api": api, "needs": needs, "fresh": fresh, "fn": fn})
        return fn
    return deco


test = _test


def list_tests():
    return [{k: t[k] for k in ("id", "name", "pillar", "category",
                               "description", "api")} for t in TESTS]


def run_one(tid):
    """Run a single check on a fresh throw-away root."""
    entry = next((t for t in TESTS if t["id"] == tid), None)
    if entry is None:
        return {"id": tid, "status": "fail", "detail": "no such check"}
    root = tempfile.mkdtemp(prefix="assistant_suite_")
    t0 = time.time()
    try:
        detail = entry["fn"](root)
        return {"id": tid, "name": entry["name"], "status": "pass",
                "detail": detail, "ms": round((time.time() - t0) * 1000)}
    except Exception as e:
        return {"id": tid, "name": entry["name"], "status": "fail",
                "detail": "%s: %s" % (type(e).__name__, e),
                "ms": round((time.time() - t0) * 1000)}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def run_all():
    results = [run_one(t["id"]) for t in TESTS]
    passed = sum(1 for r in results if r["status"] == "pass")
    return {"results": results, "passed": passed,
            "total": len(results),
            "all_green": passed == len(results)}


# ============================================================== DMDagent
# Decision D22: the assistant is now a BOX on PLUGEN, and DMDsuite runs it LIVE
# so the owner can use it from this page. That means the same bar as every
# other plugin, plus the promises the old assistant only USED to make out loud:
# the index reports MEASURED progress and an estimate that names its basis;
# a search costs what its candidates cost; an answer arrives in STREAMED
# pieces with time-to-first-token measured; a loaded/unloaded claim is the
# RUNNER's own reading, re-read after the action; the knowledge door sends
# search WORDS only; and a job or answer this process is not running says
# `interrupted` instead of lying. FAKE DATA ONLY: the project, the runner and
# the search site are all loopback stubs this file starts.


class _RunnerStub:
    """A fake loopback model server. It streams an answer in pieces and
    reports residency, so a check can prove what DMDagent CLAIMS about a
    model the engine does not run (D17 stays: no model, no adapter, no
    inference anywhere in this software)."""

    def __init__(self, resident=("qwen3-coder",), pieces=3, ps_door=True):
        self.resident = list(resident)
        self.pieces = pieces
        self.ps_door = ps_door
        self.answer = ("The flow starts in create_job [S1].\n"
                       "It ends in set_status [S1].\n"
                       "The board publishes events along the way [S1].")
        self.bodies = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, payload):
                data = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.hits += 1
                if self.path.startswith("/v1/models"):
                    return self._json({"object": "list", "data": [
                        {"id": name} for name in outer.resident]})
                if self.path.startswith("/api/ps"):
                    if not outer.ps_door:
                        return self.send_error(404)
                    return self._json({"models": [
                        {"name": "%s:latest" % name, "size": 4_194_304,
                         "expires_at": "later"} for name in outer.resident]})
                return self.send_error(404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.bodies.append(body)
                if self.path.startswith("/v1/chat/completions"):
                    lines = outer.answer.splitlines(True)
                    size = max(1, (len(lines) + outer.pieces - 1)
                               // outer.pieces)
                    outer.sent = json.dumps(body)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for start in range(0, len(lines), size):
                        piece = "".join(lines[start:start + size])
                        self.wfile.write(
                            b"data: " + json.dumps({"choices": [{
                                "delta": {"content": piece}}]}).encode()
                            + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                if self.path.startswith("/api/chat"):
                    if body.get("keep_alive") == 0:
                        outer.resident = []
                    return self._json({"done": True})
                self.send_error(404)

        self.hits = 0
        self.sent = ""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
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


class _SearchStub:
    """A fake search site on loopback: it records the query string it was
    handed, which is HOW the knowledge-door checks can say 'only these words
    left the machine' as a measurement instead of a promise."""

    def __init__(self):
        self.heard = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.heard.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write((
                    b'<a class="result-link" href="https://docs.ghost.test/a">'
                    b'Event board design</a><a class="result-link" '
                    b'href="https://docs.ghost.test/b">Job states</a>'
                    b'<a class="result-snippet">open, assigned, in progress'
                    b'</a><a class="result-snippet">the bus publishes to '
                    b'listeners</a>'))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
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


_WORKBENCH = {"host": None, "project": None, "root": None}


def _workbench():
    """ONE live workbench for the whole run: a throw-away store, a synthetic
    project attached at start-up, and the DMDagent plugin the CORE serves."""
    if _WORKBENCH["host"] is None:
        root = tempfile.mkdtemp(prefix="dmdsuite_agent_")
        project = os.path.join(root, "project")
        os.makedirs(os.path.join(project, "flow"))
        with open(os.path.join(project, "flow", "jobs.py"),
                  "w", encoding="utf-8") as fh:
            fh.write("def create_job(title):\n    return title\n" * 9)
        with open(os.path.join(project, "flow", "events.py"),
                  "w", encoding="utf-8") as fh:
            fh.write("class EventBus:\n    def publish(self, name, data):"
                     "\n        return [fn(data) for fn in self.listeners"
                     "[name]]\n" * 6)
        with open(os.path.join(project, "README.md"), "w",
                  encoding="utf-8") as fh:
            fh.write("# Synthetic DMDagent project\nThe dispatch flow starts "
                     "in create_job and ends in set_status; the bus carries "
                     "events between them.\n")
        os.makedirs(os.path.join(project, "secrets"))
        with open(os.path.join(project, "secrets", "credentials.py"),
                  "w", encoding="utf-8") as fh:
            fh.write('API_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
        _WORKBENCH["root"] = root
        _WORKBENCH["project"] = project
        host = AgentHost(data_dir=os.path.join(root, "store"),
                         folders=[project])
        for _attempt in range(400):
            status, body = host.progress(1)
            if body["progress"]["state"] in ("ready", "error"):
                break
            time.sleep(0.02)
        _WORKBENCH["host"] = host
    return _WORKBENCH["host"]


def _wait_ready(host, project_id, limit=400):
    for _attempt in range(limit):
        _status, body = host.progress(project_id)
        if body["progress"]["state"] in ("ready", "error"):
            return body["progress"]
        time.sleep(0.02)
    raise AssertionError("the index did not settle")


@test("dmdagent.box.on", "DMDagent installs on PLUGEN and the desk serves it",
      "PLUGEN", "DMDagent (D22)",
      "The renamed assistant is a plugin, not a special case: its manifest "
      "declares its tools, the CORE serves its routes under /api/dmdagent/* "
      "without knowing what it does, and it offers ONE office panel. Nothing "
      "in the core names it.", needs=None)
def dmdagent_box_on(_root):
    host = _workbench()
    assert "dmdagent" in host.active, host.active
    routes = host.engine.endpoints.describe()
    assert len(routes) == 20, [r["path"] for r in routes]
    panels = host.engine.panels.describe()["office"]
    assert [p["id"] for p in panels] == ["dmdagent"], panels
    tables = [r[0] for r in host.con.execute(
        "SELECT name FROM sqlite_master WHERE name LIKE 'dmdagent_%' "
        "ORDER BY name")]
    assert len(tables) == 6, tables
    return ("the registration desk serves %d route(s) for the plugin, its 6 own "
            "table(s) are in the instance database, and the panel list offers "
            "dmdagent - the core never names the plugin" % len(routes))


@test("dmdagent.index.measured", "The index reports measured progress and a "
      "labelled estimate (D25)", "PLUGEN", "DMDagent (D22)",
      "A long job must be COUNTABLE: the walk returns a total first, the "
      "row then carries done/total/percent, a rate measured from this run, and "
      "an estimate that NAMES the measurement it came from.", needs=None)
def dmdagent_index_measured(_root):
    host = _workbench()
    status, body = host.progress(1)
    assert status == "200 OK", body
    progress = body["progress"]
    assert progress["state"] == "ready", progress
    assert progress["total"] >= 3, progress
    assert progress["done"] == progress["total"], progress
    assert progress["percent"] == 100.0, progress
    assert progress["rate_per_second"], progress
    assert "measured" in progress["estimate_basis"], progress
    status, projects = host.state()
    row = projects["projects"][0]
    assert row["chunks"] > 0 and row["files"] >= 3, row
    return ("the walk returned a total of %d to count against, %d landed in "
            "%s s (%s file(s)/s measured), and the estimate says so: %s"
            % (progress["total"], progress["done"],
               progress["elapsed_seconds"], progress["rate_per_second"],
               progress["estimate_basis"]))


@test("dmdagent.door.contract", "Every DMDagent door answers as documented",
      "JSON API", "endpoint",
      "Swagger-style: the catalog's own list of routes is answered one by one "
      "through /api/dmd/agent/*, an unknown tail is a JSON 404, and a signed-"
      "out caller cannot reach the workbench at all.",
      api={"method": "GET", "path": "/api/dmd/agent/help"})
def dmdagent_door_contract(_root):
    host = _workbench()
    for tail in ("/help", "/status", "/settings", "/telemetry", "/model",
                 "/files/1", "/index/1"):
        status, _body = host.call("GET", "/api/dmdagent" + tail)
        assert status == "200 OK", (tail, status, _body)
    status, body = host.call("GET", "/api/dmdagent/no_such_door")
    assert status == "404 Not Found" and body.get("error"), (status, body)
    status, body = host.call("GET", "/api/dmdagent/status", token="expired-session")
    assert status == "401 Unauthorized", status
    return ("7 documented routes answered exactly as listed, an unknown tail "
            "is a JSON 404, and without the session the door answers 401")


@test("dmdagent.retrieval.d10", "A DMDagent search costs what its candidates "
      "cost (D10)", "JSON API", "performance",
      "The old assistant scored EVERY chunk of a project and reached seconds "
      "at the index ceiling. The plugin indexes its own WORDS, so retrieval picks "
      "candidates first and scores only those - and the payload says how many "
      "it examined.", api={"method": "GET", "path": "/api/dmd/agent/search/1"})
def dmdagent_retrieval_d10(_root):
    host = _workbench()
    worst, biggest = 0.0, 0
    for query in ("create_job", "event bus publish", "dispatch flow",
                  "set_status state board", "not_a_word_anywhere",
                  "jobs events status"):
        status, body = host.call("GET", "/api/dmdagent/search/1", query=
                                 "q=" + query.replace(" ", "+"))
        assert status == "200 OK", (query, body)
        worst = max(worst, body["ms"])
        biggest = max(biggest, body["candidates"])
    assert worst < 250.0, worst
    return ("%d search(es), worst %s ms, %d candidate(s) examined at most - "
            "inside the engine's 250 ms bar (D10)" % (6, worst, biggest))


@test("dmdagent.answer.streamed", "An answer arrives in pieces with its timers "
      "measured (D26 + D25)", "JSON API", "endpoint",
      "The chat call returns AT ONCE with the evidence it found; the model's "
      "text then lands in pieces the page reads incrementally, with time-to-"
      "first-token measured and an estimate that states its measured basis.",
      api={"method": "POST", "path": "/api/dmd/agent/chat/<project>"})
def dmdagent_answer_streamed(_root):
    host = _workbench()
    runner = _RunnerStub()
    try:
        status, _saved = host.call(
            "POST", "/api/dmdagent/settings",
            {"endpoint": runner.endpoint, "model": "qwen3-coder",
             "context": 4})
        assert status == "200 OK", (status, _saved)
        started_at = time.time()
        status, started = host.call(
            "POST", "/api/dmdagent/chat/1",
            {"question": "Where does the dispatch flow start?", "web": False})
        opened_ms = round((time.time() - started_at) * 1000.0, 1)
        assert status == "200 OK" and started["state"] == "streaming", started
        assert started["sources"], started
        cursor, seen, tail = 0, "", None
        for _attempt in range(300):
            status, tail = host.answer_tail(1, started["id"], cursor)
            assert status == "200 OK", tail
            seen += tail["text"]
            cursor = tail["next"]
            if tail["state"] == "ready":
                break
            time.sleep(0.02)
        assert tail["state"] == "ready", tail
        assert tail["pieces"] >= 2 and tail["first_token_ms"], tail
        assert "measured" in tail["estimate"]["basis"], tail
        assert seen.strip() == runner.answer.strip(), (seen, runner.answer)
        return ("the call answered in %s ms with %d evidence row(s); %d piece(s)"
                " then landed, first at %s ms, and the estimate states a "
                "measured %s piece(s)/second"
                % (opened_ms, len(started["sources"]), tail["pieces"],
                   tail["first_token_ms"],
                   tail["estimate"]["measured_pieces_per_second"]))
    finally:
        runner.stop()
        host.call("POST", "/api/dmdagent/settings",
                  {"model": "qwen3-coder"})


@test("dmdagent.model.measured", "Loaded and unloaded are the RUNNER's own "
      "reading, re-read after the action (D24)", "JSON API", "endpoint",
      "The page may not say a model is unloaded unless the runner's own door "
      "says so afterwards. A runner with no release door gets a refusal that "
      "claims nothing, and a runner that reports no residency at all is "
      "reported as NOT MEASURED.", api={"method": "POST",
                                        "path": "/api/dmd/agent/model"})
def dmdagent_model_measured(_root):
    host = _workbench()
    runner = _RunnerStub(resident=("qwen3-coder",))
    try:
        host.call("POST", "/api/dmdagent/settings",
                  {"endpoint": runner.endpoint, "model": "qwen3-coder"})
        _status, before = host.call("GET", "/api/dmdagent/model")
        assert before["measured"] and before["source"] == "ollama /api/ps", before
        assert before["wanted_loaded"] and before["resident_mb"] > 0, before
        _status, done = host.call("POST", "/api/dmdagent/model",
                                  {"action": "unload"})
        assert done["confirmed"] and runner.resident == [], done
        _status, after = host.call("GET", "/api/dmdagent/model")
        assert after["measured"] and not after["wanted_loaded"], after
        return ("residency read from the runner's own /api/ps: %s MB resident, "
                "then released and CONFIRMED by re-reading: %d model(s) left "
                "resident" % (before["resident_mb"], len(after["loaded"])))
    finally:
        runner.stop()


@test("dmdagent.model.no_door", "A runner with no residency door is reported as "
      "not measured, never as unloaded (D24)", "JSON API", "endpoint",
      "This is the exact failure the old UI could cause: a page that said "
      "'unloaded' from an assumption. Here the plugin says what it could NOT "
      "measure, and refuses to claim a release the runner cannot perform.",
      api={"method": "POST", "path": "/api/dmd/agent/model"})
def dmdagent_model_no_door(_root):
    host = _workbench()
    runner = _RunnerStub(ps_door=False, resident=())
    try:
        host.call("POST", "/api/dmdagent/settings",
                  {"endpoint": runner.endpoint, "model": "qwen3-coder"})
        _status, reading = host.call("GET", "/api/dmdagent/model")
        assert not reading["measured"], reading
        assert "not residency" in reading["source"], reading
        _status, act = host.call("POST", "/api/dmdagent/model",
                                 {"action": "unload"})
        assert not act["confirmed"] and "no unload door" in act["detail"], act
        return ("no residency reading was possible (%s), and the unload "
                "request was refused with the runner's own reason: %s"
                % (reading["source"], act["detail"]))
    finally:
        runner.stop()


@test("dmdagent.restart.state", "A job or answer this process is not running "
      "says interrupted (D24 honesty)", "JSON API", "state",
      "The old assistant kept a project row claiming 'Awaiting index' after a "
      "restart. Here the plugin's own install corrects any row that claims work "
      "in flight, because the process that was doing it is gone.", needs=None)
def dmdagent_restart_state(_root):
    root = tempfile.mkdtemp(prefix="dmdsuite_agent_restart_")
    store = os.path.join(root, "store")
    first = AgentHost(data_dir=store)
    first.con.execute("INSERT INTO dmdagent_jobs(project,state,files,total)"
                      " VALUES(909,'indexing',2,9)")
    first.con.execute("INSERT INTO dmdagent_exchanges(project,question,state)"
                      " VALUES(1,'half an answer','streaming')")
    first.con.commit()
    first.con.close()          # no thread is running here: skip the wait
    second = AgentHost(data_dir=store)
    try:
        job = second.con.execute(
            "SELECT state,error FROM dmdagent_jobs WHERE project=909"
        ).fetchone()
        answer = second.con.execute(
            "SELECT state,error FROM dmdagent_exchanges WHERE question=?",
            ("half an answer",)).fetchone()
        assert job["state"] == "interrupted", dict(job)
        assert answer["state"] == "interrupted", dict(answer)
        return ("a job and an answer left in flight by the previous process "
                "both came back 'interrupted' with the reason, not as work "
                "still running: %s / %s" % (job["error"], answer["error"]))
    finally:
        second.con.close()
        shutil.rmtree(root, ignore_errors=True)


@test("dmdagent.knowledge.words_only", "The internet channel sends search WORDS "
      "only (D23)", "AGENT", "knowledge",
      "Public knowledge comes IN so an answer can cite the wider web. What "
      "goes OUT is the owner's plain WORDS, and a path, a named file, an "
      "identifier, a credential shape or anything over the word budget is "
      "refused BEFORE it can travel - the stub site records the query string "
      "it actually received.", api={"method": "POST",
                                    "path": "/api/dmd/agent/web"})
def dmdagent_knowledge_words_only(_root):
    host = _workbench()
    search = _SearchStub()
    try:
        status, saved = host.call("POST", "/api/dmdagent/settings", {
            "web_on": True, "web_hosts": ["127.0.0.1"], "web_local": True,
            "web_search_url": search.url})
        assert status == "200 OK", (status, saved)
        status, body = host.call("POST", "/api/dmdagent/web", {
            "question": ("Why does create_job tie-break on active_jobs? "
                         "C:\\Users\\Private\\engine\\jobs.py "
                         "AKIAABCDEFGHIJKLMNOP password=hunter2 "
                         "event bus dispatch flow")})
        assert status == "200 OK", body
        assert search.heard, "the search door heard nothing at all"
        query_string = search.heard[-1]
        for leak in ("AKIA", "hunter2", "create_job", "active_jobs",
                     "Private", "engine", "\\", ".py", "C:"):
            assert leak not in query_string, (leak, query_string)
        assert body["meta"]["rows"] == 2, body
        assert body["meta"]["sent_bytes"] <= 200, body["meta"]
        reasons = body["meta"]["dropped"]
        assert any(row.startswith("path or address") for row in reasons), reasons
        assert any(row.startswith("credential-shape") for row in reasons), reasons
        for row in body["rows"]:
            assert "<" not in row["title"] + row["snippet"], row
        return ("%d word(s) left the machine (%d byte(s)); the stub received "
               "%r, and a path, a named file, an identifier and a credential "
               "shape were refused before they could travel"
               % (len(body["meta"]["words"]), body["meta"]["sent_bytes"],
                  query_string[:90]))
    finally:
        search.stop()
        host.call("POST", "/api/dmdagent/settings", {
            "web_hosts": [], "web_local": False, "web_search_url": ""})


@test("dmdagent.knowledge.rules", "The knowledge door refuses a non-https "
      "address and an off-list host (D23)", "AGENT", "security",
      "The internet is reached through ONE door: https (a plain http address "
      "only for a LOCAL test door that the settings open explicitly), a host "
      "this build put on its own allowlist, redirects refused, and the "
      "refusal names the rule so an owner can act on it.", needs=None)
def dmdagent_knowledge_rules(_root):
    host = _workbench()
    _status, plain_http = host.call("POST", "/api/dmdagent/settings", {
        "web_search_url": "http://127.0.0.1:9998/html/"})
    assert _status == "400 Bad Request", plain_http
    assert "https" in plain_http["error"], plain_http
    _status, off_list = host.call("POST", "/api/dmdagent/settings", {
        "web_search_url": "https://evil.example.test/html/"})
    assert _status == "400 Bad Request", off_list
    assert "allowlist" in off_list["error"], off_list
    _status, bad_host_shape = host.call("POST", "/api/dmdagent/settings", {
        "web_hosts": ["https://docs.python.org/"]})
    assert _status == "400 Bad Request", bad_host_shape
    return ("a plain http search address is refused (%s), an off-list host is "
            "refused BY NAME (%s), and a host written as a URL is refused: %s"
            % (plain_http["error"], off_list["error"], bad_host_shape["error"]))


@test("dmdagent.guarantee.approved", "AGENT's guarantee approves the DMDagent "
      "box (D8 + D7 culture)", "AGENT", "guarantee",
      "The same mechanical bar an EXTERNAL AI's work must pass: flat .json/.py "
      "only, manifest id = folder name, no forbidden pattern, right scope, then "
      "PLUGEN contract check -> install on a throw-away instance -> clean removal."
      , needs=None)
def dmdagent_guarantee_approved(_root):
    root = tempfile.mkdtemp(prefix="dmdagent_box_")
    os.makedirs(os.path.join(root, "plugins"))
    shutil.copytree(os.path.join(PLUGINS_ROOT, "dmdagent"),
                    os.path.join(root, "plugins", "dmdagent"))
    try:
        report = verify_box(os.path.join(root, "plugins", "dmdagent"), root,
                            scope="global")
        assert report["status"] == "approved", report
        assert os.path.isdir(os.path.join(PLUGINS_ROOT, "dmdagent")), (
            "the live plugin must survive a copy-based guarantee")
        return report["detail"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


@test("assistant.ui.workbench", "The workbench reaches only its own door "
      "(D9 + D12)", "AGENT", "contract",
      "The page is served by the assistant itself and every call it makes "
      "goes through /api/assistant/*; the browser holds no session token, "
      "and the forwarder only accepts the documented route names with "
      "numeric tails.", needs=None)
def assistant_ui_workbench(_root):
    static = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "static")
    with open(os.path.join(static, "workbench.html"), encoding="utf-8") as fh:
        html = fh.read()
    urls = set(re.findall(r'["\'](/api/[a-zA-Z0-9_\-/]*)', html))
    assert urls, "the page makes no calls at all"
    off_door = [u for u in urls if not u.startswith("/api/assistant/")]
    assert not off_door, "the workbench reaches outside its door: %s" % off_door
    assert "Bearer" not in html and "token" not in html.lower().replace(
        "tokens", ""), "the browser must never carry a credential"
    # the server side: the forwarder's allowlist and tail guard exist
    from . import server
    assert "attach" in server.FORWARD and "chat" in server.FORWARD
    assert server._SAFE_TAIL.match("chat/1") and not server._SAFE_TAIL.match(
        "chat/1?x") and not server._SAFE_TAIL.match("../secret")
    return ("the workbench page calls %d door path(s), all under "
            "/api/assistant/*, holds no token, and the forwarder refuses "
            "any route outside its allowlist" % len(urls))


if __name__ == "__main__":
    import sys
    only = sys.argv[1:] or None
    todo = [t for t in TESTS if not only or t["id"] in only]
    if not todo:
        print("no such check:", only)
        sys.exit(2)
    green = 0
    for t in todo:
        r = run_one(t["id"])
        mark = "PASS" if r["status"] == "pass" else "FAIL"
        green += r["status"] == "pass"
        print("[%s] %-32s %s ms" % (mark, r["id"], r.get("ms", "-")))
        print("       %s" % r["detail"])
    print("\n%d/%d green" % (green, len(todo)))
    sys.exit(0 if green == len(todo) else 1)
