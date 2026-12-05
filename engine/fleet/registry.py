"""SGEN - fleet registry + cross-tenant action log (decision D11).

The registry is the platform's phone book: every business (tenant) we
host gets one entry - its product, environment (practice or production),
port, version and data directory. One tenant = one process = one SQLite
database; no code path ever opens two tenants' data (TENANT RULE).

Every Owner App action that crosses a tenant boundary is appended to
actions.jsonl - an access log we keep forever (spec section 8: "access
logging on every Owner App cross-tenant action").
"""
import json
import os
import threading
import time

_lock = threading.Lock()


def repo_root():
    """The Dispatch Engine repository root (engine/fleet/ is two down)."""
    return os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))))


def registry_path(root):
    return os.path.join(root, "registry.json")


def actions_path(root):
    return os.path.join(root, "actions.jsonl")


class FleetRegistry:
    """The phone book of every business we host."""

    def __init__(self, root):
        self.root = root
        os.makedirs(os.path.join(root, "tenants"), exist_ok=True)
        self.data = {"tenants": {}}
        self.load()

    # ------------------------------------------------------------------ io
    def load(self):
        path = registry_path(self.root)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                self.data = json.load(fh)
        self.data.setdefault("tenants", {})
        return self.data

    def save(self):
        with _lock:
            path = registry_path(self.root)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
                fh.write("\n")
            os.replace(tmp, path)

    # ------------------------------------------------------------- tenants
    def add(self, tenant_id, name, product, env, port, version):
        if env not in ("practice", "production"):
            raise ValueError("env must be 'practice' or 'production'.")
        if tenant_id in self.data["tenants"]:
            raise ValueError("tenant '%s' already exists." % tenant_id)
        os.makedirs(os.path.join(self.root, "tenants", tenant_id),
                    exist_ok=True)
        self.data["tenants"][tenant_id] = {
            "id": tenant_id, "name": name, "product": product,
            "env": env, "port": int(port), "version": version,
            "dir": os.path.join("tenants", tenant_id).replace(os.sep, "/")}
        self.save()
        return self.data["tenants"][tenant_id]

    def remove(self, tenant_id):
        if tenant_id not in self.data["tenants"]:
            raise KeyError("unknown tenant '%s'" % tenant_id)
        del self.data["tenants"][tenant_id]
        self.save()

    def get(self, tenant_id):
        try:
            return self.data["tenants"][tenant_id]
        except KeyError:
            raise KeyError("unknown tenant '%s'" % tenant_id)

    def tenants(self):
        """All entries, sorted by id."""
        return [self.data["tenants"][k] for k in sorted(self.data["tenants"])]

    def set_version(self, tenant_id, version):
        self.get(tenant_id)["version"] = version
        self.save()

    def platform_token(self, tenant_id):
        """The per-tenant platform service token. The gateway presents it
        (header X-SGEN-Platform) on platform-only routes such as
        diagnostics; the runner hands it to the tenant process via env,
        so the secret never travels through any shared file."""
        import secrets
        entry = self.get(tenant_id)
        tok = entry.get("platform_token")
        if not tok:
            tok = secrets.token_urlsafe(32)
            entry["platform_token"] = tok
            self.save()
        return tok


# ------------------------------------------------------------ action log
def log_action(root, action, tenant=None, detail="", actor="owner-app"):
    """Append one cross-tenant action to the platform access log."""
    entry = {"ts": time.time(), "action": action, "tenant": tenant,
             "detail": detail, "actor": actor}
    with _lock:
        os.makedirs(root, exist_ok=True)
        with open(actions_path(root), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    return entry


def read_actions(root, limit=50):
    """The action log tail, newest first."""
    path = actions_path(root)
    if not os.path.isfile(path):
        return []
    entries = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    pass   # a torn line never breaks the log reader
    return list(reversed(entries[:limit]))
