"""SGEN - THE FLEET RUNNER (decision D11).

Starts, stops and health-checks one ISOLATED PROCESS per business. In
production each tenant would run on its own subdomain; locally every
tenant simply has its own port, which the gateway reaches by subdomain
label or account routing.

Staged updates (spec section 8): practice tenants first, then all
production tenants. If any tenant fails to come back healthy on the new
version the rollout HALTS in place - and a halted-at-practice rollout
touches no production tenant at all.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

from .registry import FleetRegistry, repo_root


class FleetRunner:
    def __init__(self, root, plugins_root=None):
        self.root = root
        self.registry = FleetRegistry(root)
        self.plugins_root = plugins_root or os.path.join(repo_root(),
                                                           "plugins")
        self.procs = {}   # tenant_id -> Popen (this runner's children)

    # ------------------------------------------------------------- helpers
    def _log_dir(self):
        path = os.path.join(self.root, "logs")
        os.makedirs(path, exist_ok=True)
        return path

    def start_tenant(self, tenant_id):
        """Spawn the tenant's own process. Returns True if it is running."""
        entry = self.registry.get(tenant_id)
        proc = self.procs.get(tenant_id)
        if proc is not None and proc.poll() is None:
            return True
        cmd = [sys.executable, "-m", "engine.fleet.tenant",
               "--dir", os.path.join(self.root, entry["dir"]),
               "--port", str(entry["port"]),
               "--plugins-root", self.plugins_root]
        log_path = os.path.join(self._log_dir(), tenant_id + ".log")
        out = open(log_path, "a", encoding="utf-8")
        env = dict(os.environ)
        # the platform service token rides in env only - it never touches
        # a shared file (registry -> process environment)
        env["SGEN_PLATFORM_TOKEN"] = self.registry.platform_token(tenant_id)
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT,
                                cwd=repo_root(), env=env)
        self.procs[tenant_id] = proc
        return True

    def stop_tenant(self, tenant_id):
        """Stop the tenant's process. Returns True if it was running."""
        proc = self.procs.pop(tenant_id, None)
        if proc is None or proc.poll() is not None:
            return False
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return True

    def stop_all(self):
        for tid in list(self.procs):
            self.stop_tenant(tid)

    # ---------------------------------------------------------------- health
    def health(self, tenant_id):
        """(state, body): state is ok | degraded | down | none."""
        entry = self.registry.get(tenant_id)
        url = "http://127.0.0.1:%d/api/health" % entry["port"]
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                body = json.loads(r.read().decode())
            return (body.get("status") or "down"), body
        except Exception:
            return "down", None

    def wait_healthy(self, tenant_id, timeout=15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            state, body = self.health(tenant_id)
            if state in ("ok", "degraded"):
                return True, body
            time.sleep(0.3)
        return False, None

    def status(self):
        """One row per tenant for the Owner App."""
        out = []
        for entry in self.registry.tenants():
            tid = entry["id"]
            proc = self.procs.get(tid)
            running = proc is not None and proc.poll() is None
            state, body = (self.health(tid) if running else ("none", None))
            row = dict(entry)
            row.update({"running": running,
                        "pid": (proc.pid if running else None),
                        "health": state,
                        "plugins": (body or {}).get("plugins", [])})
            out.append(row)
        return out

    # ------------------------------------------------------------- rollout
    def rollout(self, new_version):
        """Staged update: practice first, then production. A failure
        halts the rollout and is reported in plain English."""
        report = {"version": new_version, "stages": [],
                  "status": "in_progress"}

        def stage(tid, ok, detail):
            report["stages"].append({"tenant": tid, "ok": bool(ok),
                                     "detail": detail})
            return bool(ok)

        for env, halt in (("practice", "halted_at_practice"),
                          ("production", "halted_at_production")):
            for entry in [t for t in self.registry.tenants()
                          if t["env"] == env]:
                tid = entry["id"]
                self.stop_tenant(tid)
                self.registry.set_version(tid, new_version)
                self.start_tenant(tid)
                ok, _body = self.wait_healthy(tid)
                if not stage(tid, ok, "%s tenant %s is %s on version %s"
                             % (env, tid,
                                "healthy" if ok else "NOT healthy",
                                new_version)):
                    report["status"] = halt
                    return report
        report["status"] = "complete"
        return report
