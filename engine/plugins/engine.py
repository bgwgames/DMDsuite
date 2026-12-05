"""PLUGEN - the Plugin Engine (spec Layer 2, decisions D6+D8).

It is the ONLY thing that talks to a plugin, and it is the reason a
plugin can be added or removed without touching the core:

  discover   find the plugins and read their contracts
  check      validate the whole combination BEFORE anything is installed
  install    hand each plugin its guarded toolkit, once, in a fixed order
  uninstall  remove EXACTLY what that plugin declared - and refuse if a plugin
             that needs it is still switched on
  knowledge  machine-readable description of the build (Owner/Support apps)

The core never learns what any plugin does. Universality comes from the tool
cabinet in contract.py: a new type of plugin is a new mix of tools, not a
new code path.
"""
import importlib.util
import json
import os
import sys

from ..core import db, perms
from .contract import TOOLS, validate_manifest
from .errors import BuildError, PluginError
from .guard import Box, GuardedBus, GuardedConnection
from .registry import EndpointRegistry, PanelRegistry


def selected_plugins(product):
    return {fid: cfg for fid, cfg in product.get("plugins", {}).items()
            if cfg.get("on")}


def validate_product(product, discovered):
    """Rule 4: dependencies are declared, never assumed. Plain English."""
    errors = []
    sel = selected_plugins(product)
    for fid, cfg in sel.items():
        if fid not in discovered:
            errors.append("Unknown plugin '%s' - it is not in the plugins "
                          "folder." % fid)
            continue
        man = discovered[fid][1]
        for req in man.get("requires", []):
            if req not in sel:
                errors.append("%s needs %s - turn one of them off."
                              % (man["name"], req))
        known_opts = {o["id"] for o in man.get("options", [])}
        for opt in cfg.get("options", {}):
            if opt not in known_opts:
                errors.append("%s has no sub-plugin called '%s'."
                              % (man["name"], opt))
    return errors


def _load_box_module(plugins_root, folder):
    """Load a plugin by FOLDER, not by a hardcoded package name, so the engine
    can install plugins from anywhere (repo folder, a build dir, a temp dir)."""
    path = os.path.join(plugins_root, folder, "plugin.py")
    name = "_dispatch_feature_%s" % folder
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class PluginEngine:
    def __init__(self, con, bus, product, plugins_root, mailer=None,
                 extra_roots=()):
        self.con, self.bus, self.product = con, bus, product
        self.plugins_root = plugins_root
        # D14 scope: besides the global plugin folder a product may carry its
        # OWN plugins in products/<name>/plugins/ - visible to that product
        # only. The contract is identical; only visibility differs.
        self.plugin_roots = [plugins_root] + [
            r for r in extra_roots if r and os.path.isdir(r)]
        self._fid_root = {}
        self.root_collisions = []
        self.mailer = mailer
        self.endpoints = EndpointRegistry()
        self.panels = PanelRegistry()
        self.boxes = {}          # fid -> Box (its toolkit + what it created)
        self.active = {}         # fid -> manifest of what is switched on
        self.discovered = self.discover()

    def root_for(self, fid):
        """The plugin folder that owns this plugin (global or per-product)."""
        return self._fid_root.get(fid, self.plugins_root)

    # -------------------------------------------------------------- discover
    def discover(self):
        found, roots_of = {}, {}
        for root in self.plugin_roots:
            if not os.path.isdir(root):
                continue
            for folder in sorted(os.listdir(root)):
                manifest_path = os.path.join(root, folder, "manifest.json")
                if not os.path.isfile(manifest_path):
                    continue
                with open(manifest_path, encoding="utf-8") as fh:
                    man = json.load(fh)
                fid = man["id"]
                if fid in found and roots_of[fid] != root:
                    self.root_collisions.append(
                        "The plugin id '%s' exists in two plugin folders - "
                        "one id, one plugin." % fid)
                    continue
                found[fid] = (folder, man)
                roots_of[fid] = root
        self._fid_root = roots_of
        return found

    # ------------------------------------------------------------------ check
    def check(self):
        """Everything wrong with this build, in plain English, BEFORE install.
        The builder refuses the build on any of it (rule 3 + D7)."""
        errors = list(self.root_collisions)
        errors.extend(validate_product(self.product, self.discovered))
        sel = selected_plugins(self.product)
        owners = {}
        for fid, cfg in sel.items():
            if fid not in self.discovered:
                continue
            folder, man = self.discovered[fid]
            errors.extend(validate_manifest(man, db.CORE_TABLES, owners))
            for table in man.get("tables", []):
                owners.setdefault(table, fid)
            if not os.path.isfile(os.path.join(self.root_for(fid), folder,
                                               "plugin.py")):
                errors.append("The plugin '%s' has a manifest but no plugin.py - "
                              "nothing to install." % fid)
        # two plugins switching on the same tool with the same names
        seen = {}
        for fid, cfg in sel.items():
            if fid not in self.discovered:
                continue
            man = self.discovered[fid][1]
            for perm in man.get("permissions", []):
                if perm in seen:
                    errors.append("The plugins '%s' and '%s' both declare the "
                                  "permission '%s'." % (seen[perm], fid, perm))
                seen[perm] = fid
        return errors

    # --------------------------------------------------------------- install
    def install(self):
        errors = self.check()
        if errors:
            raise BuildError("Invalid plugin combination:\n  "
                             + "\n  ".join(errors))
        db.init(self.con)
        perms.seed(self.con)
        sel = selected_plugins(self.product)
        # the ownership map is built from ALL selected manifests BEFORE any
        # plugin runs, so an early plugin is refused if it reaches into a later
        # plugin's data
        other_tables = {}
        for fid, _cfg in sel.items():
            for table in self.discovered[fid][1].get("tables", []):
                other_tables[table] = fid
        feature_tables = sorted(other_tables)

        order = self._install_order(sel)
        try:
            for fid in order:
                self._install_one(fid, sel, other_tables, feature_tables)
        except PluginError as broken:
            # A plugin broke a rule. Undo this install, clear what is marked
            # active, and report it as a BUILD failure in plain English - never
            # as a surprise on a live instance. The customer-side protection is
            # rule 3: the builder's segregation suite installs every plugin, so a
            # rule-breaking plugin fails the build and is never packaged.
            self.con.rollback()
            self.boxes.clear()
            self.active.clear()
            raise BuildError(str(broken))
        self.con.commit()
        return dict(self.active)

    def _install_one(self, fid, sel, other_tables, feature_tables):
        folder, man = self.discovered[fid]
        module = _load_box_module(self.root_for(fid), folder)
        if not hasattr(module, "install"):
            raise BuildError(
                "The plugin '%s' has no install() function - the Plugin "
                "Engine has nothing to call." % fid)
        guard_con = GuardedConnection(
            self.con, fid, man.get("tables", []),
            {t: owner for t, owner in other_tables.items() if owner != fid},
            man.get("capabilities", []), feature_tables)
        guard_bus = GuardedBus(
            self.bus, fid,
            man.get("events", {}).get("subscribes", []),
            man.get("events", {}).get("publishes", []),
            man.get("capabilities", []))
        plugin = Box(fid, man, guard_con, guard_bus, self.con, self.bus,
                  self.endpoints, self.panels, self.mailer,
                  sel[fid].get("options", {}))
        self.boxes[fid] = plugin
        nargs = module.install.__code__.co_argcount
        if nargs == 3:   # older contract: guarded con, guarded bus, cfg
            module.install(guard_con, guard_bus, sel[fid])
        else:            # the universal contract: the toolkit itself
            module.install(plugin)
        self.con.execute(
            "INSERT INTO installed_features(id,version,options,capabilities) "
            "VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "version=excluded.version, options=excluded.options, "
            "capabilities=excluded.capabilities",
            (fid, man["version"],
             json.dumps(sel[fid].get("options", {})),
             json.dumps(sorted(man.get("capabilities", [])))))
        self.active[fid] = man

    def _install_order(self, sel):
        """Installs a plugin only after the plugins it requires (rule 4)."""
        order, seen, temp = [], set(), set()

        def visit(fid):
            if fid in seen:
                return
            if fid in temp:
                raise BuildError(
                    "The plugins need each other in a circle: %s." % ", ".join(
                        sorted(temp)))
            temp.add(fid)
            for req in self.discovered[fid][1].get("requires", []):
                if req in sel:
                    visit(req)
            temp.discard(fid)
            seen.add(fid)
            order.append(fid)

        for fid in sorted(sel):
            visit(fid)
        return order

    # ------------------------------------------------------------- uninstall
    def uninstall(self, fid):
        """Turn a plugin off on a LIVE build: removes exactly what it declared.

        Nothing in the core changes, no other plugin notices, and the events it
        listened to simply go to nobody (rule 1)."""
        if fid not in self.active:
            raise BuildError("The plugin '%s' is not switched on in this build." % fid)
        dependents = sorted(
            other for other, man in self.active.items()
            if fid in man.get("requires", []))
        if dependents:
            raise BuildError(
                "Cannot remove '%s': it is used by %s. Turn those off first."
                % (fid, ", ".join(dependents)))
        plugin = self.boxes[fid]
        man = self.active[fid]
        gone = {"tables": [], "permissions": [], "endpoints": [], "panels": [],
                "settings": [], "listeners": 0}
        for table in reversed(list(dict.fromkeys(
                man.get("tables", []) + plugin.created["tables"]))):
            self.con.execute("DROP TABLE IF EXISTS %s" % table)
            gone["tables"].append(table)
        for perm in dict.fromkeys(man.get("permissions", [])
                                  + plugin.created["permissions"]):
            self.con.execute(
                "DELETE FROM role_permissions WHERE permission_id=?", (perm,))
            self.con.execute("DELETE FROM permissions WHERE id=?", (perm,))
            gone["permissions"].append(perm)
        for event, _fn in plugin.bus.listeners:
            self.bus.unsubscribe(event, _fn)
            gone["listeners"] += 1
        gone["endpoints"] = self.endpoints.remove(fid)
        gone["panels"] = self.panels.remove(fid)
        for key in plugin.created["settings"]:
            self.con.execute("DELETE FROM settings WHERE key=?", (key,))
            gone["settings"].append(key)
        self.con.execute("DELETE FROM installed_features WHERE id=?", (fid,))
        self.con.commit()
        del self.boxes[fid]
        del self.active[fid]
        return gone

    # ------------------------------------------------------------- knowledge
    def knowledge(self):
        """Machine-readable description of THIS build - feeds /api/diagnostics
        and, later, the Support App's AI knowledge bundle (spec 9)."""
        return {
            "tools": sorted(TOOLS),
            "plugins": [{
                "id": man["id"], "name": man["name"], "version": man["version"],
                "kind": man.get("kind", "unlabelled"),
                "capabilities": man.get("capabilities", []),
                "tables": man.get("tables", []),
                "permissions": man.get("permissions", []),
                "events": man.get("events", {}),
                "ui": man.get("ui", {}),
            } for man in self.active.values()],
            "endpoints": self.endpoints.describe(),
            "panels": self.panels.describe(),
            "events_live": self.bus.catalog(),
        }


# ------------------------------------------------------------- compatibility
def discover(plugins_root):
    return PluginEngine(None, None, {}, plugins_root).discovered


def install(con, bus, product, plugins_root, mailer=None):
    """Legacy entry point used by run.py and the existing tests."""
    engine = PluginEngine(con, bus, product, plugins_root, mailer=mailer)
    return engine.install()
