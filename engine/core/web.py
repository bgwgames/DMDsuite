"""Core web layer: JSON API with 2FA sign-in and permission-gated routes.
The full office/driver/owner/support UI shell arrives in a later phase."""
import json
import re
import secrets
import time

import os

from urllib.parse import unquote_plus

from . import (auth, backups, chat, db, devices, drivers, health, jobs, perms,
               schedule, vehicles)

class NotFound(Exception):
    pass


class FeatureCallContext:
    """What a plugin's own API route receives.

    The plugin gets the signed-in user, the request body and its own guarded
    toolkit (con/bus are the Plugin Engine's guarded copies, so the plugin
    still cannot reach outside what its manifest declared).
    """

    def __init__(self, environ, con, bus, user, route):
        self.user = user
        self.con = con
        self.bus = bus
        self.plugin = route["plugin"]
        self.method = environ.get("REQUEST_METHOD", "GET")
        self.params = route.get("params", {})
        self.query = dict(p.split("=", 1) for p in
                          environ.get("QUERY_STRING", "").split("&") if "=" in p)
        self._environ = environ
        self._body = None

    @property
    def q(self):
        """The query string PERCENT-DECODED: what a browser actually typed -
        a search with spaces, a file path with slashes. Decoding lives in the
        core so a plugin never needs parsing or network code of its own
        (D9 + D6: the ENGINE does the shared work, the plugin asks for a tool)."""
        pairs = {}
        for item in self._environ.get("QUERY_STRING", "").split("&"):
            if "=" not in item:
                continue
            key, value = item.split("=", 1)
            pairs[unquote_plus(key)] = unquote_plus(value)
        return pairs

    @property
    def data(self):
        if self._body is None:
            try:
                length = int(self._environ.get("CONTENT_LENGTH") or 0)
            except (TypeError, ValueError):
                length = 0
            self._body = (json.loads(self._environ["wsgi.input"].read(length).decode() or "{}")
                          if length > 0 else {})
        return self._body

def _token(environ):
    header = environ.get("HTTP_AUTHORIZATION", "")
    return header[7:] if header.startswith("Bearer ") else None

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


_OFFICEDASH_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "manifest.webmanifest": "application/manifest+json",
    "tokens.json": "application/json",
}


def _read_ui(filename):
    """The customer-facing pages live next to run.py; serving them from the
    engine keeps the app same-origin (no CORS) when opened in a browser."""
    try:
        with open(os.path.join(_PROJECT_ROOT, filename), "rb") as fh:
            return fh.read()
    except OSError:
        return None


def make_app(con, bus, mailer=None, data_dir=None, plugin_routes=None,
             plugin_panels=None, platform_token=None):
    if data_dir is None:
        db_file = con.execute("PRAGMA database_list").fetchone()[2]
        data_dir = os.path.dirname(os.path.abspath(db_file))

    def application(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET")
        query = dict(p.split("=", 1) for p in environ.get("QUERY_STRING", "").split("&") if "=" in p)
        def body_in():
            # Real HTTP clients always send Content-Length; reading exactly
            # that many bytes is what keeps the socket from blocking. Test
            # harnesses that omit it get the full in-memory stream instead.
            length = environ.get("CONTENT_LENGTH")
            raw = (environ["wsgi.input"].read(int(length)) if length
                   else environ["wsgi.input"].read())
            return json.loads(raw.decode() or "{}")

        def ok(obj):
            start_response("200 OK",
                           [("Content-Type", "application/json"),
                            ("Access-Control-Allow-Origin", "*"),
                            ("Access-Control-Allow-Headers", "Authorization, Content-Type"),
                            ("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")])
            return [json.dumps(obj).encode()]

        # Browser CORS: the Office app may be opened straight from a file
        # (file:// = null origin) or from this engine; either way the JSON
        # door answers the preflight instead of the browser blocking it.
        if method == "OPTIONS" and path.startswith("/api/"):
            start_response("204 No Content",
                           [("Access-Control-Allow-Origin", "*"),
                            ("Access-Control-Allow-Headers", "Authorization, Content-Type"),
                            ("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS"),
                            ("Access-Control-Max-Age", "600")])
            return [b""]

        # --- the customer UIs, served same-origin so a browser can open
        # them with no CORS and no second server (D3a/D3 website) ----------
        # OFFICEdash (D22): the customer dashboard lives in saas/officedash/
        # and is served same-origin from here - one shell for every office,
        # pages built from the JSON door. The old ui/office_app.html
        # prototype is superseded (kept only as a reference, never served).
        if method == "GET" and (path == "/office" or path.startswith("/office/"
                           ) or path in ("/office.html", "/office_app.html")):
            sub = "index.html" if path in ("/office", "/office.html",
                                           "/office_app.html") else path[len("/office/"):]
            if sub and ".." not in sub and "\\" not in sub and ":" not in sub:
                blob = _read_ui(os.path.join("saas", "officedash", sub))
                if blob is not None:
                    ctype = _OFFICEDASH_TYPES.get(sub, "application/octet-stream")
                    start_response("200 OK",
                                   [("Content-Type", ctype),
                                    ("Cache-Control", "no-store")])
                    return [blob]
        if path in ("/website", "/site") and method == "GET":
            page = _read_ui("dmdsuite_website.html")
            if page:
                start_response("200 OK",
                               [("Content-Type", "text/html; charset=utf-8"),
                                ("Cache-Control", "no-store")])
                return [page]

        # --- open routes (no sign-in) -----------------------------------
        if (platform_token and path == "/api/diagnostics" and method == "GET"
                and environ.get("HTTP_X_SGEN_PLATFORM", "")
                and secrets.compare_digest(
                    environ["HTTP_X_SGEN_PLATFORM"], platform_token)):
            # Platform service route: the fleet gateway presents this
            # tenant's own token (issued by the registry, handed to the
            # process via env) to read diagnostics without a customer
            # session. The token is per-tenant, so it opens nothing on
            # any other business.
            return ok(health.diagnose(con, data_dir))
        if path == "/api/health":
            feats = [r["id"] for r in con.execute(
                "SELECT id FROM installed_features ORDER BY id")]
            return ok({"status": "ok",
                       "schema_version": db.get_setting(con, "schema_version"),
                       "plugins": feats})
        if path == "/api/auth/signin" and method == "POST":
            data = body_in()
            token = auth.sign_in(con, bus, data.get("username", ""),
                                 data.get("password", ""), data.get("code", ""))
            return ok({"token": token})
        if path == "/api/pair" and method == "POST":
            # Tablets pair BEFORE any sign-in: identity is the device id.
            # The code may have been issued for a VEHICLE (van tablet) or a
            # USER (the device then acts as that person - no password needed).
            data = body_in()
            try:
                target_type, target_id = devices.pair_device(
                    con, bus, data.get("code", ""), data.get("tablet_id", ""),
                    label=data.get("label"))
            except (devices.DeviceError, vehicles.PairingError) as e:
                start_response("400 Bad Request", [("Content-Type", "application/json")])
                return [json.dumps({"error": str(e)}).encode()]
            if target_type == "vehicle":
                return ok({"target_type": "vehicle", "vehicle_id": target_id})
            row = con.execute("SELECT username FROM users WHERE id=?", (target_id,)).fetchone()
            return ok({"target_type": "user",
                       "username": row["username"] if row else None})

        # --- trusted-device routes ------------------------------------------
        # A device paired to a USER acts as that person (exactly their
        # permissions). A device paired to a VEHICLE gets the scoped /api/t/*
        # van routes. No password is ever typed on a paired device, and the
        # owner can unpair any device at any time (POST /api/devices/<id>/unpair).
        tablet_id = environ.get("HTTP_X_TABLET_ID", "")
        user = None
        if tablet_id:
            binding = devices.resolve(con, tablet_id)
            if binding and binding[0] == "user":
                user = con.execute("SELECT * FROM users WHERE id=?", (binding[1],)).fetchone()
        if path.startswith("/api/t/") and user is None:
            vehicle = vehicles.tablet_for(con, tablet_id) if tablet_id else None
            if vehicle is None:
                start_response("403 Forbidden", [("Content-Type", "application/json")])
                return [b'{"error":"this tablet is not paired"}']
            vid = vehicle["id"]
            try:
                if path == "/api/t/jobs" and method == "GET":
                    return ok([dict(r) for r in con.execute(
                        "SELECT id,title,status FROM jobs WHERE vehicle_id=? ORDER BY id", (vid,))])
                m = re.fullmatch(r"/api/t/jobs/(\d+)", path)
                if m and method == "PUT":
                    row = con.execute("SELECT 1 FROM jobs WHERE id=? AND vehicle_id=?",
                                      (int(m.group(1)), vid)).fetchone()
                    if row is None:
                        raise NotFound()
                    data = body_in()
                    jobs.set_status(con, bus, int(m.group(1)), data.get("status", ""))
                    return ok({"ok": True})
                if path == "/api/t/chat" and method == "GET":
                    return ok(chat.recent(con, vid))
                if path == "/api/t/chat" and method == "POST":
                    data = body_in()
                    mid = chat.send(con, bus, "van:%s" % vehicle["code"], vid,
                                    data.get("body", ""))
                    return ok({"message_id": mid})
                if path == "/api/t/shifts" and method == "GET":
                    rows = con.execute(
                        "SELECT s.* FROM shifts s JOIN drivers d ON d.id=s.driver_id "
                        "WHERE d.vehicle_id=? AND s.ends>=? ORDER BY s.starts",
                        (vid, time.time())).fetchall()
                    return ok([dict(r) for r in rows])
            except NotFound:
                start_response("404 Not Found", [("Content-Type", "application/json")])
                return [b'{"error":"not found"}']
        # --- everything else needs a valid identity (device or session) ----
        if user is None:
            user = auth.current_user(con, _token(environ))
        if user is None:
            start_response("401 Unauthorized",
                           [("Content-Type", "application/json"),
                            ("Access-Control-Allow-Origin", "*")])
            return [b'{"error":"sign in required"}']
        can = lambda p: perms.has_perm(con, user["id"], p)

        try:
            if path == "/api/me" and method == "GET":
                return ok({"username": user["username"], "name": user["name"],
                           "role": user["role"],
                           "permissions": perms.permissions_for(con, user["id"])})
            m = re.fullmatch(r"/api/vehicles/(\d+)/pairing-code", path)
            if path == "/api/vehicles" and method == "POST" and can("vehicles.manage"):
                data = body_in()
                vid = vehicles.create_vehicle(con, bus, data.get("name", "Vehicle"))
                return ok({"vehicle_id": vid})
            if path == "/api/vehicles" and method == "GET" and can("jobs.view"):
                # pairing lives in the devices table (trusted device pairing),
                # so the vehicle list reports the device bound to each van.
                return ok([dict(r) for r in con.execute(
                    "SELECT v.id, v.name, v.code, "
                    "(SELECT d.device_id FROM devices d "
                    "WHERE d.target_type='vehicle' AND d.target_id=v.id "
                    "AND d.active=1) AS paired_device "
                    "FROM vehicles v ORDER BY v.id")])
            if m and method == "POST" and can("vehicles.pair"):
                return ok({"code": vehicles.make_pairing_code(con, bus, int(m.group(1)))})
            if path == "/api/drivers" and method == "POST" and can("drivers.manage"):
                data = body_in()
                did = drivers.create_driver(con, bus, data.get("name", "Driver"),
                                            data.get("vehicle_id"))
                return ok({"driver_id": did})
            if path == "/api/drivers" and method == "GET" and can("jobs.view"):
                return ok(drivers.list_drivers(con))
            if path == "/api/jobs" and method == "GET" and can("jobs.view"):
                return ok([dict(r) for r in con.execute(
                    "SELECT id,title,status FROM jobs ORDER BY id")])
            if path == "/api/jobs" and method == "POST" and can("jobs.create"):
                data = body_in()
                return ok({"job_id": jobs.create_job(con, bus, data.get("title", "Untitled"))})
            m = re.fullmatch(r"/api/jobs/(\d+)", path)
            if m and method == "PUT" and can("jobs.assign"):
                data = body_in()
                jobs.set_status(con, bus, int(m.group(1)), data.get("status", ""))
                return ok({"ok": True})
            if path == "/api/shifts" and method == "POST" and can("schedule.manage"):
                data = body_in()
                sid = schedule.add_shift(con, bus, data["driver_id"],
                                         float(data["starts"]), float(data["ends"]))
                return ok({"shift_id": sid})
            if path == "/api/shifts" and method == "GET" and can("schedule.view"):
                return ok(schedule.upcoming(con, int(query.get("driver", "0"))))
            if path == "/api/chat" and method == "POST" and can("chat.use"):
                data = body_in()
                mid = chat.send(con, bus, user["username"],
                                int(data["vehicle_id"]), data.get("body", ""))
                return ok({"message_id": mid})
            if path == "/api/chat" and method == "GET" and can("chat.use"):
                return ok(chat.recent(con, int(query.get("vehicle", "0"))))
            if path == "/api/diagnostics" and method == "GET" and can("settings.manage"):
                return ok(health.diagnose(con, data_dir))
            if path == "/api/backups" and method == "POST" and can("settings.manage"):
                path_out = backups.create_backup(con, data_dir, bus)
                return ok({"backup": os.path.basename(path_out)})
            if path == "/api/backups" and method == "GET" and can("settings.manage"):
                return ok(backups.list_backups(data_dir))
            if path == "/api/device-code" and method == "POST":
                # self-service: pair a device to YOUR OWN account
                return ok({"code": devices.make_pairing_code(con, bus, "user", user["id"])})
            m = re.fullmatch(r"/api/users/(\d+)/pairing-code", path)
            if m and method == "POST" and can("users.manage"):
                # owner action: issue a code to pair a device to a staff member
                return ok({"code": devices.make_pairing_code(con, bus, "user", int(m.group(1)))})
            if path == "/api/devices" and method == "GET" and can("users.manage"):
                return ok(devices.list_devices(con))
            m = re.fullmatch(r"/api/devices/([^/]+)/unpair", path)
            if m and method == "POST" and can("users.manage"):
                gone = devices.unpair_device(con, bus, m.group(1))
                if not gone:
                    raise NotFound()
                return ok({"ok": True})
            # --- the plugin desk: any plugin can register its own API routes ---
            # Core never knows what a plugin does; it only asks the Plugin
            # Engine whether some plugin registered this path, then enforces the
            # permission that plugin declared before calling it.
            if plugin_panels is not None and path == "/api/panels":
                return ok(plugin_panels.describe())
            if plugin_routes is not None:
                route = plugin_routes.resolve(path, method)
                if route:
                    if not can(route["permission"]):
                        start_response("403 Forbidden",
                                       [("Content-Type", "application/json")])
                        return [json.dumps({"error": "your role cannot use %s"
                                          % route["permission"]}).encode()]
                    ctx = FeatureCallContext(
                        environ,
                        route.get("con") or con,   # the plugin's own guard
                        route.get("bus") or bus,
                        user, route)
                    result = route["handler"](ctx)
                    if (isinstance(result, dict) and result.get("error")
                            and len(result) <= 2):
                        # a plugin that REPORTS an error field with a value (and
                        # nothing else) is refusing; a plugin whose payload merely
                        # carries "error": null - DMDagent's answer rows do -
                        # is answering normally.
                        start_response("400 Bad Request",
                                       [("Content-Type", "application/json")])
                        return [json.dumps(result).encode()]
                    return ok(result)
        except (ValueError, devices.DeviceError, vehicles.PairingError) as e:
            start_response("400 Bad Request", [("Content-Type", "application/json")])
            return [json.dumps({"error": str(e)}).encode()]

        start_response("404 Not Found", [("Content-Type", "application/json")])
        return [b'{"error":"not found"}']

    # wrap for auth errors + unexpected failures
    def guarded(environ, start_response):
        try:
            return application(environ, start_response)
        except auth.AuthError as e:
            start_response("403 Forbidden", [("Content-Type", "application/json")])
            return [json.dumps({"error": str(e)}).encode()]
        except Exception as e:
            start_response("500 Internal Server Error", [("Content-Type", "application/json")])
            return [json.dumps({"error": str(e)}).encode()]
    return guarded
