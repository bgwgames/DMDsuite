"""SGEN fleet smoke test: gateway sweep + platform-token security checks.

Run from the repo root:  python fleet_smoke.py
Exits non-zero on any failure; always stops the tenants it started.
"""
import io
import json
import sys
import urllib.error
import urllib.request
from wsgiref.util import setup_testing_defaults

from engine.fleet.gateway import make_gateway_app
from engine.fleet.runner import FleetRunner

PORT = 8301   # first_call, per data/fleet/registry.json
failures = []


def check(label, got, want):
    good = got == want
    print("%-52s %s (want %s)" % (label, got, want))
    if not good:
        failures.append(label)


def main():
    runner = FleetRunner("data/fleet")
    app = make_gateway_app(runner)

    def call(method, path, body=None, host=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        payload = json.dumps(body or {}).encode()
        env["wsgi.input"] = io.BytesIO(payload)
        env["CONTENT_LENGTH"] = str(len(payload))
        if host:
            env["HTTP_HOST"] = host
        status = {}
        chunks = app(env, lambda s, h: status.setdefault("status", s))
        raw = b"".join(chunks).decode()
        try:
            out = json.loads(raw)
        except ValueError:
            out = raw[:120]
        return status["status"], out

    def direct(headers):
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/diagnostics" % PORT, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return str(r.status)
        except urllib.error.HTTPError as e:
            return str(e.code)

    try:
        runner.start_tenant("first_call")
        ok, _ = runner.wait_healthy("first_call", timeout=20)
        check("tenant healthy after start", ok, True)

        # ---- gateway sweep -------------------------------------------------
        s, o = call("GET", "/")
        check("gateway landing page", s, "200 OK")
        for p in ("/owner/", "/support/"):
            s, _ = call("GET", p)
            check("app shell %s" % p, s, "200 OK")
        for p in ("/api/fleet/status", "/api/fleet/actions",
                  "/api/fleet/knowledge"):
            s, _ = call("GET", p)
            check("fleet api %s" % p, s, "200 OK")

        # ---- diagnostics via the platform token ----------------------------
        s, o = call("GET", "/api/fleet/tenants/first_call/diagnostics")
        check("gateway -> tenant diagnostics (with token)", s, "200 OK")
        if isinstance(o, dict) and "error" not in o:
            print("   diagnostics keys:", ", ".join(sorted(o))[:80])

        # ---- direct-to-tenant security --------------------------------------
        tok = runner.registry.platform_token("first_call")
        check("direct, correct platform token",
              direct({"X-SGEN-Platform": tok}), "200")
        check("direct, wrong platform token",
              direct({"X-SGEN-Platform": "bogus"}), "401")
        check("direct, no token at all", direct({}), "401")

        # ---- tenant lifecycle + backups + routing ---------------------------
        s, _ = call("POST", "/api/fleet/tenants/first_call/stop", {})
        check("owner stop tenant", s, "200 OK")
        s, _ = call("POST", "/api/fleet/tenants/first_call/start", {})
        check("owner start tenant", s, "200 OK")
        runner.wait_healthy("first_call", timeout=20)
        s, o = call("POST", "/api/fleet/backups/run", {})
        check("platform backup (restore tested)", s, "200 OK")
        if isinstance(o, dict):
            check("  ... and restore test passed",
                  o.get("restore_tested"), True)
        s, _ = call("GET", "/", host="first_call.test")
        check("subdomain routing reaches tenant (auth wall)", s, "401 Unauthorized")
        s, _ = call("GET", "/a/first_call/")
        check("account routing reaches tenant (auth wall)", s, "401 Unauthorized")
    finally:
        runner.stop_all()

    print()
    if failures:
        print("FAILED: %d check(s): %s" % (len(failures), ", ".join(failures)))
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
