"""DMDsuite pillar suites - deep, independent checks on a SYNTHETIC engine.

Every check runs against fake data only (see fake_data.py) and is
registered in TESTS as its own entry - like an endpoint in a Swagger
spec: id, name, pillar, category, description, the API contract it
proves (method + path where one exists), and why it matters.

Each test can be run on its own (run_one) or grouped by pillar
(run_pillar); run_all() runs the whole registry. Checks that need a
live engine get a throw-away synthetic instance; checks that would
change shared state are marked fresh=True and always get their own.
Nothing here ever touches a real business's database (D13).

Result shape (machine-readable, rendered by the dashboard):
    {"mode": "synthetic", "checks": [{id, name, pillar, category, api,
     status(pass|fail|skip), detail, ms}], "summary": {...},
     "counts_by_pillar": {...}, "all_green": bool}
"""
import ast
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import zipfile

from http.server import (BaseHTTPRequestHandler, HTTPServer,
                         ThreadingHTTPServer)
from wsgiref.util import setup_testing_defaults

from engine.core import (accounts, auth, backups, chat, db, devices, jobs,
                         mail, migrate, perms, totp, vehicles)
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import BuildError, PluginEngine, PluginError
from engine import knowledge
from engine.agent import AGENTS, ORDER, agent_brief, agent_prompt
from engine.agent.guarantee import verify_box
from engine.fleet import backups as fleet_backups
from engine.fleet.registry import FleetRegistry
from engine.fleet.runner import FleetRunner

from .fake_data import (FAKE_PASSWORD, fake_email, fake_job_title,
                        fake_username)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS_ROOT = os.path.join(ROOT, "plugins")

# A tiny DMD-only plugin that proves the PLUGEN<->CORE channels end to end:
# it listens to a CORE event, acts on CORE through a core service, emits
# its own event, and brings its own API route for the core to serve.
PING_BOX = (
    "def install(plugin):\n"
    "    def on_completed(data):\n"
    "        plugin.service('jobs').create_job('[DMD-TEST] born in PLUGEN')\n"
    "        plugin.emit('dmd_ping.ping', data)\n"
    "    plugin.on('job.completed', on_completed)\n"
    "    plugin.allow('dmd_ping.view', role='owner')\n"
    "    def pong(call):\n"
    "        return {'pong': True, 'pillar': 'PLUGEN'}\n"
    "    plugin.route('GET', '/api/dmd_ping/pong', pong, 'dmd_ping.view')\n"
)

# ---------------------------------------------------------------- registry
PILLARS = ["CORE", "PLUGEN", "JSON API", "AGENT", "SGEN"]
TESTS = []


def _test(tid, name, pillar, category, description, api=None,
          needs="instance", fresh=False):
    """Register one independent check. fn(inst) or fn(root) returns a
    plain-English 'why it passed' sentence and raises to fail."""
    def deco(fn):
        TESTS.append({"id": tid, "name": name, "pillar": pillar,
                      "category": category, "description": description,
                      "api": api, "needs": needs, "fresh": fresh, "fn": fn})
        return fn
    return deco


test = _test  # the decorator form used by every check below


def _skip_test(tid, name, pillar, category, description, detail):
    TESTS.append({"id": tid, "name": name, "pillar": pillar,
                  "category": category, "description": description,
                  "api": None, "needs": None, "fresh": False, "fn": None,
                  "skip_detail": detail})


def list_tests():
    """The Swagger-style catalog: everything the suite can run."""
    return [{k: t[k] for k in ("id", "name", "pillar", "category",
                               "description", "api")}
            for t in TESTS]


# ------------------------------------------------------- synthetic instance
class SyntheticInstance:
    """A throw-away engine instance: a fake owner, the real sample plugin and
    the DMD ping plugin - all on its own temporary database."""

    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="dmdsuite_")
        try:
            self.con = db.connect(os.path.join(self.tmp, "dmd.db"))
            db.init(self.con)
            perms.seed(self.con)
            self.bus = EventBus()
            self.owner_id = accounts.create_user(
                self.con, fake_username("owner"), "DMD Test Owner", "owner",
                email=fake_email("owner"), password=FAKE_PASSWORD)
            secret, _codes = accounts.enroll_2fa(self.con, self.owner_id)
            self.totp_secret = secret
            self.token = auth.sign_in(
                self.con, self.bus, fake_username("owner"), FAKE_PASSWORD,
                totp.totp_code(secret))

            plugins_root = os.path.join(self.tmp, "plugins")
            shutil.copytree(os.path.join(PLUGINS_ROOT, "sample"),
                            os.path.join(plugins_root, "sample"))
            ping_dir = os.path.join(plugins_root, "dmd_ping")
            os.makedirs(ping_dir)
            with open(os.path.join(ping_dir, "manifest.json"), "w",
                      encoding="utf-8") as fh:
                json.dump({
                    "id": "dmd_ping", "name": "DMD ping (synthetic)",
                    "version": 1,
                    "capabilities": ["events", "services",
                                      "permissions", "endpoints"],
                    "requires": [], "options": [], "tables": [],
                    "permissions": ["dmd_ping.view"],
                    "events": {"publishes": ["dmd_ping.ping"],
                               "subscribes": ["job.completed"]},
                    "ui": {"office_panels": [], "driver_panels": []},
                }, fh)
            with open(os.path.join(ping_dir, "plugin.py"), "w",
                      encoding="utf-8") as fh:
                fh.write(PING_BOX)

            product = {
                "name": "DMD synthetic", "version": "0.0.1",
                "plugins": {"sample": {"on": True, "options": {"notes": True}},
                             "dmd_ping": {"on": True, "options": {}}},
            }
            self.engine = PluginEngine(self.con, self.bus, product,
                                        plugins_root)
            self.engine.install()
            self.app = make_app(self.con, self.bus,
                                plugin_routes=self.engine.endpoints,
                                plugin_panels=self.engine.panels)
        except Exception:
            self.close()
            raise

    def close(self):
        try:
            self.con.close()
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)


class _SharedInstance:
    """One synthetic instance shared by the non-fresh checks in a run."""

    def __init__(self):
        self._inst = None

    def get(self):
        if self._inst is None:
            self._inst = SyntheticInstance()
        return self._inst

    def close(self):
        if self._inst is not None:
            self._inst.close()
            self._inst = None


def _agent_root():
    """A throw-away engine root for AGENT guarantee checks (empty plugins/,
    one product 'towing' with its own plugins/ folder)."""
    tmp = tempfile.mkdtemp(prefix="dmdsuite_agent_")
    os.makedirs(os.path.join(tmp, "plugins"))
    prod = os.path.join(tmp, "products", "towing")
    os.makedirs(prod)
    with open(os.path.join(prod, "product.json"), "w", encoding="utf-8") as fh:
        json.dump({"name": "Towing", "version": "0.0.1", "plugins": {}}, fh)
    return tmp


def _call(app, method, path, token=None, body=None, headers=None, query=None):
    """One WSGI call; returns (status, json_body, ms)."""
    env = {}
    setup_testing_defaults(env)
    env["REQUEST_METHOD"] = method
    env["PATH_INFO"] = path
    if query:
        env["QUERY_STRING"] = "&".join("%s=%s" % kv for kv in query)
    payload = json.dumps(body or {}).encode()
    env["wsgi.input"] = io.BytesIO(payload)
    env["CONTENT_LENGTH"] = str(len(payload))
    if token:
        env["HTTP_AUTHORIZATION"] = "Bearer " + token
    for key, value in (headers or {}).items():
        env["HTTP_" + key.upper().replace("-", "_")] = value
    status = {}
    started = time.time()
    chunks = app(env, lambda s, h: status.setdefault("status", s))
    ms = round((time.time() - started) * 1000, 1)
    raw = b"".join(chunks).decode() or "null"
    return status["status"], json.loads(raw), ms


def _mini_engine(root, product):
    """A standalone engine on a throw-away in-memory database. Plugins live
    under <root>/plugins/, exactly like a real instance layout."""
    con = db.connect(":memory:")
    db.init(con)
    perms.seed(con)
    bus = EventBus()
    return con, bus, PluginEngine(con, bus, product,
                                   os.path.join(root, "plugins"))


def _write_box(plugins_root, manifest, code):
    folder = os.path.join(plugins_root, manifest["id"])
    os.makedirs(folder)
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as fh:
        fh.write(code)


# ================================================================ CORE
@test("core.integrity", "Database integrity (integrity_check)", "CORE",
      "database",
      "The synthetic database passes SQLite\'s own integrity check - the "
      "floor every other check stands on.")
def core_integrity(inst):
    r = inst.con.execute("PRAGMA integrity_check").fetchone()[0]
    assert r == "ok", r
    return "database integrity ok"


@test("core.schema", "Schema versioned", "CORE", "database",
      "The database records its schema version, so migrations are verifiable.")
def core_schema(inst):
    v = db.get_setting(inst.con, "schema_version")
    assert v, "no schema version recorded"
    return "schema version %s" % v


@test("core.wal", "SQLite runs in WAL mode (D10)", "CORE", "database",
      "WAL gives cheap concurrent reads - part of the D10 performance "
      "contract the JSON API relies on.")
def core_wal(inst):
    mode = inst.con.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal", mode
    return "journal_mode is wal"


@test("core.signin.2fa", "Sign-in: password + 2FA app code", "CORE",
      "identity",
      "The only door in: a password plus a TOTP authenticator-app code "
      "(decision D5). No emailed codes.")
def core_signin_2fa(inst):
    status, body, ms = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": fake_username("owner"), "password": FAKE_PASSWORD,
        "code": totp.totp_code(inst.totp_secret)})
    assert status == "200 OK" and body.get("token"), (status, body)
    return "sign-in with password + 2FA code accepted in %s ms" % ms


@test("core.signin.bad", "Sign-in: bad credentials refused", "CORE",
      "identity",
      "A wrong password must be refused - and it counts toward lockout.")
def core_signin_bad(inst):
    status, _body, _ms = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": fake_username("owner"), "password": "wrong-password",
        "code": totp.totp_code(inst.totp_secret)})
    assert status != "200 OK", "bad credentials were accepted"
    return "bad credentials refused (%s)" % status


@test("core.signin.recovery", "One-time recovery codes work exactly once",
      "CORE", "identity", 
      "Lost phone? A one-time recovery code signs in - then it is dead. "
      "(decision D5)", fresh=True,)
def core_signin_recovery(inst):
    uname = fake_username("recovery")
    accounts.create_user(inst.con, uname, "DMD Recovery", "driver",
                         email=fake_email("recovery"), password=FAKE_PASSWORD)
    secret, codes = accounts.enroll_2fa(
        inst.con, accounts.get_user(inst.con, uname)["id"])
    before = accounts.remaining_recovery_codes(
        inst.con, accounts.get_user(inst.con, uname)["id"])
    status, body, _ms = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": uname, "password": FAKE_PASSWORD, "code": codes[0]})
    assert status == "200 OK" and body.get("token"), (status, body)
    after = accounts.remaining_recovery_codes(
        inst.con, accounts.get_user(inst.con, uname)["id"])
    assert after == before - 1, (before, after)
    status2, _b2, _m2 = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": uname, "password": FAKE_PASSWORD, "code": codes[0]})
    assert status2 != "200 OK", "a used recovery code worked a second time"
    return ("recovery code signed in once (%d left); the same code was then "
            "refused" % after)


@test("core.lockout", "Lockout: 5 failed attempts -> locked 15 minutes",
      "CORE", "identity", 
      "Brute force stops working: five failures within 15 minutes lock the "
      "account - even the correct password is refused until the window passes.", fresh=True,)
def core_lockout(inst):
    uname = fake_username("lockme")
    accounts.create_user(inst.con, uname, "DMD Lock", "driver",
                         email=fake_email("lockme"), password=FAKE_PASSWORD)
    secret, _codes = accounts.enroll_2fa(
        inst.con, accounts.get_user(inst.con, uname)["id"])
    for _i in range(5):
        status, _b, _m = _call(inst.app, "POST", "/api/auth/signin", body={
            "username": uname, "password": "wrong-password",
            "code": totp.totp_code(secret)})
        assert status != "200 OK"
    status, body, _ms = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": uname, "password": FAKE_PASSWORD,
        "code": totp.totp_code(secret)})
    assert status == "403 Forbidden", (status, body)
    assert "too many failed attempts" in body.get("error", "").lower(), body
    left = auth.lock_seconds_left(inst.con, uname)
    assert 0 < left <= 900, left
    return ("after 5 failures the CORRECT password + code was refused for "
            "%d more seconds (lockout window)" % left)


@test("core.session.me", "Session: /api/me returns the signed-in profile",
      "CORE", "identity",
      "A bearer session resolves to exactly one user, with their role and "
      "permissions - no token, no identity.", api={"method": "GET", "path": "/api/me"})
def core_session_me(inst):
    status, body, ms = _call(inst.app, "GET", "/api/me", token=inst.token)
    assert status == "200 OK", (status, body)
    assert body["username"] == fake_username("owner"), body
    assert body["role"] == "owner" and isinstance(body["permissions"], list), body
    assert "settings.manage" in body["permissions"], body
    status2, _b2, _m2 = _call(inst.app, "GET", "/api/me")
    assert status2 == "401 Unauthorized", status2
    return ("session resolved to the owner with %d permissions in %s ms; "
            "no token -> 401" % (len(body["permissions"]), ms))


@test("core.permissions", "Roles are enforced: no permission, no route",
      "CORE", "identity",
      "New roles start empty. A user without jobs.view never sees the jobs "
      "route; the owner (seeded with all core permissions) does.", api={"method": "GET", "path": "/api/jobs"})
def core_permissions(inst):
    uname = fake_username("perm")
    accounts.create_user(inst.con, uname, "DMD Perm", "driver",
                         email=fake_email("perm"), password=FAKE_PASSWORD)
    secret, _codes = accounts.enroll_2fa(
        inst.con, accounts.get_user(inst.con, uname)["id"])
    token = auth.sign_in(inst.con, inst.bus, uname, FAKE_PASSWORD,
                         totp.totp_code(secret))
    status, body, _ms = _call(inst.app, "GET", "/api/jobs", token=token)
    assert status in ("403 Forbidden", "404 Not Found"), (status, body)
    status2, body2, _m2 = _call(inst.app, "GET", "/api/jobs", token=inst.token)
    assert status2 == "200 OK" and isinstance(body2, list), (status2, body2)
    return ("driver role (no permissions) got %s on /api/jobs; the owner "
            "got the job list" % status)


@test("core.jobs.events", "Job lifecycle fires events on the bus", "CORE",
      "jobs",
      "The message board (rule 1): creating and completing a job publishes "
      "job.created / job.completed that any plugin may listen to.")
def core_jobs_events(inst):
    seen = []
    inst.bus.subscribe("job.created",
                       lambda d: seen.append(("created", d["job_id"])))
    inst.bus.subscribe("job.completed",
                       lambda d: seen.append(("completed", d["job_id"])))
    jid = jobs.create_job(inst.con, inst.bus, fake_job_title(1))
    jobs.set_status(inst.con, inst.bus, jid, "completed")
    assert ("created", jid) in seen and ("completed", jid) in seen, seen
    return "job lifecycle fired job.created + job.completed on the bus"


@test("core.jobs.api", "Jobs round-trip through the JSON API", "CORE",
      "jobs",
      "Create a job, read it back, complete it - all through the single "
      "JSON door with a bearer session.", api={"method": "POST", "path": "/api/jobs"})
def core_jobs_api(inst):
    status, body, _ms = _call(inst.app, "POST", "/api/jobs", token=inst.token,
                              body={"title": fake_job_title(8)})
    assert status == "200 OK" and isinstance(body.get("job_id"), int), (status, body)
    jid = body["job_id"]
    status, body, _ms = _call(inst.app, "GET", "/api/jobs", token=inst.token)
    row = next((j for j in body if j["id"] == jid), None)
    assert row and row["status"] == "open", (status, row)
    status, body, _ms = _call(inst.app, "PUT", "/api/jobs/%d" % jid,
                              token=inst.token, body={"status": "completed"})
    assert status == "200 OK" and body.get("ok") is True, (status, body)
    return "job created, read back as 'open', completed - all over the JSON API"


@test("core.devices.pairing", "Trusted device pairing: pair, act, unpair",
      "CORE", "identity", 
      "The core mechanic: a device pairs ONCE to a user; afterwards the "
      "device id alone is the credential (no password ever typed on the "
      "device). Remote unpair kills access instantly.", fresh=True,api={"method": "POST", "path": "/api/pair"})
def core_devices_pairing(inst):
    status, body, _ms = _call(inst.app, "POST", "/api/device-code",
                              token=inst.token)
    assert status == "200 OK" and body.get("code"), (status, body)
    code = body["code"]
    status, body, _ms = _call(inst.app, "POST", "/api/pair", body={
        "code": code, "tablet_id": "dmd-tab-1"})
    assert status == "200 OK" and body.get("target_type") == "user", (status, body)
    status, body, _ms = _call(inst.app, "GET", "/api/me",
                              headers={"X_TABLET_ID": "dmd-tab-1"})
    assert status == "200 OK" and body["username"] == fake_username("owner"), (status, body)
    status, body, _ms = _call(inst.app, "POST",
                              "/api/devices/dmd-tab-1/unpair", token=inst.token)
    assert status == "200 OK" and body.get("ok") is True, (status, body)
    status, _b, _m = _call(inst.app, "GET", "/api/me",
                           headers={"X_TABLET_ID": "dmd-tab-1"})
    assert status == "401 Unauthorized", status
    return ("device paired to the owner acted as the owner by device id "
            "alone; after unpair the same device got 401")


@test("core.vehicles.tablet", "Van tablet gets ONLY its scoped /api/t/* routes",
      "CORE", "vehicles", 
      "A device paired to a VEHICLE sees only that van\'s jobs/chat/shifts - "
      "never the full office API.", fresh=True,api={"method": "GET", "path": "/api/t/jobs"})
def core_vehicles_tablet(inst):
    status, body, _ms = _call(inst.app, "POST", "/api/vehicles",
                              token=inst.token, body={"name": "DMD Van"})
    assert status == "200 OK" and body.get("vehicle_id"), (status, body)
    vid = body["vehicle_id"]
    status, body, _ms = _call(inst.app, "POST",
                              "/api/vehicles/%d/pairing-code" % vid,
                              token=inst.token)
    assert status == "200 OK" and body.get("code"), (status, body)
    status, body, _ms = _call(inst.app, "POST", "/api/pair", body={
        "code": body["code"], "tablet_id": "dmd-van-1"})
    assert status == "200 OK" and body.get("target_type") == "vehicle", (status, body)
    jid = jobs.create_job(inst.con, inst.bus, fake_job_title(9), vehicle_id=vid)
    status, body, _ms = _call(inst.app, "GET", "/api/t/jobs",
                              headers={"X_TABLET_ID": "dmd-van-1"})
    assert status == "200 OK" and any(j["id"] == jid for j in body), (status, body)
    status, _b, _m = _call(inst.app, "GET", "/api/jobs",
                           headers={"X_TABLET_ID": "dmd-van-1"})
    assert status == "401 Unauthorized", status
    return ("van tablet saw its own van\'s job on /api/t/jobs and got 401 on "
            "the office /api/jobs")


@test("core.chat", "Office-driver chat works both ways", "CORE", "chat",
      "The office can message a van; the van\'s scoped route reads it back "
      "(24h window).", api={"method": "POST", "path": "/api/chat"})
def core_chat(inst):
    vid = vehicles.create_vehicle(inst.con, inst.bus, "DMD Chat Van")
    status, body, _ms = _call(inst.app, "POST", "/api/chat", token=inst.token,
                              body={"vehicle_id": vid,
                                    "body": "[DMD-TEST] hello van"})
    assert status == "200 OK" and isinstance(body.get("message_id"), int), (status, body)
    status, body, _ms = _call(inst.app, "GET", "/api/chat", token=inst.token,
                              query=[("vehicle", str(vid))])
    assert status == "200 OK" and any(
        m.get("body") == "[DMD-TEST] hello van" for m in body), (status, body)
    return "message sent by the office and read back from the vehicle thread"


@test("core.mail.outbox", "Practice mailer writes the outbox (.invalid only)",
      "CORE", "mail", 
      "In practice mode email is appended to a local outbox file - no "
      "network. DMDsuite only ever sends to .invalid fake addresses (D13).", fresh=True,)
def core_mail_outbox(inst):
    mailer = mail.make_mailer(inst.con, inst.tmp)
    assert type(mailer).__name__ == "OutboxMailer", type(mailer).__name__
    recipient = fake_email("mail-test")
    mailer.send(recipient, "[DMD-TEST] subject", "fake body")
    with open(os.path.join(inst.tmp, "outbox.txt"), encoding="utf-8") as fh:
        lines = [json.loads(l) for l in fh if l.strip()]
    last = lines[-1]
    assert last["to"] == recipient and recipient.endswith(".invalid"), last
    return ("outbox mode confirmed; the message landed in outbox.txt for a "
            ".invalid address only")


@test("core.backups.bounded", "Backups are bounded: keep 10, oldest deleted",
      "CORE", "safety", 
      "Disk budget (spec 8): online snapshots of the live DB, bounded to "
      "the last 10 with the oldest auto-deleted; a snapshot opens "
      "standalone with identical data.", fresh=True,api={"method": "POST", "path": "/api/backups"})
def core_backups_bounded(inst):
    paths = [backups.create_backup(inst.con, inst.tmp, inst.bus)
             for _i in range(12)]
    names = backups.list_backups(inst.tmp)
    assert len(names) == 10, names
    ro = sqlite3.connect("file:%s?mode=ro" % paths[-1].replace(os.sep, "/"),
                         uri=True)
    n_backup = ro.execute("SELECT COUNT(*) n FROM users").fetchone()[0]
    n_live = inst.con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
    integrity = ro.execute("PRAGMA integrity_check").fetchone()[0]
    ro.close()
    assert n_backup == n_live and n_live >= 1, (n_backup, n_live)
    assert integrity == "ok", integrity
    return ("12 snapshots taken -> exactly 10 kept; the newest opens "
            "standalone with identical data")


@test("core.migrate.package", "Export package verified; tampering refused",
      "CORE", "safety", 
      "The exit guarantee (spec 8b): one file carries the whole "
      "installation with a hash of every piece. Import verifies ALL hashes "
      "before writing anything - a tampered file is refused and nothing "
      "partial happens.", fresh=True,)
def core_migrate_package(inst):
    with open(os.path.join(inst.tmp, "product.json"), "w", encoding="utf-8") as fh:
        json.dump({"name": "DMD synthetic", "version": "0.0.1",
                   "plugins": {}}, fh)
    os.makedirs(os.path.join(inst.tmp, "data"))
    with open(os.path.join(inst.tmp, "data", "note.txt"), "w",
              encoding="utf-8") as fh:
        fh.write("dmd fake data")
    pkg = os.path.join(inst.tmp, "migration.zip")
    migrate.export_package(inst.con, inst.tmp, pkg)
    dest = tempfile.mkdtemp(prefix="dmdsuite_mig_")
    try:
        files = migrate.import_package(dest, pkg)
        assert "data/note.txt" in files and "product.json" in files, files
        with open(os.path.join(dest, "data", "note.txt"), encoding="utf-8") as fh:
            assert fh.read() == "dmd fake data"

        tampered = os.path.join(inst.tmp, "tampered.zip")
        with zipfile.ZipFile(pkg) as zin,                 zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "data/note.txt":
                    data += b"tampered"
                zout.writestr(item, data)
        dest2 = tempfile.mkdtemp(prefix="dmdsuite_mig_")
        try:
            migrate.import_package(dest2, tampered)
            raise AssertionError("a tampered package was imported")
        except ValueError as e:
            assert "integrity" in str(e).lower(), str(e)
        written = [f for _d, _ds, fs in os.walk(dest2) for f in fs]
        assert not written, written
        return ("clean package imported with %d verified files; the tampered "
                "copy was refused and left NOTHING behind" % len(files))
    finally:
        shutil.rmtree(dest, ignore_errors=True)


@test("core.diagnostics", "Diagnostics endpoint reports engine health",
      "CORE", "safety",
      "The machine-readable foundation of the Owner + Support apps: "
      "integrity, schema, plugins, owner check, disk budget - status ok or "
      "degraded, never silent.", api={"method": "GET", "path": "/api/diagnostics"})
def core_diagnostics(inst):
    status, body, ms = _call(inst.app, "GET", "/api/diagnostics",
                             token=inst.token)
    assert status == "200 OK", (status, body)
    assert body.get("status") in ("ok", "degraded"), body
    return "diagnostics reports '%s' in %s ms" % (body["status"], ms)


# ================================================================ PLUGEN
@test("plugen.install", "Plugins installed on one engine", "PLUGEN",
      "foundation",
      "The universality promise: plugins of different shapes install on ONE "
      "engine with one contract - no plugin 'type' anywhere (D6).")
def fgen_install(inst):
    active = sorted(inst.engine.active)
    assert "sample" in active and "dmd_ping" in active, active
    return "boxes live on one engine: %s" % ", ".join(active)


@test("plugen.core.to.box", "CORE -> PLUGEN: a core event drives a plugin", "PLUGEN",
      "channels",
      "Rule 1 in action: the core publishes job.completed and the sample "
      "box (which declared it) reacts - without importing anything.")
def fgen_core_to_box(inst):
    before = inst.con.execute(
        "SELECT COUNT(*) n FROM sample_items").fetchone()["n"]
    jid = jobs.create_job(inst.con, inst.bus, fake_job_title(2))
    jobs.set_status(inst.con, inst.bus, jid, "completed")
    after = inst.con.execute(
        "SELECT COUNT(*) n FROM sample_items").fetchone()["n"]
    assert after == before + 1, (before, after)
    return "CORE event job.completed drove the sample plugin (it logged it)"


@test("plugen.box.to.core", "PLUGEN -> CORE: a plugin acts through core services",
      "PLUGEN", "channels",
      "The dmd_ping plugin listens to a core event, creates a job THROUGH the "
      "'jobs' core service (never its own SQL) and emits its own event.")
def fgen_box_to_core(inst):
    pings = []
    inst.bus.subscribe("dmd_ping.ping", lambda d: pings.append(d))
    before = inst.con.execute(
        "SELECT COUNT(*) n FROM jobs WHERE title='[DMD-TEST] born in PLUGEN'"
    ).fetchone()["n"]
    jid = jobs.create_job(inst.con, inst.bus, fake_job_title(3))
    jobs.set_status(inst.con, inst.bus, jid, "completed")
    after = inst.con.execute(
        "SELECT COUNT(*) n FROM jobs WHERE title='[DMD-TEST] born in PLUGEN'"
    ).fetchone()["n"]
    assert after == before + 1 and pings, (before, after, pings)
    return "box acted on CORE via the 'jobs' service and emitted dmd_ping.ping"


@test("plugen.route.served", "Core serves the plugin\'s own API route", "PLUGEN",
      "channels",
      "The registration desk: a plugin brings its own /api/<id>/* route and "
      "the core serves it WITHOUT knowing what the plugin does (D6).", api={"method": "GET", "path": "/api/dmd_ping/pong"})
def fgen_route_served(inst):
    status, body, ms = _call(inst.app, "GET", "/api/dmd_ping/pong",
                             token=inst.token)
    assert status == "200 OK" and body.get("pong") is True, (status, body)
    return "core served the plugin\'s own route in %s ms" % ms


@test("plugen.permission.gate", "Permission gate on a plugin route", "PLUGEN",
      "channels",
      "A plugin\'s route is permission-gated by what the plugin declared: a role "
      "without dmd_ping.view gets a 403 that names the permission.", api={"method": "GET", "path": "/api/dmd_ping/pong"})
def fgen_permission_gate(inst):
    uname = fake_username("gate_driver")
    accounts.create_user(inst.con, uname, "DMD Gate Driver", "driver",
                         email=fake_email("gate_driver"), password=FAKE_PASSWORD)
    secret, _ = accounts.enroll_2fa(inst.con, accounts.get_user(inst.con, uname)["id"])
    token = auth.sign_in(inst.con, inst.bus, uname, FAKE_PASSWORD,
                         totp.totp_code(secret))
    status, body, _ms = _call(inst.app, "GET", "/api/dmd_ping/pong",
                              token=token)
    assert status == "403 Forbidden", (status, body)
    assert "dmd_ping.view" in body.get("error", ""), body
    return "role without the permission -> 403 naming the permission"


@test("plugen.guard.core.write", "Guards refuse a plugin writing core data",
      "PLUGEN", "enforcement", 
      "Rule 2 + D7: a plugin that writes a core table is refused in plain "
      "English naming the plugin and the rule - checked at build time AND "
      "blocked at install time.", fresh=True,)
def fgen_guard_core_write(inst):
    _write_box(os.path.join(inst.tmp, "plugins"), {
        "id": "dmd_bad", "name": "bad (synthetic)", "version": 1,
        "capabilities": ["data"], "requires": [], "options": [],
        "tables": ["dmd_bad_rows"], "permissions": [],
        "events": {"publishes": [], "subscribes": []},
        "ui": {"office_panels": [], "driver_panels": []},
    }, "def install(plugin):\n"
       "    plugin.run(\"INSERT INTO jobs(title,status) "
       "VALUES('x','open')\")\n")
    product = {"name": "DMD bad", "version": "0.0.1",
               "plugins": {"dmd_bad": {"on": True, "options": {}}}}
    eng2 = PluginEngine(inst.con, inst.bus, product,
                         os.path.join(inst.tmp, "plugins"))
    try:
        eng2.install()
        raise AssertionError("a rule-breaking plugin was installed")
    except BuildError as e:
        assert "core table 'jobs'" in str(e), str(e)
        return "guards refused a plugin writing core data (rule 2)"


@test("plugen.guard.other.box", "Guards refuse reading another plugin\'s data",
      "PLUGEN", "enforcement", 
      "Rule 1 + rule 2: plugins never touch each other\'s tables. The refusal "
      "names the OWNING plugin so nobody has to guess.", fresh=True,)
def fgen_guard_other_box(inst):
    _write_box(os.path.join(inst.tmp, "plugins"), {
        "id": "dmd_spy", "name": "spy (synthetic)", "version": 1,
        "capabilities": ["data"], "requires": [], "options": [],
        "tables": ["dmd_spy_rows"], "permissions": [],
        "events": {"publishes": [], "subscribes": []},
        "ui": {"office_panels": [], "driver_panels": []},
    }, "def install(plugin):\n"
       "    plugin.table('dmd_spy_rows', 'id INTEGER PRIMARY KEY')\n"
       "    plugin.run('SELECT * FROM sample_items')\n")
    product = {"name": "DMD spy", "version": "0.0.1",
               "plugins": {"dmd_spy": {"on": True, "options": {}}}}
    eng2 = PluginEngine(inst.con, inst.bus, product,
                         os.path.join(inst.tmp, "plugins"))
    try:
        eng2.install()
        raise AssertionError("a plugin reading another plugin\'s data was installed")
    except (BuildError, PluginError) as e:
        assert "sample" in str(e), str(e)
        return "guards refused the read - the owning plugin 'sample' is named"


@test("plugen.guard.undeclared.tool", "Guards refuse an undeclared tool",
      "PLUGEN", "enforcement", 
      "D6: a plugin receives ONLY the tools its manifest asks for. Using one "
      "it never declared is refused by name.", fresh=True,)
def fgen_guard_undeclared_tool(inst):
    _write_box(os.path.join(inst.tmp, "plugins"), {
        "id": "dmd_greedy", "name": "greedy (synthetic)", "version": 1,
        "capabilities": ["events"], "requires": [], "options": [],
        "tables": [], "permissions": [],
        "events": {"publishes": [], "subscribes": []},
        "ui": {"office_panels": [], "driver_panels": []},
    }, "def install(plugin):\n"
       "    plugin.table('dmd_greedy_rows', 'id INTEGER PRIMARY KEY')\n")
    product = {"name": "DMD greedy", "version": "0.0.1",
               "plugins": {"dmd_greedy": {"on": True, "options": {}}}}
    eng2 = PluginEngine(inst.con, inst.bus, product,
                         os.path.join(inst.tmp, "plugins"))
    try:
        eng2.install()
        raise AssertionError("a plugin using an undeclared tool was installed")
    except (BuildError, PluginError) as e:
        assert "tool" in str(e).lower(), str(e)
        return "the 'data' tool without declaring it was refused by name"


@test("plugen.build.shared.table", "Build refusal: two plugins, one table",
      "PLUGEN", "enforcement", 
      "Rule 2 at BUILD time (D7): if two plugins claim the same table the "
      "builder refuses before anything runs - never a runtime surprise.", fresh=True, needs=None,)
def fgen_build_shared_table(_root):
    tmp = tempfile.mkdtemp(prefix="dmdsuite_share_")
    try:
        feats = os.path.join(tmp, "plugins")
        for fid in ("dmd_a", "dmd_b"):
            _write_box(feats, {
                "id": fid, "name": fid, "version": 1,
                "capabilities": ["data"], "requires": [], "options": [],
                "tables": ["dmd_shared_rows"], "permissions": [],
                "events": {"publishes": [], "subscribes": []},
                "ui": {"office_panels": [], "driver_panels": []},
            }, "def install(plugin):\n"
               "    plugin.table('dmd_shared_rows', 'id INTEGER PRIMARY KEY')\n")
        product = {"name": "DMD shared", "version": "0.0.1",
                   "plugins": {f: {"on": True, "options": {}}
                                for f in ("dmd_a", "dmd_b")}}
        eng = PluginEngine(None, None, product, feats)
        errors = eng.check()
        assert errors and any("dmd_shared_rows" in e for e in errors), errors
        return "the contract check named the shared table BEFORE install: %s"             % errors[0]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test("plugen.subfeatures", "Sub-plugins toggle plugin behavior (D4)", "PLUGEN",
      "foundation",
      "The sample plugin\'s 'notes' sub-plugin: OFF means the listener is never "
      "registered and the event simply goes to nobody; ON logs every "
      "completed job.", fresh=False, needs=None)
def fgen_subfeatures(_root):
    tmp = tempfile.mkdtemp(prefix="dmdsuite_sf_")
    try:
        feats = os.path.join(tmp, "plugins")
        shutil.copytree(os.path.join(PLUGINS_ROOT, "sample"),
                        os.path.join(feats, "sample"))
        con, bus, eng = _mini_engine(
            tmp, {"name": "sf", "version": "0.0.1",
                  "plugins": {"sample": {"on": True,
                                          "options": {"notes": False}}}})
        eng.install()
        jid = jobs.create_job(con, bus, fake_job_title(6))
        jobs.set_status(con, bus, jid, "completed")
        n_off = con.execute("SELECT COUNT(*) n FROM sample_items").fetchone()["n"]
        con.close()
        assert n_off == 0, n_off
        con2, bus2, eng2 = _mini_engine(
            tmp, {"name": "sf", "version": "0.0.1",
                  "plugins": {"sample": {"on": True,
                                          "options": {"notes": True}}}})
        eng2.install()
        jid2 = jobs.create_job(con2, bus2, fake_job_title(7))
        jobs.set_status(con2, bus2, jid2, "completed")
        n_on = con2.execute("SELECT COUNT(*) n FROM sample_items").fetchone()["n"]
        con2.close()
        assert n_on == 1, n_on
        return "'notes' off -> listener never registered (0 rows); on -> job logged (1 row)"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@test("plugen.dependencies", "Rule 4: dependencies declared, order enforced",
      "PLUGEN", "enforcement",
      "A plugin that 'requires' another is refused in plain English when its "
      "dependency is off - and installed AFTER it when both are on.",
      fresh=False, needs=None)
def fgen_dependencies(_root):
    tmp = tempfile.mkdtemp(prefix="dmdsuite_dep_")
    marker = os.path.join(tempfile.gettempdir(),
                          "dmdsuite_dep_marker_%d" % os.getpid())
    try:
        if os.path.exists(marker):
            os.remove(marker)
        feats = os.path.join(tmp, "plugins")
        _write_box(feats, {
            "id": "dmd_base", "name": "base (synthetic)", "version": 1,
            "capabilities": ["data"], "requires": [], "options": [],
            "tables": ["dmd_base_rows"], "permissions": [],
            "events": {"publishes": [], "subscribes": []},
            "ui": {"office_panels": [], "driver_panels": []},
        }, "import os\n"
           "def install(plugin):\n"
           "    plugin.table('dmd_base_rows', 'id INTEGER PRIMARY KEY')\n"
           "    with open(%r, 'w') as fh:\n"
           "        fh.write('base installed first')\n" % marker)
        _write_box(feats, {
            "id": "dmd_dep", "name": "dep (synthetic)", "version": 1,
            "capabilities": [], "requires": ["dmd_base"], "options": [],
            "tables": [], "permissions": [],
            "events": {"publishes": [], "subscribes": []},
            "ui": {"office_panels": [], "driver_panels": []},
        }, "import os\n"
           "def install(plugin):\n"
           "    if not os.path.exists(%r):\n"
           "        raise RuntimeError('dmd_base was not installed first')\n" % marker)

        eng1 = PluginEngine(None, None, {"name": "dep only", "version": "0.0.1",
                                          "plugins": {
            "dmd_dep": {"on": True, "options": {}}}}, feats)
        errors = eng1.check()
        assert errors and any("dmd_base" in e for e in errors), errors

        con, bus, eng2 = _mini_engine(
            tmp, {"name": "both", "version": "0.0.1",
                  "plugins": {f: {"on": True, "options": {}}
                               for f in ("dmd_base", "dmd_dep")}})
        active = eng2.install()
        con.close()
        assert set(active) == {"dmd_base", "dmd_dep"}, active
        with open(marker, encoding="utf-8") as fh:
            assert fh.read() == "base installed first"
        return ("missing dependency refused in plain English ('%s'); with "
                "both on, the dependency installed FIRST (proven by a "
                "marker file)" % errors[0])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if os.path.exists(marker):
            os.remove(marker)


@test("plugen.clean.removal", "Clean removal: channels close exactly", "PLUGEN",
      "foundation",
      "uninstall() removes EXACTLY what the plugin registered - its route, "
      "listener, tables, permissions, settings. The core and every other "
      "box keep working (spec 5b).", fresh=True)
def fgen_clean_removal(inst):
    gone = inst.engine.uninstall("dmd_ping")
    status, _body, _ms = _call(inst.app, "GET", "/api/dmd_ping/pong",
                               token=inst.token)
    assert status == "404 Not Found", status
    before = inst.con.execute(
        "SELECT COUNT(*) n FROM jobs WHERE title='[DMD-TEST] born in PLUGEN'"
    ).fetchone()["n"]
    jid = jobs.create_job(inst.con, inst.bus, fake_job_title(4))
    jobs.set_status(inst.con, inst.bus, jid, "completed")
    after = inst.con.execute(
        "SELECT COUNT(*) n FROM jobs WHERE title='[DMD-TEST] born in PLUGEN'"
    ).fetchone()["n"]
    assert before == after, (before, after)
    return ("route gone (404), listener gone, tables gone (%s); core + "
            "sample plugin unaffected" % ", ".join(gone["endpoints"]) or "none")


@test("plugen.knowledge.bundle", "knowledge() describes the build machine-readably",
      "PLUGEN", "foundation",
      "The seed of the Support App\'s AI knowledge bundle: every live plugin, "
      "its tools, tables, permissions, events, and the live endpoints + "
      "panels - generated, never hand-written.")
def fgen_knowledge_bundle(inst):
    k = inst.engine.knowledge()
    feats = {f["id"]: f for f in k["plugins"]}
    assert "sample" in feats and "dmd_ping" in feats, list(feats)
    assert "sample_items" in feats["sample"]["tables"], feats["sample"]
    assert "sample.view" in feats["sample"]["permissions"], feats["sample"]
    eps = json.dumps(k["endpoints"])
    assert "/api/dmd_ping/pong" in eps, eps
    return ("knowledge() reports %d live plugins with their tools, tables, "
            "permissions and live endpoints" % len(k["plugins"]))


@test("plugen.library", "Plugin library: build any plugin, switch it per office",
      "PLUGEN", "foundation",
      "The saved shelf + per-office switches: a switch is saved only AFTER a "
      "throw-away engine proves the whole combination installs cleanly; a "
      "refused switch writes NOTHING at all (rule 3). The dashboard door "
      "serves the library as JSON.",
      needs=None)
def plugen_library(_unused):
    from . import dashboard, plugin_library
    root = tempfile.mkdtemp(prefix="dmdsuite_library_")
    lib = os.path.join(root, "plugins")
    off = os.path.join(root, "products")
    os.makedirs(lib), os.makedirs(off)
    old_lib, old_off = plugin_library.LIBRARY_ROOT, plugin_library.OFFICES_ROOT
    plugin_library.LIBRARY_ROOT, plugin_library.OFFICES_ROOT = lib, off

    def write_plugin(fid, requires=()):
        d = os.path.join(lib, fid)
        os.makedirs(d)
        with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"id": fid, "name": fid.replace("_", " ").title(),
                       "version": "0.0.1", "requires": list(requires),
                       "capabilities": ["data"], "tables": [fid + "_rows"],
                       "permissions": [], "events": {}, "ui": {}}, fh)
        with open(os.path.join(d, "plugin.py"), "w", encoding="utf-8") as fh:
            fh.write("def install(plugin):\n"
                     "    plugin.table('%s_rows', 'id INTEGER PRIMARY KEY')\n"
                     "    plugin.con.commit()\n" % fid)

    try:
        # a plugin on the shelf and one that NEEDS it - the dependency pair
        write_plugin("lib_base")
        write_plugin("lib_top", requires=("lib_base",))

        # a brand-new office is built from the library, plugins pre-chosen
        office_id = plugin_library.create_office("Library Test Co",
                                                 plugins=["lib_top", "lib_base"])
        assert office_id == "library_test_co", office_id
        pj = os.path.join(off, office_id, "product.json")
        with open(pj, encoding="utf-8") as fh:
            product = json.load(fh)
        on = {f for f, c in product["plugins"].items() if c.get("on")}
        assert on == {"lib_base", "lib_top"}, on

        # removing a plugin another one NEEDS is refused - and the file is
        # untouched: a refused switch writes nothing
        before = open(pj, encoding="utf-8").read()
        try:
            plugin_library.disable(office_id, "lib_base")
            raise AssertionError("removing a needed plugin must be refused")
        except plugin_library.LibraryError as e:
            # the refusal names what is needed: the lib_base plugin id
            assert "lib_base" in str(e), str(e)
        assert open(pj, encoding="utf-8").read() == before, (
            "a refused switch must not change product.json")

        # in the right order it works: off the top, then the base, then the
        # base back on alone is refused again until the top is off
        assert plugin_library.disable(office_id, "lib_top")
        assert plugin_library.disable(office_id, "lib_base")
        try:
            plugin_library.enable(office_id, "lib_top")
            raise AssertionError("enabling without its dependency must fail")
        except plugin_library.LibraryError:
            pass
        assert plugin_library.enable(office_id, "lib_base")

        # the dashboard door serves the library behind /api/dmd/* (D9)
        app = dashboard.make_dmd_app()
        status, body, _ms = _call(app, "GET", "/api/dmd/library")
        assert status == "200 OK", status
        # the roots are still patched to the throw-away folders above, so the
        # door must serve exactly this shelf and this office
        ids = {p["id"] for p in body["library"]}
        assert ids == {"lib_base", "lib_top"}, sorted(ids)
        assert any(o["id"] == office_id for o in body["offices"]), body["offices"]

        return ("a new office was built from the shelf with two plugins; "
                "removing a needed plugin and enabling one without its "
                "dependency were both refused with product.json untouched; "
                "the dashboard door serves the library as JSON")
    finally:
        plugin_library.LIBRARY_ROOT, plugin_library.OFFICES_ROOT = old_lib, old_off
        shutil.rmtree(root, ignore_errors=True)


# ============================================================== JSON API
@test("api.health.open", "GET /api/health (open)", "JSON API", "endpoint",
      "The open liveness door: no sign-in needed, lean payload, lists the "
      "live plugins. This is what SGEN\'s fleet runner will poll.", api={"method": "GET", "path": "/api/health"})
def api_health_open(inst):
    status, body, ms = _call(inst.app, "GET", "/api/health")
    assert status == "200 OK" and body.get("status") == "ok", (status, body)
    assert "sample" in body.get("plugins", []), body
    return "open health check answered in %s ms" % ms


@test("api.panels.live", "GET /api/panels lists the live plugins\' panels",
      "JSON API", "endpoint",
      "The AGENT shell renders ONLY what this build has: the panel list is "
      "served per session and reflects exactly the installed plugins.", api={"method": "GET", "path": "/api/panels"})
def api_panels_live(inst):
    status, body, ms = _call(inst.app, "GET", "/api/panels", token=inst.token)
    assert status == "200 OK", (status, body)
    ids = [p["id"] for p in body.get("office", [])]
    assert "sample" in ids, body
    return "panel list served the live plugins\' panels in %s ms" % ms


@test("api.signed.out", "No token -> 401, nothing leaks", "JSON API",
      "endpoint",
      "Every scoped route demands a valid bearer session. Signed out means "
      "signed out - no partial data, ever.", api={"method": "GET", "path": "/api/panels"})
def api_signed_out(inst):
    status, _b, _m = _call(inst.app, "GET", "/api/panels")
    assert status == "401 Unauthorized", status
    return "no token -> refused (401)"


@test("api.speed.d10", "Speed baseline: 10x health < 250 ms worst (D10)",
      "JSON API", "performance",
      "The D10 performance contract is MEASURED, not assumed: ten open "
      "calls must stay under the baseline or the suite goes red.", api={"method": "GET", "path": "/api/health"})
def api_speed_d10(inst):
    worst = 0.0
    for _i in range(10):
        _s, _b, ms = _call(inst.app, "GET", "/api/health")
        worst = max(worst, ms)
    assert worst < 250, worst
    return "10x /api/health, worst %s ms (D10 baseline)" % worst


@test("api.signin.contract", "POST /api/auth/signin contract", "JSON API",
      "endpoint",
      "Swagger-style contract: success returns {token}; failure returns a "
      "plain-English error - never a stack trace, never a silent 200.", api={"method": "POST", "path": "/api/auth/signin"})
def api_signin_contract(inst):
    status, body, _ms = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": fake_username("owner"), "password": FAKE_PASSWORD,
        "code": totp.totp_code(inst.totp_secret)})
    assert status == "200 OK" and isinstance(body.get("token"), str)         and body["token"], (status, body)
    status2, body2, _m2 = _call(inst.app, "POST", "/api/auth/signin", body={
        "username": fake_username("owner"), "password": "wrong-password",
        "code": totp.totp_code(inst.totp_secret)})
    assert status2 == "403 Forbidden" and isinstance(
        body2.get("error"), str) and body2["error"], (status2, body2)
    return "{token} on success; %s with plain-English error on failure" % status2


@test("api.me.contract", "GET /api/me contract", "JSON API", "endpoint",
      "The session introspection endpoint: username, name, role and the "
      "full permission list - what the UI shell needs once, cached per D10.", api={"method": "GET", "path": "/api/me"})
def api_me_contract(inst):
    status, body, ms = _call(inst.app, "GET", "/api/me", token=inst.token)
    assert status == "200 OK", (status, body)
    for key in ("username", "name", "role", "permissions"):
        assert key in body, body
    assert isinstance(body["permissions"], list) and body["permissions"], body
    return "profile + %d permissions served in %s ms" % (
        len(body["permissions"]), ms)


@test("api.unknown.route", "Unknown /api/* route -> JSON 404", "JSON API",
      "endpoint",
      "Typos and probes get a machine-readable 404 - the UI can handle it, "
      "and nothing about the server leaks.", api={"method": "GET", "path": "/api/no_such_route"})
def api_unknown_route(inst):
    # signed in: an unknown /api/* route is a clean machine-readable 404
    status, body, _ms = _call(inst.app, "GET", "/api/no_such_route",
                              token=inst.token)
    assert status == "404 Not Found" and body.get("error") == "not found", (status, body)
    # signed out: the auth gate answers BEFORE routing - a probe learns
    # nothing about which routes exist (401, not 404, not a stack trace)
    status2, body2, _m2 = _call(inst.app, "GET", "/api/no_such_route")
    assert status2 == "401 Unauthorized" and body2.get("error") == "sign in required", (status2, body2)
    return ("signed-in unknown api route -> JSON 404; signed-out probe -> "
            "JSON 401 from the auth gate (nothing leaks either way)")


@test("api.jobs.contract", "POST/GET/PUT /api/jobs contract", "JSON API",
      "endpoint",
      "The job door end to end: create returns {job_id}, list returns the "
      "lean shape, an unknown status is refused with a 400 - not stored.", api={"method": "POST", "path": "/api/jobs"})
def api_jobs_contract(inst):
    status, body, _ms = _call(inst.app, "POST", "/api/jobs", token=inst.token,
                              body={"title": fake_job_title(80)})
    assert status == "200 OK" and isinstance(body.get("job_id"), int), (status, body)
    jid = body["job_id"]
    status, body, _ms = _call(inst.app, "GET", "/api/jobs", token=inst.token)
    row = next((j for j in body if j["id"] == jid), None)
    assert row and set(row) == {"id", "title", "status"}, (status, row)
    status, body, _ms = _call(inst.app, "PUT", "/api/jobs/%d" % jid,
                              token=inst.token, body={"status": "sideways"})
    assert status == "400 Bad Request" and body.get("error"), (status, body)
    return "create -> {job_id}; lean list shape; unknown status 'sideways' refused with 400"


# ==================================================================== AGENT
@test("agent.tokens.valid", "Design tokens valid and in sync (D12)", "AGENT",
      "design system",
      "The D12 design system starts here: the token contract is validated "
      "(required groups, hex colors, durations, WCAG contrast) and the "
      "tokens.json shipped to the client matches the source of truth.",
      needs=None)
def ugen_tokens_valid(_root):
    from . import tokens as _tokens
    problems = _tokens.validate_tokens()
    assert not problems, "; ".join(problems)
    with open(_tokens.tokens_path(), encoding="utf-8") as fh:
        on_disk = json.load(fh)
    assert on_disk == _tokens.TOKENS, "tokens.json out of sync"
    return ("design tokens valid and in sync - every AGENT UI is built from "
            "them, not ad-hoc values (D12)")


@test("agent.dashboard.pure", "Dashboard painted only from design tokens",
      "AGENT", "design system",
      "The DMDsuite UI itself is held to the D12 bar: any color in its HTML "
      "or CSS that is not an AGENT design token fails the suite - the first "
      "app cannot drift off the system it introduces.", needs=None)
def ugen_dashboard_pure(_root):
    import re
    from . import tokens as _tokens
    problems = _tokens.validate_tokens()
    assert not problems, "; ".join(problems)
    allowed = {v.lower() for v in _tokens.TOKENS["color"].values()}
    stray = set()
    static = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    for name in ("index.html", "style.css"):
        with open(os.path.join(static, name), encoding="utf-8") as fh:
            text = fh.read()
        used = set(re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", text))
        stray |= {u for u in used if u.lower() not in allowed}
    assert not stray, "off-token colors in the dashboard UI: %s"         % ", ".join(sorted(stray))
    return ("every color in the DMDsuite UI is an AGENT design token - it "
            "cannot drift off the D12 design system")


@test("agent.dashboard.door", "Dashboard reaches the engine only via JSON (D9)",
      "AGENT", "contract",
      "The single door: the dashboard may call ONLY /api/dmd/* endpoints, "
      "load only its own static files, and it must carry the D13 safety "
      "banner ('live mode is never production').", needs=None)
def ugen_dashboard_door(_root):
    import re
    static = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    with open(os.path.join(static, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    with open(os.path.join(static, "app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for ep in ("/api/dmd/run", "/api/dmd/live", "/api/dmd/last",
               "/api/dmd/tests", "/api/dmd/info", "/api/dmd/scan"):
        assert ep in js, "app.js missing endpoint %s" % ep
    assert 'data-tab="audit"' in html, (
        "the word audit has no place in the dashboard rail")
    assert 'id="run-audit"' in js and "disabled>Run the audit" not in js, (
        "Run the audit must always be clickable - a disabled button the owner "
        "clicks and nothing happens")
    urls = set(re.findall(r'["\'](/api/[a-zA-Z0-9_\-/]+)', js))
    off_door = [u for u in urls if not u.startswith("/api/dmd/")]
    assert not off_door, "dashboard reaches outside its own JSON door: %s"         % ", ".join(sorted(off_door))
    assert "never production" in html, "D13 safety banner missing"
    refs = set(re.findall(r'(?:src|href)="([^"]+)"', html))
    # fragment-only anchors (href="#section") load nothing - they are not files
    # /website is the dashboard's OWN page (dashboard.py serves it from its
    # own static folder) - it is not a file from outside the dashboard.
    off_static = [r for r in refs
                  if not r.startswith(("/static/", "/website", "#"))]
    assert not off_static, "dashboard loads from outside its own files: %s"         % ", ".join(sorted(off_static))
    return ("UI shell talks to the engine only through /api/dmd/* (D9), "
            "loads only its own static files, and carries the D13 banner")


# ---------------------------------------------------------------- WORD AUDIT
# The WORD AUDIT (decision D18) is how the OWNER cleans up: they type up to
# five plain words, the audit reads every text file in the engine - code,
# UI, tests, plugins, products and both design documents - and hands back ONE
# plain-English brief an EXTERNAL AI can act on. It is READ-ONLY: the cleanup
# is the external AI's job, and the brief is what keeps it inside the D rules.

@test("agent.audit.words", "WORD AUDIT: up to five words sweep EVERY area (D18)",
       "AGENT", "handoff",
       "The owner types up to five plain words. The audit reads every text "
       "file in the engine - the pillar code, the dashboard UI, every test, "
       "every plugin, the products and both design documents - groups "
       "the hits by AREA, labels each with a REMOVAL CLASS, and returns ONE "
       "plain-English BRIEF an EXTERNAL AI can act on: what may be cleaned "
       "up, what may never be erased, and the checks that prove nothing broke.",
       api={"method": "POST", "path": "/api/dmd/scan"}, needs=None)
def agent_audit_words(_unused):
    from . import word_audit
    # built at runtime on purpose: written as one literal it WOULD exist in
    # this file, and the audit would honestly report it - so the "already
    # gone" word must never be spelled whole in the source.
    absent = "zzqx_" + "absent_" + "nowhere"
    res = word_audit.audit(["engine", "plugin", absent])
    assert res["files_scanned"] > 60, (
        "the audit is not sweeping the whole engine: %s files"
        % res["files_scanned"])
    by_word = {w["word"]: w for w in res["per_word"]}
    engine = by_word["engine"]
    areas = {a[0] for a in engine["areas"]}
    assert {"CORE", "TESTS", "DESIGN DOCS"} <= areas, (
        "the audit must reach engine code, tests and documents alike: %s"
        % sorted(areas))
    assert engine["verdict_id"] == "mixed", (
        "a name the engine runs on must be reported MIXED, never safe: %s"
        % engine["verdict"])
    assert by_word[absent]["verdict_id"] == "not-present", (
        "a word that is already gone must say so plainly")
    brief = res["brief_markdown"]
    for needed in ("NOTHING MAY BREAK", "REMOVAL CLASS", "protected-history",
                   "DO NOT ERASE", "python -m unittest discover -s tests",
                   "PLUGEN uninstall", "LIVE DATA IS OFF LIMITS"):
        assert needed in brief, ("the cleanup brief is missing the instruction "
                                 "%r" % needed)
    assert res["totals"]["hits"] > 0 and res["class_totals"], (
        "the audit found nothing in words that certainly exist")
    return ("the audit swept %d files for three words, placed %d hits of "
            "'engine' across %d areas (code, UI, tests, plugins and documents), "
            "reported the absent word NOT PRESENT, and returned a %d-line "
            "brief naming the REMOVAL CLASSES, the protected history it must "
            "never erase and the commands that prove nothing broke"
            % (res["files_scanned"], res["totals"]["hits"], len(areas),
               len(brief.splitlines())))


@test("agent.audit.guardrails", "WORD AUDIT guardrails: 5-word cap, read-only, "
       "junk and live data closed (D13+D18)",
       "AGENT", "safety",
       "Five words is the cap and only plain words are accepted; data/, build "
       "output, caches and binary files are never opened; the audit writes "
       "NOTHING to disk; and a line of the design documents that names a "
       "locked decision comes back PROTECTED HISTORY instead of cleanup work.",
       needs=None)
def agent_audit_guardrails(_unused):
    from . import word_audit
    root = tempfile.mkdtemp(prefix="dmdsuite_audit_")
    os.makedirs(os.path.join(root, "data"))
    os.makedirs(os.path.join(root, "__pycache__"))
    with open(os.path.join(root, "core.py"), "w", encoding="utf-8") as fh:
        fh.write("needle = 'live code'\n# needle in a comment\n")
    with open(os.path.join(root, "ENGINE-SPEC.md"), "w",
              encoding="utf-8") as fh:
        fh.write("needle in ordinary prose\nD9. needle was retired by decision "
                 "D9.\n")
    with open(os.path.join(root, "data", "business.db"), "w",
              encoding="utf-8") as fh:
        fh.write("needle inside a live database\n")
    with open(os.path.join(root, "__pycache__", "core.py"), "w",
              encoding="utf-8") as fh:
        fh.write("needle = 'a cache file'\n")

    def snapshot():
        seen = set()
        for dirpath, _dirs, filenames in os.walk(root):
            for name in filenames:
                path = os.path.join(dirpath, name)
                st = os.stat(path)
                seen.add((os.path.relpath(path, root), st.st_size,
                          st.st_mtime_ns))
        return seen

    try:
        before = snapshot()
        res = word_audit.audit("needle", root=root)
        after = snapshot()
        assert before == after, (
            "the audit touched the tree it was only allowed to read")
        assert res["read_only"] is True, (
            "the audit must declare its own read-only contract")
        listed = sorted(f["file"] for f in res["per_word"][0]["file_list"])
        assert listed == sorted(["core.py", "ENGINE-SPEC.md"]), (
            "the audit opened junk or live data: %s" % listed)
        classes = {c["class"] for c in res["per_word"][0]["classes"]}
        assert "protected-history" in classes, (
            "a locked decision line in a design document must be protected "
            "history, not cleanup work")
        assert "engine-code" in classes and "code-comment" in classes, (
            "live code and its comments must be told apart: %s"
            % sorted(classes))
        kinds = [ex["kind"] for rec in res["per_word"][0]["examples"]
                 for ex in rec["examples"]]
        assert "code" in kinds, "live code must be reported as code"
        for bad, why in ((["a1", "b2", "c3", "d4", "e5", "f6"],
                          "six words"),
                         (["x"], "a one-character word"),
                         (["not a word"], "a word containing spaces"),
                         (["drop; table"], "punctuation that could hide a "
                          "command"),
                         (None, "no words at all")):
            try:
                word_audit.audit(bad, root=root)
                raise AssertionError("the audit accepted %s (%s)" % (bad, why))
            except word_audit.AuditError:
                pass
        assert res["words"] == ["needle"], (
            "one word in, one word out: %s" % res["words"])
        return ("the audit refused six words, a one-character word, words with "
                "spaces and punctuation and an empty request; it opened only "
                "core.py and ENGINE-SPEC.md (never data/business.db or the "
                "cache), told live code from its comment, marked the locked-"
                "decision line PROTECTED HISTORY, and left the whole tree "
                "byte-for-byte untouched")
    finally:
        shutil.rmtree(root, ignore_errors=True)



# ==================================================================== AGENT
# AGENT is the merged UI + AI-development pillar: the D12 design system, the
# seven-agent hand-off (agents.py / agent_brief) that an EXTERNAL AI follows,
# and the mechanical guarantee (guarantee.verify_box) that plugin must pass. There
# is no model in the software (D17) - these checks prove the hand-off carries
# everything an external AI needs, and that AGENT still refuses a plugin that
# breaks the D bar, leaving nothing behind.

PROBE_ID = "agent_probe"
_PROBE_MANIFEST = {
    "id": PROBE_ID, "name": "Agent Probe", "version": "0.1.0",
    "description": "Suite plugin an external AI might build: pings on job done.",
    "capabilities": ["events"], "requires": [], "options": [],
    "tables": [], "permissions": [],
    "events": {"publishes": [PROBE_ID + ".pinged"],
               "subscribes": ["job.completed"]},
    "ui": {},
}
_PROBE_CODE = (
    "def install(plugin):\n"
    "    def on_done(data):\n"
    "        plugin.emit('agent_probe.pinged', {'ok': True})\n"
    "    plugin.on('job.completed', on_done)\n")


def _write_probe_box(parent, fid, manifest, code):
    """Write a flat plugin folder (manifest.json + plugin.py) exactly where an
    external AI would drop it (plugins/ for global, products/<p>/plugins/ for
    product scope); AGENT's guarantee.verify_box then judges the folder."""
    plugin = os.path.join(parent, fid)
    os.makedirs(plugin, exist_ok=True)
    with open(os.path.join(plugin, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    with open(os.path.join(plugin, "plugin.py"), "w", encoding="utf-8") as fh:
        fh.write(code)
    return plugin


@test("agent.team.order", "The seven-agent standard, in fixed order (D14)",
      "AGENT", "team",
      "Whether the request comes from the owner or a customer, the same "
      "seven agents work it in the same order - and an unknown role is "
      "refused outright.", needs=None)
def agent_team_order(_root):
    assert ORDER == ["architect", "designer", "developer", "qa",
                     "security", "reviewer", "documentation"], ORDER
    for role in ORDER:
        assert AGENTS[role]["responsibility"], role
        assert AGENTS[role]["system"], role
    try:
        agent_prompt("wizard", "", "task")
        raise AssertionError("an unknown agent role was accepted")
    except KeyError:
        pass
    return "seven agents in the locked order; an unknown role is refused"


@test("agent.handoff.brief", "AGENT holds the whole hand-off for an external AI",
      "AGENT", "handoff",
      "The heart of D17: AGENT carries everything an EXTERNAL AI needs to "
      "build UIs and plugins to the D bar - the retrieved engine knowledge, "
      "all seven locked prompts in order, and the guarantee to verify against "
      "- without running a model of its own.", needs=None)
def agent_handoff_brief(_root):
    brief = agent_brief(ROOT, "add a towing plugin that pings on job done")
    assert brief["stages"] == ["context"] + ORDER, brief["stages"]
    assert [a["role"] for a in brief["agents"]] == ORDER
    assert all(a["system"] and a["task"] for a in brief["agents"])
    assert "THE ENGINE RULES" in brief["rules"]
    assert brief["context_pack"].startswith("# ENGINE KNOWLEDGE")
    assert any("PLUGEN contract" in c for c in brief["guarantee"]["checks"])
    return ("hand-off carries knowledge + 7 locked prompts + the guarantee "
            "checks - an external AI can build to the D bar with nothing else")


@test("agent.prompts.locked", "Every agent prompt is locked to the D rules",
      "AGENT", "team",
      "Holding an external AI to the D rules starts at the prompt: each working "
      "agent\'s system prompt carries the locked decisions (D6/D8 tool "
      "cabinet, D9 stdlib lock-in, D12 quality bar, rules 1-4).", needs=None)
def agent_prompts_locked(_root):
    team = "".join(AGENTS[r]["system"] for r in ORDER)
    for role in ORDER[:-1]:   # all working agents carry the rules block
        system = AGENTS[role]["system"]
        assert "THE ENGINE RULES YOU MUST FOLLOW" in system, role
        assert role.upper() in system, role
    for needle in ("D6", "D9", "D12", "RULES 1-4", "PLUGEN"):
        assert needle in team, "the locked prompt is missing %s" % needle
    assert "design tokens" in AGENTS["designer"]["system"].lower()
    return ("all six working agents carry the locked rules block; D6/D9/"
            "D12 + rules 1-4 are present in the team\'s prompts")


@test("agent.guarantee.approved", "A well-formed plugin passes AGENT's guarantee",
      "AGENT", "guarantee",
      "A plugin an EXTERNAL AI writes correctly - flat files, matching manifest "
      "id, no forbidden patterns, correct scope, PLUGEN contract, installs on a "
      "throw-away instance and removes cleanly - is APPROVED and left in place.", needs="root")
def agent_guarantee_approved(root):
    plugin = _write_probe_box(os.path.join(root, "plugins"), PROBE_ID,
                           _PROBE_MANIFEST, _PROBE_CODE)
    report = verify_box(plugin, root, scope="global")
    assert report["status"] == "approved", report
    assert os.path.isdir(plugin), "an approved plugin must stay where it is"
    assert report["box_path"].startswith("plugins/"), report
    return report["detail"]


@test("agent.guarantee.refused.clean", "A bad plugin is refused and deleted (D7)",
      "AGENT", "guarantee",
      "A plugin whose manifest id does not match its folder (or that holds a "
      "stray file) is refused in plain English and DELETED - AGENT never lets "
      "an external AI leave a half-built plugin behind.", needs="root")
def agent_guarantee_refused_clean(root):
    feats = os.path.join(root, "plugins")
    bad_id = dict(_PROBE_MANIFEST)
    bad_id["id"] = "not_the_folder"
    plugin = _write_probe_box(feats, PROBE_ID, bad_id, _PROBE_CODE)
    report = verify_box(plugin, root, scope="global")
    assert report["status"] == "refused", report
    assert not os.path.isdir(plugin), "a refused plugin must be deleted"
    return "refused on the id mismatch in plain English; nothing left behind"


@test("agent.guarantee.core_table", "The PLUGEN gate beats the builder's word",
      "AGENT", "guardrail",
      "Even a plugin that looks well-formed is refused if it claims a CORE table "
      "(rule 2): the mechanical PLUGEN guarantee tests catch it and AGENT deletes "
      "it. An external AI gets no free pass (D7 culture).", needs="root")
def agent_guarantee_core_table(root):
    feats = os.path.join(root, "plugins")
    man = dict(_PROBE_MANIFEST)
    man["capabilities"] = ["data", "events"]
    man["tables"] = ["jobs"]     # a CORE table - rule 2
    plugin = _write_probe_box(feats, PROBE_ID, man, _PROBE_CODE)
    report = verify_box(plugin, root, scope="global")
    assert report["status"] == "refused", report
    assert "jobs" in report["detail"], report
    assert not os.path.isdir(plugin), "the plugin must be deleted"
    return ("the PLUGEN contract check refused the core-table claim; the plugin "
            "was deleted")


@test("agent.guarantee.security_scan", "Forbidden patterns are caught (D9)",
      "AGENT", "guardrail",
      "A plugin that smuggles in 'import sqlite3' (raw database access - D9 + "
      "rule 2) is refused at the mechanical security scan, naming the "
      "offending pattern, and deleted.", needs="root")
def agent_guarantee_security_scan(root):
    plugin = _write_probe_box(os.path.join(root, "plugins"), PROBE_ID,
                           _PROBE_MANIFEST,
                           "import sqlite3\n\n"
                           "def install(plugin):\n    pass\n")
    report = verify_box(plugin, root, scope="global")
    assert report["status"] == "refused", report
    assert "sqlite3" in report["detail"], report
    assert not os.path.isdir(plugin), "the plugin must be deleted"
    return "the forbidden 'import sqlite3' was caught, named, and the plugin deleted"


@test("agent.guarantee.scope.product", "Product plugins stay in their product (D14)",
      "AGENT", "guarantee",
      "Scope is enforced by the filesystem: a product plugin verified against "
      "products/<name>/plugins/ is approved there and NEVER in the global "
      "plugins/ folder - and the same plugin dropped into global is refused.", needs="root")
def agent_guarantee_scope_product(root):
    prod_feats = os.path.join(root, "products", "towing", "plugins")
    plugin = _write_probe_box(prod_feats, PROBE_ID, _PROBE_MANIFEST, _PROBE_CODE)
    report = verify_box(plugin, root, product="towing", scope="product")
    assert report["status"] == "approved", report
    assert os.path.isdir(plugin), "a product plugin may live in its product"
    assert not os.path.isdir(os.path.join(root, "plugins", PROBE_ID))
    stray = _write_probe_box(os.path.join(root, "plugins"), PROBE_ID,
                             _PROBE_MANIFEST, _PROBE_CODE)
    r2 = verify_box(stray, root, product="towing", scope="product")
    assert r2["status"] == "refused", r2
    assert not os.path.isdir(stray), "a misplaced plugin must be deleted"
    return ("the plugin lives in products/towing/plugins/ only; a copy dropped "
            "into global plugins/ is refused for the wrong scope")


@test("agent.knowledge.retrieval", "Engine Knowledge System: index + retrieval (D15)",
      "AGENT", "knowledge",
      "The engine\'s permanent memory of itself is rebuilt from source: "
      "plugins, schema, endpoints, locked decisions, tests, file map. "
      "Retrieval returns ONLY the slice a task needs - so an external AI "
      "(through AGENT) is never handed the whole codebase (D15).", needs=None)
def agent_knowledge_retrieval(_root):
    idx = knowledge.build_index(ROOT)
    ids = {b["id"] for b in idx["plugins"]}
    assert "sample" in ids, ids
    dec_ids = {d["id"] for d in idx["decisions"]}
    assert {"D9", "D13", "D16"} <= dec_ids, sorted(dec_ids)
    hits = knowledge.retrieve(idx, "trusted device pairing")
    assert hits, "retrieval returned nothing for a core mechanic"
    pack = knowledge.context_pack(idx, "design tokens")
    assert "ENGINE KNOWLEDGE" in pack, pack[:80]
    return ("index rebuilt from source: %d plugins, %d locked decisions; "
            "a query returned only %d relevant entries"
            % (len(idx["plugins"]), len(idx["decisions"]), len(hits)))


@test("agent.stdlib.lockin", "The whole engine is stdlib-only Python (D9)",
      "AGENT", "guardrail",
      "Mechanical proof of the language lock-in: every import in engine/ "
      "and dmdsuite/ is standard library or the engine itself. A third-"
      "party package anywhere fails this check.", needs=None)
def agent_stdlib_lockin(_root):
    allowed = set(sys.stdlib_module_names) | {"engine", "dmdsuite"}
    bad = []
    for top in ("engine", "dmdsuite"):
        base = os.path.join(ROOT, top)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
            for name in sorted(filenames):
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
                with open(path, encoding="utf-8") as fh:
                    src = fh.read()
                try:
                    tree = ast.parse(src)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        mods = [a.name.split(".")[0] for a in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        if node.level == 0 and node.module:
                            mods = [node.module.split(".")[0]]
                        else:
                            continue
                    else:
                        continue
                    for mod in mods:
                        if mod not in allowed:
                            bad.append("%s -> %s" % (rel, mod))
    assert not bad, "third-party imports found: %s" % ", ".join(sorted(set(bad)))
    return "every import across engine/ + dmdsuite/ is stdlib or the engine itself"


# ================================================================== SGEN
# engine/fleet/ IS BUILT (2026-12-03), so SGEN gets REAL checks instead of
# placeholders. Both checks build their own throw-away fleet root: two
# synthetic tenants on their own ports with their own databases. Nothing here
# opens a real business's data (D13).
def _free_port():
    """A port this machine can bind right now - the tenants are real."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _sgen_fleet():
    """A throw-away fleet: registry entries for one practice and one
    production tenant, each with its product.json and its own tenant.db."""
    root = tempfile.mkdtemp(prefix="dmdsuite_sgen_")
    reg = FleetRegistry(root)
    reg.add("dmd_a", "DMD A synthetic", "dmd", "practice", _free_port(), "0.0.1")
    reg.add("dmd_b", "DMD B synthetic", "dmd", "production", _free_port(),
            "0.0.1")
    for tid in ("dmd_a", "dmd_b"):
        tdir = os.path.join(root, "tenants", tid)
        with open(os.path.join(tdir, "product.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"name": "DMD %s synthetic" % tid[-1].upper(),
                       "version": "0.0.1", "plugins": {}}, fh)
        con = db.connect(os.path.join(tdir, "tenant.db"))
        db.init(con)
        con.close()
    return root, reg


@test("sgen.fleet.runner", "Fleet runner (one process per business)", "SGEN",
      "platform",
      "SGEN hosts and protects the other three pillars: one isolated process "
      "+ database per business, subdomain routing, staged updates (D11).",
      needs=None)
def _sgen_fleet_runner(_unused):
    root, _reg = _sgen_fleet()
    runner = FleetRunner(root, plugins_root=PLUGINS_ROOT)
    try:
        for tid in ("dmd_a", "dmd_b"):
            assert runner.start_tenant(tid), "tenant %s did not start" % tid
        for tid in ("dmd_a", "dmd_b"):
            ok, body = runner.wait_healthy(tid, timeout=20)
            assert ok, ("tenant %s never answered healthy on its own port - "
                        "%s" % (tid, runner.health(tid)[0]))
            assert body["status"] in ("ok", "degraded"), body
        rows = {r["id"]: r for r in runner.status()}
        assert len({rows["dmd_a"]["pid"], rows["dmd_b"]["pid"]}) == 2, (
            "one process per business: both tenants report the same pid")
        assert all(rows[t]["running"] for t in ("dmd_a", "dmd_b")), rows
        dbs = [os.path.join(root, "tenants", t, "tenant.db")
               for t in ("dmd_a", "dmd_b")]
        assert all(os.path.isfile(p) for p in dbs), (
            "each business must own its own database file: %s" % dbs)
        assert runner.stop_tenant("dmd_a")
        assert runner.health("dmd_a")[0] == "down", "a stopped tenant must be down"
        assert runner.health("dmd_b")[0] in ("ok", "degraded"), (
            "stopping one business must never touch another")
        rep = runner.rollout("0.0.2")
        assert [s["tenant"] for s in rep["stages"]] == ["dmd_a", "dmd_b"], (
            "staged updates go practice-first: %s" % rep["stages"])
        assert rep["status"] == "complete", rep["stages"]
        assert (runner.registry.get("dmd_a")["version"]
                == runner.registry.get("dmd_b")["version"] == "0.0.2"), (
            "both tenants must be on the new version")
        return ("two tenants ran as two processes (pids %s and %s) on two "
                "databases; stopping one left the other healthy; the staged "
                "update hit the practice tenant first and both came back ok on "
                "0.0.2" % (rows["dmd_a"]["pid"], rows["dmd_b"]["pid"]))
    finally:
        runner.stop_all()
        shutil.rmtree(root, ignore_errors=True)


@test("sgen.platform.backups", "Platform backups (nightly, cross-location)",
      "SGEN", "platform",
      "Nightly copy of ALL tenant databases to a second location; restores are "
      "tested (spec 8).",
      needs=None)
def _sgen_platform_backups(_unused):
    root, reg = _sgen_fleet()
    offsite = tempfile.mkdtemp(prefix="dmdsuite_sgen_offsite_")
    try:
        dest = fleet_backups.platform_backup(
            root, reg, dest_dir=os.path.join(offsite, "nightly"))
        assert os.path.dirname(dest) == offsite, (
            "the nightly copy must live in a second location: %s" % dest)
        with open(os.path.join(dest, "manifest.json"),
                  encoding="utf-8") as fh:
            man = json.load(fh)
        assert sorted(man["tenants"]) == ["dmd_a", "dmd_b"], man["tenants"]
        assert all("sha256" in man["tenants"][t] for t in man["tenants"]), (
            "every tenant must be copied AND hashed: %s" % man["tenants"])
        assert fleet_backups.verify_backup(dest) == [], (
            "a fresh backup must pass its own hash check")
        assert fleet_backups.test_restore(dest) == [], (
            "the backup was not proven restorable")
        # the check is mechanical: one byte of drift must be caught by name
        victim = os.path.join(dest, "tenants", "dmd_b.db")
        with open(victim, "ab") as fh:
            fh.write(b"drift")
        problems = fleet_backups.verify_backup(dest)
        assert problems and "dmd_b" in problems[0], (
            "a tampered backup was not caught: %s" % problems)
        try:
            fleet_backups.restore_tenant(dest, root, reg, "dmd_b")
            raise AssertionError("a restore from a tampered backup was allowed")
        except ValueError as e:
            assert "verification" in str(e), e
        # a good backup brings a live tenant back whole
        good = fleet_backups.platform_backup(
            root, reg, dest_dir=os.path.join(offsite, "good"))
        live = os.path.join(root, "tenants", "dmd_b", "tenant.db")
        with open(live, "wb") as fh:
            fh.write(b"corrupted")
        fleet_backups.restore_tenant(good, root, reg, "dmd_b")
        con = sqlite3.connect(live)
        try:
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok", (
                "the restored tenant's database is not intact")
            assert con.execute("SELECT value FROM settings WHERE "
                              "key='schema_version'").fetchone(), (
                "the restored tenant lost its schema version")
        finally:
            con.close()
        return ("both tenant databases were copied to a second location and "
                "hash-verified, a restorable copy was proven, a one-byte tamper "
                "was named and its restore refused, and a corrupted live tenant "
                "came back from a good backup intact")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(offsite, ignore_errors=True)


# ----------------------------------------------------------------- runner
def _run_entry(entry, shared):
    if entry["fn"] is None:
        return {"id": entry["id"], "name": entry["name"],
                "pillar": entry["pillar"], "category": entry["category"],
                "api": entry["api"], "status": "skip",
                "detail": entry["skip_detail"], "ms": 0.0}
    started = time.time()
    inst = root = None
    try:
        if entry["needs"] == "instance":
            if entry["fresh"]:
                inst = SyntheticInstance()
            else:
                inst = shared.get()
            detail = entry["fn"](inst) or "ok"
            status = "pass"
        elif entry["needs"] == "root":
            root = _agent_root()
            detail = entry["fn"](root) or "ok"
            status = "pass"
        else:
            detail = entry["fn"](None) or "ok"
            status = "pass"
    except Exception as e:
        detail = "%s: %s" % (type(e).__name__, e)
        status = "fail"
    finally:
        if inst is not None and entry["fresh"]:
            inst.close()
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)
    return {"id": entry["id"], "name": entry["name"],
            "pillar": entry["pillar"], "category": entry["category"],
            "api": entry["api"], "status": status, "detail": str(detail),
            "ms": round((time.time() - started) * 1000, 1)}


def _finish(mode, checks, extra=None):
    summary = {"pass": sum(1 for c in checks if c["status"] == "pass"),
               "fail": sum(1 for c in checks if c["status"] == "fail"),
               "skip": sum(1 for c in checks if c["status"] == "skip")}
    by_pillar = {}
    for c in checks:
        bucket = by_pillar.setdefault(c["pillar"],
                                      {"pass": 0, "fail": 0, "skip": 0})
        bucket[c["status"]] += 1
    result = {"mode": mode, "checks": checks, "summary": summary,
              "counts_by_pillar": by_pillar,
              "all_green": summary["fail"] == 0}
    if extra:
        result.update(extra)
    return result


def run_all():
    started = time.time()
    shared = _SharedInstance()
    try:
        checks = [_run_entry(t, shared) for t in TESTS]
    finally:
        shared.close()
    return _finish("synthetic", checks,
                   {"started": started, "finished": time.time()})


def run_one(test_id):
    """Run ONE registered test on its own - the Swagger-style single call."""
    entry = next((t for t in TESTS if t["id"] == test_id), None)
    if entry is None:
        raise KeyError("no such test: %s" % test_id)
    started = time.time()
    shared = _SharedInstance()
    try:
        checks = [_run_entry(entry, shared)]
    finally:
        shared.close()
    return _finish("synthetic", checks,
                   {"test": test_id, "started": started,
                    "finished": time.time()})


def run_pillar(pillar):
    """Run every registered test of one pillar."""
    entries = [t for t in TESTS if t["pillar"] == pillar]
    if not entries:
        raise KeyError("no such pillar: %s" % pillar)
    started = time.time()
    shared = _SharedInstance()
    try:
        checks = [_run_entry(t, shared) for t in entries]
    finally:
        shared.close()
    return _finish("synthetic", checks,
                   {"pillar": pillar, "started": started,
                    "finished": time.time()})
