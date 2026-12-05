"""DMDsuite's live website host - the website plugin, running, in the dashboard.

The product website is a plugin like every other (plugins/website): its
content is DATA (site_default.json + saved edits in website_edits), served
through the core's own JSON door. To open it from the dashboard without the
client ever carrying a credential, DMDsuite keeps ONE lazy instance here -
its own database under %LOCALAPPDATA%\\DMDsuite\\site, its own dmd_site_owner
account - and mounts the plugin's door under /api/dmd/website/* (D9: one door).

The same three rules agent_host.py keeps: lazy start (the dashboard opens
fast), server-side token, and plain-English failures.
"""
import io
import json
import os
import threading

from engine.core import accounts, auth, db as core_db, perms, totp
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import PluginEngine

from .fake_data import FAKE_PASSWORD, fake_email, fake_username

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS_ROOT = os.path.join(ROOT, "plugins")
BOX = "website"
OWNER_NAME = "site_owner"


def store_dir(explicit=None):
    if explicit:
        return os.path.abspath(explicit)
    base = os.getenv("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "DMDsuite", "site")


class SiteHost:
    """One live instance: an owner account, the website plugin, and a call() that
    speaks the engine's own JSON door."""

    plugin = BOX

    def __init__(self, data_dir=None):
        self.data_dir = store_dir(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.database = os.path.join(self.data_dir, "site.db")
        self.con = core_db.connect(self.database)
        core_db.init(self.con)
        perms.seed(self.con)
        self.bus = EventBus()
        username = fake_username(OWNER_NAME)
        existing = accounts.get_user(self.con, username)
        if existing:
            self.owner_id = existing["id"]
        else:
            self.owner_id = accounts.create_user(
                self.con, username, "DMDsuite Owner", "owner",
                email=fake_email(OWNER_NAME), password=FAKE_PASSWORD)
        row = self.con.execute("SELECT totp_secret FROM users WHERE id=?",
                               (self.owner_id,)).fetchone()
        secret = row["totp_secret"]
        if not secret:
            secret, _codes = accounts.enroll_2fa(self.con, self.owner_id)
        self.token = auth.sign_in(self.con, self.bus, username,
                                  FAKE_PASSWORD, totp.totp_code(secret))
        self.engine = PluginEngine(self.con, self.bus, {
            "name": "website workbench (synthetic)", "version": "0.0.1",
            "plugins": {self.plugin: {"on": True, "options": {}}}},
            PLUGINS_ROOT)
        self.active = self.engine.install()
        self.app = make_app(self.con, self.bus, data_dir=self.data_dir,
                            plugin_routes=self.engine.endpoints,
                            plugin_panels=self.engine.panels)
        self._lock = threading.Lock()

    def call(self, method, path, body=None, query="", tokenless=False):
        payload = b"" if body is None else json.dumps(body).encode()
        environ = {"REQUEST_METHOD": method.upper(), "PATH_INFO": path,
                   "QUERY_STRING": query, "SERVER_NAME": "127.0.0.1",
                   "SERVER_PORT": "1", "wsgi.input": io.BytesIO(payload),
                   "CONTENT_LENGTH": str(len(payload)),
                   "wsgi.url_scheme": "http"}
        if not tokenless:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + self.token
        status = {"value": "500 Internal Server Error"}

        def start_response(line, headers=()):
            status["value"] = line

        with self._lock:
            raw = b"".join(self.app(environ, start_response))
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"error": "the door sent text that is not JSON"}
        return status["value"], parsed

    def close(self):
        self.con.close()


_host = {"instance": None, "error": None, "lock": threading.Lock()}
_args = {"data_dir": None}


def configure(data_dir=None):
    _args["data_dir"] = data_dir or None


def get_host(**kwargs):
    if _host["instance"] is not None:
        return _host["instance"]
    with _host["lock"]:
        if _host["instance"] is None:
            try:
                merged = dict(_args)
                merged.update(kwargs)
                _host["instance"] = SiteHost(**merged)
            except Exception as error:
                _host["error"] = "%s: %s" % (type(error).__name__, error)
        return _host["instance"]


def reset():
    with _host["lock"]:
        if _host["instance"] is not None:
            _host["instance"].close()
        _host["instance"] = None
        _host["error"] = None


def failed():
    return _host["error"]


def info():
    from . import suites
    entry = next((t for t in suites.list_tests()
                  if t["id"] == "website.box.on"), None)
    return {"box": BOX, "name": "Product Website",
            "why": "the website plugin, live on a throw-away engine instance: "
                   "the site is a JSON document, and the dashboard forwards "
                   "to the core's door so no credential reaches the client",
            "door": "/api/dmd/website/*  ->  the core's /api/website/*",
            "registered_checks": 0 if entry is None else 1}
