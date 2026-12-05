"""The Dispatch Assistant host: the dmdagent plugin, one synthetic instance.

This used to live inside DMDsuite (dmdsuite/agent_host.py). The owner pulled
the assistant OUT of the suite and made it its own software: its own package
(`assistant/`), its own dashboard on its own port (8110), its own store under
%LOCALAPPDATA%\\DMD\\dispatch-assistant. Nothing in dmdsuite imports this
module any more.

The host rules are unchanged and are the point of the whole exercise:

* The instance is SYNTHETIC (D13). It runs in a throw-away folder with a
  fake dmd_* owner account and a fake password. Nothing real is ever read,
  written or sent.
* The plugin box is installed through the SAME plugin engine every product
  uses - if it will not install here, it will not install for a customer.
* The workbench only ever talks to the instance through its JSON door
  (/api/dmdagent/*). The session token stays inside this process; the
  browser that opens the workbench page carries no credential at all.
* The agent reads folders READ-ONLY and talks only to a model server already
  on this machine (loopback). It never uploads code.
"""
import json
import os
import sqlite3
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine.core import db, mail                                   # noqa: E402
from engine.core.events import EventBus                            # noqa: E402
from engine.core.web import make_app                               # noqa: E402
from engine.plugins import PluginEngine                            # noqa: E402
from engine.plugins.contract import TOOLS                          # noqa: E402

# ---------------------------------------------------------------- fake data
# Synthetic identities only (D13). Self-contained on purpose: the assistant
# is its own software and must not import from dmdsuite to run.
FAKE_PASSWORD = "dmd-fake-password-987654321"


def fake_username(kind):
    return "dmd_%s" % kind


def fake_email(kind):
    return "%s@example.invalid" % fake_username(kind)


# ------------------------------------------------------------------- host
_host = None
_host_error = None
_host_lock = threading.Lock()
HOST_ARGS = {"data_dir": None, "folders": ()}


def set_host_args(data_dir=None, folders=()):
    """What the CLI decided; the host reads it when it first starts."""
    HOST_ARGS["data_dir"] = data_dir or None
    HOST_ARGS["folders"] = tuple(folders or ())


def store_dir(data_dir=None):
    """The assistant's OWN store - not DMDsuite's, not the engine's.

    The old build kept it under %LOCALAPPDATA%\\DMDsuite\\agent while the
    assistant lived inside the suite. It now has a folder of its own; an old
    store found at the old path is copied over once so nothing is lost.
    """
    base = data_dir or os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "DMD", "dispatch-assistant")
    os.makedirs(base, exist_ok=True)
    old_base = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "DMDsuite", "agent")
    old_db = os.path.join(old_base, "agent.db")
    new_db = os.path.join(base, "agent.db")
    if os.path.isfile(old_db) and not os.path.exists(new_db):
        import shutil
        os.makedirs(base, exist_ok=True)
        shutil.copy2(old_db, new_db)
        for extra in ("-wal", "-shm"):
            if os.path.isfile(old_db + extra):
                shutil.copy2(old_db + extra, new_db + extra)
    return base


def _product(folders, options):
    """A synthetic product whose only plugin is the DMDagent box."""
    return {"name": "Dispatch Assistant (synthetic)", "version": "0.0.1",
            "plugins": {"dmdagent": {"on": True, "options": options}},
            "owner": {"username": fake_username("owner"),
                      "password": FAKE_PASSWORD,
                      "email": fake_email("owner")},
            "folders": list(folders)}


class AgentHost:
    """One assistant instance: the dmdagent box installed on a synthetic
    engine. Built lazily on first use so opening the page costs what the
    page itself costs, and the model server is never touched until the owner
    actually asks for an answer."""

    def __init__(self, data_dir=None, folders=(), options=None):
        self.data_dir = store_dir(data_dir)
        self.folders = tuple(folders or ())
        self.options = options or {}
        self.log = []                      # last lines of the instance log
        self._lock = threading.Lock()
        self.con = db.connect(os.path.join(self.data_dir, "agent.db"))
        db.init(self.con)
        self._seed_owner()
        self.bus = EventBus()
        mailer = mail.make_mailer(self.con, self.data_dir)
        product = _product(self.folders, self.options)
        self.engine = PluginEngine(self.con, self.bus, product,
                                   os.path.join(ROOT, "plugins"),
                                   mailer=mailer)
        self.active = self.engine.install()
        if "dmdagent" not in self.active:
            raise RuntimeError("the dmdagent box refused to install: %r"
                               % (self.active,))
        self.app = make_app(self.con, self.bus, mailer,
                            data_dir=self.data_dir,
                            plugin_routes=self.engine.endpoints,
                            plugin_panels=self.engine.panels)
        self._attach_folders()

    # ------------------------------------------------------------ boot
    def _seed_owner(self):
        """The synthetic owner the workbench signs in as. Never a real
        identity: dmd_* account, fake password, .invalid email (D13).
        The owner ROLE holds everything (core perms.seed), including the
        dmdagent.* permissions the plugin declares for role=owner."""
        from engine.core import accounts
        if accounts.get_user(self.con, fake_username("owner")):
            return
        accounts.create_user(self.con, fake_username("owner"),
                             "DMD synthetic owner", "owner",
                             email=fake_email("owner"),
                             password=FAKE_PASSWORD)

    def _attach_folders(self):
        """Folders the CLI was told to index: attached once, read-only,
        through the plugin's own door with the owner's session."""
        if not self.folders:
            return
        token = self._login()
        for folder in self.folders:
            self.call("POST", "/api/dmdagent/attach",
                      {"folder": folder}, token=token)

    def _login(self):
        # "-" is the sign-in exception: call() only skips ITS OWN auto-login
        # for this exact marker, so signing in can never recurse.
        status, body = self.call("POST", "/api/auth/signin", {
            "username": fake_username("owner"),
            "password": FAKE_PASSWORD}, token="-")
        if status != "200 OK":
            raise RuntimeError("the synthetic owner could not sign in: %s"
                               % body.get("error"))
        return body["token"]

    # ------------------------------------------------------------- calls
    def call(self, method, path, body=None, query="", token=None):
        """One request to the instance's own JSON door. Returns
        (status, json-body). The token never leaves this process."""
        if token is None:
            token = self._login()
        if token == "-":
            token = ""   # the signin door answers its own 401 without one
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "QUERY_STRING": query, "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": "Bearer " + token,
            "wsgi.input": __import__("io").BytesIO(
                json.dumps(body or {}).encode()),
        }
        if body is not None:
            environ["CONTENT_LENGTH"] = str(
                len(json.dumps(body or {}).encode()))
        status_box = {}

        def start_response(status, headers):
            status_box["status"] = status
            status_box["headers"] = headers

        chunks = self.app(environ, start_response)
        raw = b"".join(chunks)
        try:
            payload = json.loads(raw.decode() or "{}")
        except ValueError:
            payload = {"raw": raw.decode(errors="replace")}
        self.log.append("%s %s -> %s" % (method, path, status_box.get("status")))
        del self.log[:-200]
        return status_box.get("status", "500 Internal Server Error"), payload

    def progress(self, project_id):
        """The indexing progress of one project, straight from the door."""
        status, body = self.call(
            "GET", "/api/dmdagent/index/progress",
            query="project=%s" % project_id)
        if status != "200 OK":
            body = {"progress": {"state": "unknown"}}
        return status, body

    def state(self):
        """Everything the workbench page needs in one honest answer."""
        status, body = self.call("GET", "/api/dmdagent/status")
        if status != "200 OK":
            return {"error": body.get("error", "status failed")}
        model = self.model_state()
        return {"projects": body.get("projects", []),
                "hosts": body.get("hosts", []),
                "model": model,
                "log": self.log[-12:]}

    def model_state(self):
        status, body = self.call("GET", "/api/dmdagent/model")
        return body if status == "200 OK" else {"error": body.get("error")}

    def answer_tail(self, project_id, exchange_id, after=0):
        """Streaming tail of one answer: only the pieces after `after`."""
        status, body = self.call(
            "GET", "/api/dmdagent/answer/%s/%s" % (project_id, exchange_id),
            query="after=%d" % after)
        return body if status == "200 OK" else {"error": body.get("error")}

    def close(self):
        try:
            self.con.close()
        except Exception:
            pass


def get_host(data_dir=None, folders=()):
    """The one host, built on first use. Thread-safe."""
    global _host, _host_error
    with _host_lock:
        if _host is not None:
            return _host
        if _host_error is not None:
            return None
        try:
            _host = AgentHost(data_dir=data_dir or HOST_ARGS["data_dir"],
                              folders=folders or HOST_ARGS["folders"])
        except Exception as e:                       # the page must survive
            _host_error = str(e)
            return None
        return _host


def reset():
    """Drop the host (tests, and the 'restart' the workbench offers)."""
    global _host, _host_error
    with _host_lock:
        if _host is not None:
            _host.close()
        _host = None
        _host_error = None


def failed():
    return _host_error


def store_dir_for_cli(data_dir=None):
    return store_dir(data_dir)


def info():
    """What the assistant IS, in one JSON answer - self-contained, no
    dmdsuite imports."""
    return {
        "name": "Dispatch Assistant",
        "tagline": "read-only code questions, answered by a local model",
        "version": "0.0.1",
        "box": {
            "id": "dmdagent",
            "installed": True,
            "permissions": ["dmdagent.view", "dmdagent.use",
                            "dmdagent.index", "dmdagent.review",
                            "dmdagent.web"],
            "tools": sorted(TOOLS),
        },
        "instance": {
            "kind": "synthetic (D13)",
            "store": store_dir(),
            "owner": fake_username("owner"),
            "folders": list(HOST_ARGS["folders"]),
        },
        "rules": [
            "the instance is throw-away: fake dmd_* account, fake password",
            "folders are read only - the agent never writes into them",
            "the model server must already be on this machine (loopback)",
            "nothing is uploaded: the web door only sends plain words",
            "the session token never leaves this process",
        ],
    }
