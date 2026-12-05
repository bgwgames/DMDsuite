"""The guarded toolkit a plugin receives - this IS how the Plugin
Engine talks to the core (owner decisions D6+D8).

A plugin never gets the raw database connection or the raw event board. It gets
these guarded objects, which allow ONLY what its manifest declared:

  * write access -> its own declared tables (rule 2)
  * read access  -> core tables, and only if it asked for the 'reference' tool
  * other plugins' tables -> never (rule 1: plugins talk through events)
  * listen/publish     -> declared events only
  * network            -> the TWO guarded doors only (runner, web): the ENGINE
    does the transfer; a plugin has no network code of its own, so the forbidden
    pattern scan in AGENT's guarantee stays true for every plugin on the engine

Anything else raises PluginError with a plain-English sentence naming the
plugin, the tool it missed and the rule it broke. The same check runs at build
time, so a bad plugin never reaches a customer (rule 3 + D7).
"""
import importlib
import inspect
import re

from ..core import db as _db
from ..core import netio as _netio
from ..core import perms as _perms
from .errors import PluginError

_WRITE_RE = re.compile(
    r"\b(insert\s+into|insert\s+or\s+replace\s+into|insert\s+or\s+\w+\s+into|"
    r"update|delete\s+from|create\s+table(?:\s+if\s+not\s+exists)?|"
    r"alter\s+table|drop\s+table(?:\s+if\s+exists)?|create\s+(?:unique\s+)?index"
    r"(?:\s+if\s+not\s+exists)?)\s+\"?([A-Za-z_][\w]*)", re.I)
_READ_RE = re.compile(r"\b(from|join|references)\s+\"?([A-Za-z_][\w]*)", re.I)

# words that look like a table name to a regex but are not one
_NOT_A_TABLE = {"select", "values", "set", "where", "on"}

CORE_SERVICES = ["jobs", "drivers", "vehicles", "devices", "schedule", "chat",
                 "accounts", "auth", "perms", "mail", "backups", "health",
                 "events", "db"]


class GuardedConnection:
    """A database connection that only lets THIS plugin touch THIS plugin's data."""

    def __init__(self, con, fid, declared_tables, other_tables, capabilities,
                 own_tables_of_all):
        self._con = con
        self._fid = fid
        self._own = set(declared_tables)
        self._others = other_tables          # {table: feature_id} for other plugins
        self._caps = set(capabilities)
        self._all_feature_tables = set(own_tables_of_all)  # any plugin's tables
        self._touched = set()

    def _check(self, sql):
        if not isinstance(sql, str):
            raise PluginError(
                "The plugin '%s' passed something that is not one SQL statement." % self._fid)
        for verb, table in _WRITE_RE.findall(sql):
            table = table.lower()
            if table.startswith("sqlite_"):
                raise PluginError(
                    "The plugin '%s' reached into SQLite's own catalog." % self._fid)
            if table in self._own:
                continue
            if table in _db.CORE_TABLES:
                raise PluginError(
                    "The plugin '%s' tried to write the core table '%s'. Only the "
                    "core writes core data (rule 2). Use a core service if you "
                    "need core data changed." % (self._fid, table))
            owner = self._others.get(table)
            if owner:
                raise PluginError(
                    "The plugin '%s' tried to write the data of plugin '%s' (table "
                    "'%s'). Plugins never touch each other's data - they exchange "
                    "information through events (rule 1)."
                    % (self._fid, owner, table))
            raise PluginError(
                "The plugin '%s' used the table '%s', which it never declared. "
                "Its declared tables are: %s. Add the table to its manifest "
                "first, so the builder knows what removal must clean up."
                % (self._fid, table, ", ".join(sorted(self._own)) or "(none)"))
        for _, table in _READ_RE.findall(sql):
            table = table.lower()
            if table in _NOT_A_TABLE:
                continue
            if table.startswith("sqlite_"):
                raise PluginError(
                    "The plugin '%s' reached into SQLite's own catalog." % self._fid)
            if table in self._own:
                continue
            if table in _db.CORE_TABLES:
                if "reference" in self._caps:
                    continue
                raise PluginError(
                    "The plugin '%s' read the core table '%s' without asking for "
                    "the 'reference' tool. Core data can be read with that tool "
                    "or through a core service." % (self._fid, table))
            owner = self._others.get(table)
            if owner:
                raise PluginError(
                    "The plugin '%s' read the data of plugin '%s' (table '%s'). "
                    "Plugins never read each other's data - use events (rule 1)."
                    % (self._fid, owner, table))
            raise PluginError(
                "The plugin '%s' read the table '%s', which belongs to no plugin in "
                "this build and is not a core table." % (self._fid, table))

    def execute(self, sql, params=()):
        self._check(sql)
        if re.match(r"\s*(create|insert|update|delete|alter|drop|replace)\b",
                    sql, re.I):
            for _, table in _WRITE_RE.findall(sql):
                self._touched.add(table.lower())
        return self._con.execute(sql, params)

    def executescript(self, sql):
        for statement in sql.split(";"):
            if statement.strip():
                self._check(statement)
        return self._con.executescript(sql)

    def executemany(self, sql, rows):
        """ONE checked statement, many parameter sets. This is what lets a
        plugin write a large snapshot in batches instead of one checked call per
        row - the D10 speed rule inside the guard, not around it."""
        self._check(sql)
        if re.match(r"\s*(create|insert|update|delete|alter|drop|replace)\b",
                    sql, re.I):
            for _, table in _WRITE_RE.findall(sql):
                self._touched.add(table.lower())
        return self._con.executemany(sql, list(rows))

    def commit(self):
        return self._con.commit()

    def rollback(self):
        return self._con.rollback()

    def close(self):
        return self._con.close()

    @property
    def touched_tables(self):
        return set(self._touched)

    @property
    def rows(self):
        # sqlite3 cursor rows are read as-is; helpers below use execute()
        raise PluginError(
            "The plugin '%s' used .rows directly. Use the toolkit's rows(...) "
            "helper instead." % self._fid)


class GuardedBus:
    """An event board that only allows the events this plugin declared."""

    def __init__(self, bus, fid, subscribes, publishes, capabilities):
        self._bus = bus
        self._fid = fid
        self._sub = set(subscribes)
        self._pub = set(publishes)
        self._caps = set(capabilities)
        self._listeners = []

    def subscribe(self, event, fn):
        if "events" not in self._caps:
            raise PluginError(
                "The plugin '%s' registered a listener without asking for the "
                "'events' tool. Declare the 'events' capability in its manifest."
                % self._fid)
        if event not in self._sub:
            raise PluginError(
                "The plugin '%s' listens to '%s', which it never declared. "
                "Declared: %s. Add it to the manifest so removing the plugin can "
                "also remove the listener."
                % (self._fid, event, ", ".join(sorted(self._sub)) or "(none)"))
        self._bus.subscribe(event, fn)
        self._listeners.append((event, fn))

    def publish(self, event, data=None):
        if "events" not in self._caps:
            raise PluginError(
                "The plugin '%s' published an event without asking for the "
                "'events' tool." % self._fid)
        if event not in self._pub:
            raise PluginError(
                "The plugin '%s' published '%s', which it never declared."
                % (self._fid, event))
        return self._bus.publish(event, data)

    @property
    def events(self):
        return self._bus.events

    @property
    def listeners(self):
        return list(self._listeners)


class GuardedRunner:
    """THE RUNNER DOOR (D22): the OWNER's own model server, loopback only.

    Handed out only to a plugin that declared the 'runner' tool. The plugin passes
    an endpoint; CORE validates it (loopback, /v1) and does the transfer - a
    plugin never holds network code of its own, so the forbidden-pattern scan
    stays honest. Every call is counted and its cost reported, and a loaded/
    unloaded claim is always the runner's OWN reading (D24).
    """

    def __init__(self, plugin):
        self._box = plugin

    def _door(self, endpoint, model=""):
        self._box._need("runner")
        return _netio.Runner(endpoint, model)

    def models(self, endpoint, model=""):
        return self._door(endpoint, model).models()

    def check(self, endpoint):
        """Validate an endpoint BEFORE a plugin stores it: loopback, /v1, or a
        plain-English refusal. Nothing is dialed; nothing is sent."""
        self._box._need("runner")
        return _netio.runner_endpoint(endpoint)

    def state(self, endpoint, model=""):
        """Measured residency: `measured` is False unless a real reading from
        this runner backs whatever the UI is about to say."""
        return self._door(endpoint, model).state()

    def unload(self, endpoint, model):
        """Confirmed by re-reading: `confirmed` is True only when the runner
        no longer lists the model resident."""
        result = self._door(endpoint, model).unload(model)
        self._tally("unload", result)
        return result

    def load(self, endpoint, model, keep_alive=3600):
        door = self._door(endpoint, model)
        result = door.load(model, keep_alive)
        self._tally("load", result)
        return result

    def ask(self, endpoint, model, messages, on_delta=None, **kwargs):
        """One answer, streamed in pieces. `on_delta` fires as each piece
        lands; the result carries time-to-first-token and tokens/second,
        which is what an honest completion estimate is built from."""
        result = self._door(endpoint, model).ask(
            messages, on_delta=on_delta, **kwargs)
        self._tally("ask", result)
        return result

    def _tally(self, kind, result):
        self._box.net["runner_calls"] += 1
        self._box.net["runner_ms"] += float(result.get("ms") or 0.0)
        self._box.net["runner_bytes_out"] += int(result.get("sent_bytes") or 0)
        self._box.net["runner_bytes_in"] += int(result.get("received_bytes") or 0)
        self._box.net["last_" + kind] = {
            k: result.get(k) for k in
            ("ms", "first_token_ms", "pieces", "tokens_per_second",
             "sent_bytes", "received_bytes", "confirmed") if k in result}


class GuardedWeb:
    """THE KNOWLEDGE DOOR (D23): public knowledge IN, only search WORDS OUT.

    A plugin gets a door built from ITS own declared allowlist; the door refuses
    any scheme but https (a local http address only when the plugin explicitly
    opens one, which is what a test door is), refuses redirects, ignores proxy
    variables, caps what it reads, and reports the bytes that left the machine.
    """

    def __init__(self, plugin):
        self._box = plugin

    def door(self, hosts=(), allow_local=False, search_url=None):
        self._box._need("web")
        hosts = [str(h).strip().lower() for h in hosts if str(h).strip()]
        if len(hosts) > 25:
            raise PluginError(
                "The plugin '%s' asked the knowledge door for %d hosts. Twenty-five "
                "is the limit - an allowlist that long is not an allowlist."
                % (self._box.id, len(hosts)))
        for host in hosts:
            if not re.fullmatch(r"[a-z0-9._-]{1,100}", host):
                raise PluginError(
                    "The plugin '%s' put '%s' on the knowledge allowlist. A host "
                    "is a plain name: no scheme, no path, no wildcard."
                    % (self._box.id, host))
        if search_url is not None and not isinstance(search_url, str):
            raise PluginError(
                "The plugin '%s' set its search address to something that is not "
                "one URL." % self._box.id)
        door = _netio.Web(hosts=tuple(hosts) or _netio.WEB_HOSTS,
                          allow_local=bool(allow_local),
                          search_url=(search_url or None))
        self._box.net["web_hosts"] = sorted(door.hosts)
        return door

    def search(self, door, question, limit=6):
        result = door.search(question, limit=limit)
        self._tally(result)
        return result

    def fetch(self, door, url):
        result = door.fetch(url)
        self._tally(result)
        return result

    def _tally(self, result):
        self._box.net["web_calls"] += 1
        self._box.net["web_ms"] += float(result.get("ms") or 0.0)
        self._box.net["web_bytes_out"] += int(
            result.get("sent_bytes") or len(result.get("query") or "") + 8)


class Box:
    """The toolkit handed to a modern plugin: `install(plugin)`.

    Every method here checks the manifest first, so a plugin can add data,
    listeners, permissions, endpoints, panels and settings ONLY as declared.
    The toolkit also records what the plugin actually created, which is what
    makes clean removal exact (the guarantee behind rule 3).
    """

    def __init__(self, fid, manifest, con, bus, raw_con, raw_bus, endpoints,
                 panels, mailer, options):
        self.id = fid
        self.manifest = manifest
        self.options = options            # chosen sub-plugins (cfg["options"])
        self.con = con                    # GuardedConnection
        self.bus = bus                    # GuardedBus
        self._raw = raw_con
        self._raw_bus = raw_bus
        self._endpoints = endpoints
        self._panels = panels
        self._mailer = mailer
        self._caps = set(manifest.get("capabilities", []))
        self._made = {"tables": [], "permissions": [], "listeners": [],
                      "endpoints": [], "panels": [], "settings": []}
        # What the two network doors did for this plugin, so a plugin's cost is
        # visible on the page instead of assumed (D10 + D24).
        self.net = {"runner_calls": 0, "runner_ms": 0.0, "runner_bytes_out": 0,
                    "runner_bytes_in": 0, "web_calls": 0, "web_ms": 0.0,
                    "web_bytes_out": 0, "last_ask": {}, "last_load": {},
                    "last_unload": {}}
        self._runner = GuardedRunner(self)
        self._web = GuardedWeb(self)

    # ---- data ------------------------------------------------------------
    def table(self, name, definition):
        self._need("data")
        if name not in self.manifest["tables"]:
            raise PluginError(
                "The plugin '%s' created the table '%s' without declaring it."
                % (self.id, name))
        self._raw.execute("CREATE TABLE IF NOT EXISTS %s (%s)" % (name, definition))
        self._made["tables"].append(name)

    def rows(self, select_sql, params=()):
        cursor = self.con.execute(select_sql, params)
        return [dict(r) for r in cursor.fetchall()]

    def run(self, sql, params=()):
        self.con.execute(sql, params)

    # ---- events ----------------------------------------------------------
    def on(self, event, handler):
        return self.bus.subscribe(event, handler)

    def emit(self, event, data=None):
        return self.bus.publish(event, data)

    # ---- permissions -----------------------------------------------------
    def allow(self, permission, role=None):
        self._need("permissions")
        if permission not in self.manifest["permissions"]:
            raise PluginError(
                "The plugin '%s' registered permission '%s' without declaring it."
                % (self.id, permission))
        self._raw.execute("INSERT OR IGNORE INTO permissions(id) VALUES(?)",
                          (permission,))
        self._made["permissions"].append(permission)
        if role:
            _perms.grant(self._raw, role, permission)

    def on_behalf_of(self, user_id, permission):
        """Ask the core: does this signed-in person hold this permission?"""
        return _perms.has_perm(self._raw, user_id, permission)

    # ---- the plugin's own API routes ----------------------------------------
    def route(self, method, path, handler, permission=None):
        self._need("endpoints")
        if not path.startswith("/api/%s/" % self.id):
            raise PluginError(
                "The plugin '%s' registered the route '%s'. Routes must start with "
                "'/api/%s/' so they cannot shadow a core route."
                % (self.id, path, self.id))
        if permission and permission not in self.manifest["permissions"]:
            raise PluginError(
                "The plugin '%s' gated its route with permission '%s', which it "
                "never declared." % (self.id, permission))
        self._endpoints.register(self.id, method, path, handler, permission,
                                 con=self.con, bus=self.bus)
        self._made["endpoints"].append("%s %s" % (method, path))

    # ---- UI panels -------------------------------------------------------
    def panel(self, surface, panel_id, label=None):
        self._need("panels")
        declared = self.manifest["ui"].get(surface + "_panels", [])
        if panel_id not in declared:
            raise PluginError(
                "The plugin '%s' offered the %s panel '%s' without declaring it."
                % (self.id, surface, panel_id))
        self._panels.register(self.id, surface, panel_id, label)
        self._made["panels"].append("%s:%s" % (surface, panel_id))

    # ---- settings, mail, core services ----------------------------------
    def setting(self, key, value=None):
        self._need("settings")
        namespaced = "%s.%s" % (self.id, key)
        if value is None:
            return _db.get_setting(self._raw, namespaced)
        _db.set_setting(self._raw, namespaced, value)
        self._made["settings"].append(namespaced)

    @property
    def mailer(self):
        self._need("mail")
        return self._mailer

    # ---- the two network doors (D22 runner, D23 knowledge) -------------
    @property
    def runner(self):
        """The OWNER's own model server, loopback only. Raises if the plugin did
        not declare the 'runner' tool: the guard is what makes an undeclared
        door impossible, at install time and at call time."""
        self._need("runner")
        return self._runner

    @property
    def web(self):
        """The knowledge door factory: https + the plugin's own allowlist, and
        only search WORDS ever leave the machine."""
        self._need("web")
        return self._web

    def service(self, name):
        """Reach a CORE service with this build's database and event board
        already filled in, so a plugin writes core data only the way the core
        allows (through core services, never with its own SQL)."""
        self._need("services")
        if name not in CORE_SERVICES:
            raise PluginError(
                "The plugin '%s' asked for the core service '%s'. Core services "
                "available to plugins: %s." % (self.id, name, ", ".join(CORE_SERVICES)))
        module = importlib.import_module("engine.core.%s" % name)
        return CoreServiceView(module, self._raw, self._raw_bus)

    # ---- bookkeeping ----------------------------------------------------
    @property
    def created(self):
        return {k: list(v) for k, v in self._made.items()}

    def _need(self, tool):
        if tool not in self._caps:
            raise PluginError(
                "The plugin '%s' used the '%s' tool without declaring it. The "
                "Plugin Engine only hands out tools a plugin asks for, so the "
                "builder knows exactly what to remove when the plugin is turned "
                "off." % (self.id, tool))


class CoreServiceView:
    """A core module pre-bound to this instance's connection (and event board).

    A plugin cannot use this to run its own SQL: it only exposes the core's own
    functions, which keep every core rule (and every core event) intact.
    """

    def __init__(self, module, con, bus):
        self._module, self._con, self._bus = module, con, bus

    def __getattr__(self, name):
        fn = getattr(self._module, name, None)
        if fn is None or name.startswith("_"):
            raise PluginError(
                "The core service reached for has no function called '%s'." % name)
        params = list(inspect.signature(fn).parameters)
        bind_bus = len(params) > 1 and params[1] == "bus"

        def bound(*args, **kwargs):
            if bind_bus:
                return fn(self._con, self._bus, *args, **kwargs)
            return fn(self._con, *args, **kwargs)
        return bound
