"""SGEN - THE GATEWAY (decision D11): our front door.

Routes each customer to their own tenant process by SUBDOMAIN
(<tenant>.<domain>) or account routing (/a/<tenant>/...) - the TENANT
RULE means this process never opens a tenant's database itself, it only
forwards HTTP. It also hosts the Owner App and Support App on OUR side:
both are AGENT-built apps (Language Pile, D12 tokens) that talk to the engine
only through /api/fleet/* - and every cross-tenant action they cause is
logged.
"""
import http.client
import json
import os
import re
import urllib.request

from .backups import (list_backups, platform_backup, restore_tenant,
                      test_restore, verify_backup)
from .registry import log_action, read_actions, repo_root

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

_TENANT_ACTION = re.compile(r"^/api/fleet/tenants/([^/]+)/(start|stop)$")
_TENANT_DIAGS = re.compile(r"^/api/fleet/tenants/([^/]+)/diagnostics$")
_BACKUP_OP = re.compile(
    r"^/api/fleet/backups/([^/]+)/(verify|test-restore|restore)$")


def _file(start_response, app_dir, name, ctype):
    with open(os.path.join(STATIC, app_dir, name), "rb") as fh:
        data = fh.read()
    start_response("200 OK", [("Content-Type", ctype)])
    return [data]


def _not_found(start_response):
    start_response("404 Not Found", [("Content-Type", "application/json")])
    return [b'{"error":"not found"}']


def _proxy(runner, tenant_id, method, target_path, environ, start_response):
    """Forward one HTTP request to the tenant's own process."""
    entry = runner.registry.get(tenant_id)
    length = int(environ.get("CONTENT_LENGTH") or 0)
    body = environ["wsgi.input"].read(length) if length else b""
    headers = {}
    ctype = environ.get("CONTENT_TYPE")
    if ctype:
        headers["Content-Type"] = ctype
    auth = environ.get("HTTP_AUTHORIZATION")
    if auth:
        headers["Authorization"] = auth
    conn = http.client.HTTPConnection("127.0.0.1", entry["port"], timeout=10)
    try:
        conn.request(method, target_path, body=body or None,
                     headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
    finally:
        conn.close()
    start_response("%d %s" % (resp.status, resp.reason),
                   [("Content-Type",
                     resp.getheader("Content-Type", "application/json"))])
    return [payload]


def make_gateway_app(runner):
    registry = runner.registry
    root = runner.root

    def application(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET")

        def ok(obj, status="200 OK"):
            start_response(status, [("Content-Type", "application/json")])
            return [json.dumps(obj).encode()]

        def body_in():
            length = int(environ.get("CONTENT_LENGTH") or 0)
            raw = environ["wsgi.input"].read(length) if length else b""
            return json.loads(raw.decode() or "{}")

        # ------------------------------------------- Owner + Support apps
        if path in ("/owner", "/owner/"):
            return _file(start_response, "owner", "index.html",
                         "text/html; charset=utf-8")
        if path.startswith("/static/owner/"):
            name = os.path.basename(path)
            ctype = {"style.css": "text/css; charset=utf-8",
                     "app.js": "text/javascript; charset=utf-8"}.get(name)
            if not ctype:
                return _not_found(start_response)
            try:
                return _file(start_response, "owner", name, ctype)
            except OSError:
                return _not_found(start_response)
        if path in ("/support", "/support/"):
            return _file(start_response, "support", "index.html",
                         "text/html; charset=utf-8")
        if path.startswith("/static/support/"):
            name = os.path.basename(path)
            ctype = {"style.css": "text/css; charset=utf-8",
                     "app.js": "text/javascript; charset=utf-8"}.get(name)
            if not ctype:
                return _not_found(start_response)
            try:
                return _file(start_response, "support", name, ctype)
            except OSError:
                return _not_found(start_response)

        # ------------------------------------------------ fleet JSON API
        if path == "/api/fleet/status" and method == "GET":
            return ok({"tenants": runner.status(),
                       "backups": list_backups(root)})
        if path == "/api/fleet/actions" and method == "GET":
            return ok({"actions": read_actions(root, limit=100)})

        if path == "/api/fleet/backups/run" and method == "POST":
            dest = platform_backup(root, registry)
            problems = test_restore(dest)   # a backup counts only tested
            log_action(root, "platform_backup",
                       detail=os.path.basename(dest) + (
                           " - restore tested ok" if not problems
                           else " - PROBLEMS: %s" % "; ".join(problems)))
            return ok({"backup": os.path.basename(dest),
                       "restore_tested": not problems,
                       "problems": problems})
        m = _BACKUP_OP.match(path)
        if m and method == "POST":
            name, op = m.group(1), m.group(2)
            bdir = os.path.join(root, "backups", name)
            if not os.path.isdir(bdir):
                return ok({"error": "unknown backup '%s'" % name},
                          "404 Not Found")
            if op == "verify":
                problems = verify_backup(bdir)
                log_action(root, "backup_verify",
                           detail=name + (" - ok" if not problems
                                          else " - %s"
                                          % "; ".join(problems)))
                return ok({"ok": not problems, "problems": problems})
            if op == "test-restore":
                problems = test_restore(bdir)
                log_action(root, "backup_test_restore", detail=name,
                           actor="owner-app")
                return ok({"ok": not problems, "problems": problems})
            # restore: stop the tenant, write its db back, start it again
            data = body_in()
            tid = (data.get("tenant") or "").strip()
            if not tid:
                return ok({"error": "a tenant name is required"},
                          "400 Bad Request")
            try:
                runner.stop_tenant(tid)
                restore_tenant(bdir, root, registry, tid)
                runner.start_tenant(tid)
            except (KeyError, ValueError) as e:
                return ok({"error": str(e)}, "400 Bad Request")
            log_action(root, "backup_restore", tenant=tid,
                       detail="restored from %s" % name)
            return ok({"ok": True, "tenant": tid})

        if path == "/api/fleet/rollout" and method == "POST":
            version = (body_in().get("version") or "").strip()
            if not version:
                return ok({"error": "a version is required"},
                          "400 Bad Request")
            report = runner.rollout(version)
            log_action(root, "staged_rollout",
                       detail="version %s - %s" % (version, report["status"]))
            return ok(report)

        m = _TENANT_ACTION.match(path)
        if m and method == "POST":
            tid, verb = m.group(1), m.group(2)
            try:
                entry = registry.get(tid)
            except KeyError as e:
                msg = str(e).strip(chr(39) + chr(34))
                return ok({"error": msg}, "404 Not Found")
            if verb == "start":
                runner.start_tenant(tid)
                detail = "started on port %d" % entry["port"]
            else:
                was_running = runner.stop_tenant(tid)
                detail = ("stopped" if was_running
                          else "was not running")
            log_action(root, "tenant_%s" % verb, tenant=tid, detail=detail)
            return ok({"ok": True, "tenant": tid})

        m = _TENANT_DIAGS.match(path)
        if m and method == "GET":
            tid = m.group(1)
            try:
                entry = registry.get(tid)
            except KeyError as e:
                msg = str(e).strip(chr(39) + chr(34))
                return ok({"error": msg}, "404 Not Found")
            log_action(root, "diagnostics_read", tenant=tid,
                       detail="Support App read this tenant's diagnostics")
            url = "http://127.0.0.1:%d/api/diagnostics" % entry["port"]
            try:
                req = urllib.request.Request(
                    url, headers={"X-SGEN-Platform":
                                  registry.platform_token(tid)})
                with urllib.request.urlopen(req, timeout=3) as r:
                    return ok(json.loads(r.read().decode()))
            except Exception as e:
                return ok({"error": "tenant is not reachable: %s" % e},
                          "502 Bad Gateway")

        if path == "/api/fleet/knowledge" and method == "GET":
            from engine import knowledge
            index = knowledge.build_index(repo_root())
            return ok({
                "sections": {k: (len(v) if isinstance(v, (list, dict))
                                 else v)
                             for k, v in index.items()},
                "plugins": [b["id"] for b in index["plugins"]]})

        # ------------------------------------- tenant routing (the door)
        host = environ.get("HTTP_HOST", "")
        tenant_ids = {t["id"] for t in registry.tenants()}
        tid, target_path = None, path
        if "." in host and host.split(".")[0] in tenant_ids:
            tid = host.split(".")[0]          # subdomain routing
        elif path.startswith("/a/"):
            parts = path.split("/", 3)         # account routing /a/<t>/...
            if len(parts) >= 3 and parts[2] in tenant_ids:
                tid = parts[2]
                target_path = "/" + (parts[3] if len(parts) == 4 else "")
        if tid is not None:
            return _proxy(runner, tid, method, target_path, environ,
                          start_response)

        if path == "/":
            html = ("<!doctype html><html><head><meta charset='utf-8'>"
                    "<title>SGEN gateway</title></head><body style=\""
                    "font-family:system-ui;background:#0b0e14;"
                    "color:#e8ecf4;padding:48px\">"
                    "<h2>SGEN - the platform front door</h2>"
                    "<p><a style='color:#4f7cff' href='/owner/'>Owner App"
                    "</a> &middot; "
                    "<a style='color:#4f7cff' href='/support/'>Support App"
                    "</a></p>"
                    "<p>Customer traffic routes by subdomain "
                    "(&lt;tenant&gt;.domain) or /a/&lt;tenant&gt;/...</p>"
                    "</body></html>")
            start_response("200 OK", [("Content-Type",
                                       "text/html; charset=utf-8")])
            return [html.encode()]
        return _not_found(start_response)

    return application
