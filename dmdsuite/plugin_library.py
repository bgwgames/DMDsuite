"""The Plugin Library: one shelf of saved plugins, switchable per office.

PLUGEN is the Plugin Engine (spec Layer 2). Every plugin ever built lives in
the plugins/ shelf (a folder with a manifest.json + plugin.py) or, for one
customer only, in products/<office>/plugins/. This module is the manager the
dashboard's Plugin Library tab talks to:

    scan_library()   every saved plugin: name, version, capabilities, deps
    scan_offices()   every customer office and which plugins it has ON
    enable(office, plugin)    switch one ON  - proof first, save second
    disable(office, plugin)   switch one OFF - proof first, save second
    create_office(name, company, plugins)   a brand-new office, pre-loaded

The guarantee that makes switching safe (rule 3, D7): a change is only ever
saved AFTER a throw-away in-memory engine installs the whole candidate
combination and comes back clean. If the combination would break - a missing
dependency, a plugin that declares a rule the guard refuses - NOTHING is
written and the plain-English reason comes back instead. An office can never
be left switched on with a combination the engine rejects.
"""
import copy
import json
import os
import re
import sqlite3

from engine.core.events import EventBus
from engine.plugins import BuildError, PluginEngine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBRARY_ROOT = os.path.join(ROOT, "plugins")          # the shelf
OFFICES_ROOT = os.path.join(ROOT, "products")         # the customers


class LibraryError(Exception):
    """Refused in plain English - the caller shows the message to the owner."""


def _slug(name):
    """first_call-style folder id for a customer name."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return slug or "office"


def _office_dir(office_id):
    """Valid id shape only - the folder may not exist yet (create_office).
    Reading a product DOES require product.json; see _read_product."""
    if not re.fullmatch(r"[a-z0-9_]+", office_id or ""):
        raise LibraryError("'%s' is not a valid office id." % office_id)
    return os.path.join(OFFICES_ROOT, office_id)


def _read_product(office_id):
    path = os.path.join(_office_dir(office_id), "product.json")
    if not os.path.isfile(path):
        raise LibraryError("The office '%s' does not exist." % office_id)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _write_product(office_id, product):
    path = os.path.join(_office_dir(office_id), "product.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(product, fh, indent=2)
    os.replace(tmp, path)


def _office_plugins_root(office_id):
    """Products may carry their OWN plugins (D14 scope): products/<id>/plugins/."""
    return os.path.join(OFFICES_ROOT, office_id, "plugins")


# ----------------------------------------------------------------- the shelf
def scan_library():
    """Every saved plugin in the shelf (and in any office's private folder).

    Folders starting with '_' are scaffolds (_template) - listed as the
    template they are, never offered as switchable plugins."""
    entries = []
    engine = PluginEngine(None, None, {}, LIBRARY_ROOT)
    for fid, (folder, man) in sorted(engine.discovered.items()):
        entries.append({
            "id": fid, "folder": folder, "name": man.get("name", fid),
            "version": man.get("version", "0.0.0"),
            "kind": man.get("kind", "plugin"),
            "description": man.get("description", ""),
            "capabilities": man.get("capabilities", []),
            "requires": man.get("requires", []),
            "scope": "product" if folder.startswith("_") else "global",
            "template": folder.startswith("_"),
        })
    private = []
    if os.path.isdir(OFFICES_ROOT):
        for office_id in sorted(os.listdir(OFFICES_ROOT)):
            proot = os.path.join(OFFICES_ROOT, office_id, "plugins")
            if not os.path.isdir(proot):
                continue
            off_engine = PluginEngine(None, None, {}, proot)
            for fid, (folder, man) in sorted(off_engine.discovered.items()):
                private.append({
                    "id": fid, "folder": folder, "name": man.get("name", fid),
                    "version": man.get("version", "0.0.0"),
                    "kind": man.get("kind", "plugin"),
                    "description": man.get("description", ""),
                    "capabilities": man.get("capabilities", []),
                    "requires": man.get("requires", []),
                    "scope": "office", "office": office_id,
                })
    return entries + private


def scan_offices():
    """Every customer office with its plugin switches, plus which saved
    plugins are on vs available."""
    library = {p["id"]: p for p in scan_library() if not p.get("template")}
    offices = []
    if os.path.isdir(OFFICES_ROOT):
        for office_id in sorted(os.listdir(OFFICES_ROOT)):
            try:
                product = _read_product(office_id)
            except (LibraryError, OSError, ValueError):
                continue
            on = sorted(fid for fid, cfg in product.get("plugins", {}).items()
                        if cfg.get("on"))
            offices.append({
                "id": office_id,
                "name": product.get("name", office_id),
                "company": (product.get("branding") or {}).get("company", ""),
                "version": product.get("version", "0.0.0"),
                "apps": product.get("apps", []),
                "plugins_on": on,
                "available": sorted(library),
                "private": sorted(
                    p["id"] for p in scan_library()
                    if p.get("scope") == "office" and p.get("office") == office_id),
            })
    return offices


# ----------------------------------------------------------------- the proof
def proof(office_id, product):
    """Would this office work with this combination? Installs the whole thing
    on a throw-away in-memory database. Returns None when it is clean,
    otherwise the plain-English reasons (a string)."""
    con = sqlite3.connect(":memory:")
    try:
        bus = EventBus()
        engine = PluginEngine(con, bus, product, LIBRARY_ROOT,
                              extra_roots=[_office_plugins_root(office_id)])
        engine.install()
        return None
    except BuildError as e:
        return str(e)
    finally:
        con.close()


def _save_candidate(office_id, product, message_ok):
    """Proof first, save second. Nothing is written unless the engine comes
    back clean from the throw-away install."""
    broken = proof(office_id, product)
    if broken:
        raise LibraryError(broken)
    _write_product(office_id, product)
    return message_ok


# ------------------------------------------------------------------ switches
def enable(office_id, plugin_id, options=None):
    product = _read_product(office_id)
    library = {p["id"] for p in scan_library()}
    if plugin_id not in library:
        raise LibraryError("The plugin '%s' is not in the library." % plugin_id)
    product.setdefault("plugins", {})[plugin_id] = {
        "on": True, "options": options or {}}
    man = next(p for p in scan_library() if p["id"] == plugin_id)
    return _save_candidate(
        office_id, product,
        "'%s' is switched on for %s." % (man["name"],
                                          product.get("name", office_id)))


def disable(office_id, plugin_id):
    product = _read_product(office_id)
    if plugin_id not in product.get("plugins", {}):
        raise LibraryError("The office '%s' does not have the plugin '%s'."
                           % (office_id, plugin_id))
    product["plugins"][plugin_id]["on"] = False
    return _save_candidate(
        office_id, product,
        "'%s' is switched off for %s."
        % (plugin_id, product.get("name", office_id)))


# -------------------------------------------------------------- new offices
def create_office(name, company=None, plugins=None):
    """A brand-new customer office, built from the library: pick which saved
    plugins it starts with. Same guarantee - the chosen combination is proven
    on a throw-away engine before its product.json is ever written."""
    office_id = _slug(name)
    if os.path.exists(os.path.join(OFFICES_ROOT, office_id)):
        raise LibraryError("An office called '%s' already exists "
                           "(folder '%s')." % (name, office_id))
    library = {p["id"] for p in scan_library()}
    wanted = list(dict.fromkeys(plugins or []))
    for fid in wanted:
        if fid not in library:
            raise LibraryError("The plugin '%s' is not in the library." % fid)
    product = {
        "name": name,
        "version": "0.1.0",
        "plugins": {fid: {"on": True, "options": {}} for fid in wanted},
        "apps": ["office", "driver", "owner", "support"],
        "branding": {"company": company or name, "color": "#1a3d6e"},
    }
    os.makedirs(os.path.join(OFFICES_ROOT, office_id), exist_ok=True)
    _save_candidate(office_id, product,
                    "The office '%s' is ready with %d plugin%s."
                    % (name, len(wanted), "" if len(wanted) == 1 else "s"))
    return office_id


def snapshot():
    """What the Plugin Library tab needs in one call."""
    return {"library": [p for p in scan_library() if not p.get("template")],
            "offices": scan_offices()}
