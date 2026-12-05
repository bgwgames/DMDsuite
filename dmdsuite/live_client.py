"""DMDsuite live checks: talk to a RUNNING instance through its JSON API.

Only ever point this at a practice/staging instance - never production.
Every record it creates is fake and tagged "[DMD-TEST]".
"""
import json
import time
import urllib.error
import urllib.request

from .fake_data import fake_job_title


def _req(base, path, token=None, method="GET", body=None):
    url = base.rstrip("/") + path
    data = json.dumps(body or {}).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode() or "null"
            return (str(resp.status), json.loads(raw),
                    round((time.time() - started) * 1000, 1))
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "null"
        try:
            obj = json.loads(raw)
        except ValueError:
            obj = {"error": raw}
        return str(e.code), obj, round((time.time() - started) * 1000, 1)


def _check(name, pillar, fn):
    started = time.time()
    try:
        detail = fn() or "ok"
        status = "pass"
    except Exception as e:
        detail = "%s: %s" % (type(e).__name__, e)
        status = "fail"
    return {"name": name, "pillar": pillar, "status": status,
            "detail": str(detail), "ms": round((time.time() - started) * 1000, 1)}


def run_live_checks(base_url, token, do_roundtrip=False):
    checks = []

    def health():
        status, body, ms = _req(base_url, "/api/health")
        assert status == "200" and body.get("status") == "ok", (status, body)
        return ("live instance answers /api/health in %s ms (plugins: %s)"
                % (ms, ", ".join(body.get("plugins", [])) or "none"))
    checks.append(_check("Live: /api/health", "CORE", health))

    def panels():
        status, body, ms = _req(base_url, "/api/panels", token=token)
        assert status == "200" and "office" in body, (status, body)
        return "panel list served with your session in %s ms" % ms
    checks.append(_check("Live: /api/panels with your session",
                         "AGENT door", panels))

    def signed_out():
        status, _b, _m = _req(base_url, "/api/panels")
        assert status == "401", status
        return "no token -> refused (401)"
    checks.append(_check("Live: signed-out gets nothing",
                         "AGENT door", signed_out))

    if do_roundtrip:
        def roundtrip():
            status, body, ms = _req(base_url, "/api/jobs", token=token,
                                    method="POST",
                                    body={"title": fake_job_title(9000)})
            assert status == "200" and body.get("job_id"), (status, body)
            jid = body["job_id"]
            s2, b2, ms2 = _req(base_url, "/api/jobs/%d" % jid, token=token,
                               method="PUT", body={"status": "completed"})
            assert s2 == "200" and b2.get("ok"), (s2, b2)
            return ("fake job created + completed over HTTP (%s ms + %s ms)"
                    % (ms, ms2))
        checks.append(_check("Live: fake job round-trip (tagged [DMD-TEST])",
                             "CORE", roundtrip))

    summary = {"pass": sum(1 for c in checks if c["status"] == "pass"),
               "fail": sum(1 for c in checks if c["status"] == "fail"),
               "skip": sum(1 for c in checks if c["status"] == "skip")}
    return {"mode": "live", "url": base_url, "started": time.time(),
            "finished": time.time(), "checks": checks, "summary": summary,
            "all_green": summary["fail"] == 0}
