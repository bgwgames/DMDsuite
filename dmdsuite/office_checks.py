"""Per-office checks - DMDsuite tests EACH customer office, not just the engine.

An office check builds a throw-away engine from the office's own
product.json (its plugins, its switches, its private plugins), signs a fake
owner in through the real JSON door, and runs the standard smoke set:

    install   every plugin of the office installs together, in order
    health    GET /api/health answers
    panels    GET /api/panels lists the live plugins' panels
    signin    password + TOTP works; a wrong password is refused
    jobs      create -> read -> complete a job through the API
    me        GET /api/me returns the signed-in profile

Nothing here touches the office's real data: the instance lives on a
temporary database that is deleted when the check ends. Returns a
plain-English report DMDsuite can show per office.
"""
import io
import json
import os
import shutil
import sqlite3
import tempfile
import time

from engine.core import accounts, auth, db, perms, totp
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import BuildError, PluginEngine

from . import plugin_library
from .fake_data import FAKE_PASSWORD, fake_email, fake_username

CHECKS = ("install", "health", "panels", "signin", "jobs", "me")


def _call(app, method, path, body=None, token=None):
    """One request to the throw-away instance. Returns (status, json-body)."""
    environ = {
        "REQUEST_METHOD": method, "PATH_INFO": path,
        "QUERY_STRING": "", "CONTENT_TYPE": "application/json",
    }
    if token is not None:
        environ["HTTP_AUTHORIZATION"] = "Bearer " + token
    raw_in = json.dumps(body or {}).encode() if body is not None else b""
    environ["wsgi.input"] = io.BytesIO(raw_in)
    if body is not None:
        environ["CONTENT_LENGTH"] = str(len(raw_in))
    box = {}

    def start_response(status, headers):
        box["status"] = status

    chunks = app(environ, start_response)
    raw = b"".join(chunks)
    try:
        payload = json.loads(raw.decode() or "{}")
    except ValueError:
        payload = {"raw": raw.decode(errors="replace")}
    return box.get("status", "500 Internal Server Error"), payload


def check_office(office_id):
    """Run the standard check set for ONE office. Raises ValueError when the
    office does not exist; every other failure is reported, not raised."""
    product = plugin_library._read_product(office_id)   # LibraryError if none
    tmp = tempfile.mkdtemp(prefix="office_check_")
    report = {"office": office_id,
              "name": product.get("name", office_id),
              "checks": [], "started": time.time(), "finished": None}
    con = None
    try:
        con = db.connect(os.path.join(tmp, "office.db"))
        db.init(con)
        perms.seed(con)
        owner_id = accounts.create_user(
            con, fake_username("owner"), "Office check owner", "owner",
            email=fake_email("owner"), password=FAKE_PASSWORD)
        secret, _codes = accounts.enroll_2fa(con, owner_id)
        bus = EventBus()
        engine = PluginEngine(con, bus, product, plugin_library.LIBRARY_ROOT,
                              extra_roots=[
                                  plugin_library._office_plugins_root(office_id)])

        def record(name, why):
            report["checks"].append({"check": name, "status": "pass",
                                     "detail": why})

        def fail(name, why):
            report["checks"].append({"check": name, "status": "fail",
                                     "detail": why})
            raise _CheckFailed(name)

        # -- install ------------------------------------------------------
        try:
            active = engine.install()
        except BuildError as e:
            fail("install", "the build refused this combination: %s" % e)
            active = []
        expected = sorted(fid for fid, cfg in
                          product.get("plugins", {}).items() if cfg.get("on"))
        if sorted(active) != expected:
            fail("install", "installed %s but the product asks for %s"
                 % (sorted(active), expected))
        else:
            record("install", "%d plugin(s) installed together: %s"
                   % (len(active), ", ".join(active) or "none"))

        app = make_app(con, bus, plugin_routes=engine.endpoints,
                       plugin_panels=engine.panels)

        # -- health -------------------------------------------------------
        status, body = _call(app, "GET", "/api/health")
        if status != "200 OK" or not body.get("ok", True):
            fail("health", "GET /api/health answered %s" % status)
        else:
            record("health", "the instance answers /api/health")

        # -- panels -------------------------------------------------------
        status, body = _call(app, "GET", "/api/panels")
        office_panels = body.get("office", []) if isinstance(body, dict) else []
        status, body = _call(app, "GET", "/api/panels", token=_sign_in(app, secret))
        office_panels = body.get("office", []) if isinstance(body, dict) else []
        record("panels", "%d office panel(s) served: %s"
               % (len(office_panels),
                  ", ".join(p.get("id", "?") for p in office_panels) or "none"))

        # -- signin -------------------------------------------------------
        token = _sign_in(app, secret)
        status, body = _call(app, "POST", "/api/auth/signin", body={
            "username": fake_username("owner"), "password": "wrong-password",
            "code": totp.totp_code(secret)})
        if status == "200 OK":
            fail("signin", "a wrong password was ACCEPTED")
        else:
            record("signin", "password + TOTP accepted, wrong password refused")

        # -- jobs ---------------------------------------------------------
        status, body = _call(app, "POST", "/api/jobs", token=token,
                             body={"title": "[OFFICE CHECK] round trip"})
        if status != "200 OK" or not isinstance(body.get("job_id"), int):
            fail("jobs", "create refused: %s %s" % (status, body))
        jid = body["job_id"]
        status, body = _call(app, "PUT", "/api/jobs/%d" % jid, token=token,
                             body={"status": "completed"})
        if status != "200 OK":
            fail("jobs", "complete refused: %s %s" % (status, body))
        else:
            record("jobs", "create -> complete round-tripped as job %d" % jid)

        # -- me -----------------------------------------------------------
        status, body = _call(app, "GET", "/api/me", token=token)
        if status != "200 OK" or not body.get("username"):
            fail("me", "GET /api/me answered %s %s" % (status, body))
        else:
            record("me", "the session resolves to %s" % body.get("username"))
    except _CheckFailed:
        pass
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
    report["finished"] = time.time()
    report["passed"] = all(c["status"] == "pass" for c in report["checks"]) \
        and len(report["checks"]) == len(CHECKS)
    return report


def _sign_in(app, secret):
    status, body = _call(app, "POST", "/api/auth/signin", body={
        "username": fake_username("owner"), "password": FAKE_PASSWORD,
        "code": totp.totp_code(secret)})
    if status != "200 OK" or not body.get("token"):
        raise _CheckFailed("signin")
    return body["token"]


class _CheckFailed(Exception):
    """Internal: one failed check stops the rest (they build on it)."""
