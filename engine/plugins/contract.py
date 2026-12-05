"""PLUGEN - the Plugin Engine's contract: the tool cabinet + manifest
validation.

UNIVERSAL by design (owner decision D6). There is no closed list of plugin
"kinds". Instead every plugin declares which TOOLS it wants from the Plugin
Engine, and the Plugin Engine hands over exactly those and nothing more. A
new type of plugin (a records plugin, a reports plugin that talks to an outside
accounting system, a lookup plugin, a behaviour-only plugin) is supported by
mixing tools; if a genuinely new tool is ever needed it is added ONCE here,
in TOOLS - the core and every existing plugin stay untouched.

"kind" is an optional free-text label used for grouping in diagnostics and
the knowledge bundle. It NEVER changes how a plugin is installed, so it can
never become a special case.
"""

TOOLS = {
    "data": "own the tables this plugin declares (rule 2)",
    "events": "listen to declared events and publish its own",
    "permissions": "register the permission ids it declares",
    "endpoints": "register its own API routes under /api/<id>/",
    "panels": "offer office/driver UI panels it declares",
    "settings": "keep its own namespaced settings",
    "reference": "READ core data (never write core tables)",
    "services": "call core services to act on core data",
    "mail": "send through the core mailer",
    # Two network doors exist in CORE (engine/core/netio.py) and a plugin may
    # only use them through this cabinet - a plugin has NO network code of its
    # own, so the forbidden-pattern scan stays honest (D9). The ENGINE performs
    # the transfer, under the guard, on the plugin's behalf.
    "runner": "talk to the OWNER's own model server, loopback only (D22)",
    "web": "carry public knowledge in over https + a host allowlist (D23)",
}

REQUIRED = ["id", "name", "version", "capabilities", "tables",
            "permissions", "events", "ui"]


def _is_list(value):
    return isinstance(value, list)


def validate_manifest(man, core_tables, owners):
    """Return plain-English errors for one manifest.

    core_tables: the table names the core owns.
    owners:      {table_name: feature_id} for plugins already accounted for,
                 used to catch two plugins claiming the same data.
    """
    errors = []
    for field in REQUIRED:
        if field not in man:
            errors.append("manifest for '%s' is missing '%s'."
                          % (man.get("id", "?"), field))
    if errors:
        return errors

    fid = man["id"]
    if not isinstance(man["capabilities"], list):
        errors.append("manifest for '%s': capabilities must be a list." % fid)
        return errors
    for tool in man["capabilities"]:
        if tool not in TOOLS:
            errors.append(
                "The plugin '%s' asked for a tool called '%s', which the "
                "Plugin Engine does not have. Available tools: %s. "
                "If a new kind of plugin really needs a new tool, add it once "
                "in engine/plugins/contract.py so every plugin on the engine "
                "can use it."
                % (fid, tool, ", ".join(sorted(TOOLS))))

    # declared data must match the tools asked for - nothing undeclared,
    # nothing declared-but-ungranted (spec: "a plugin cannot silently do
    # anything undeclared").
    if man["tables"] and "data" not in man["capabilities"]:
        errors.append("The plugin '%s' declares tables but did not ask for the "
                      "'data' tool." % fid)
    if "data" in man["capabilities"] and not man["tables"]:
        errors.append("The plugin '%s' asks for the 'data' tool but declares no "
                      "tables. Remove the tool or declare its tables." % fid)
    if man["permissions"] and "permissions" not in man["capabilities"]:
        errors.append("The plugin '%s' declares permissions but did not ask for "
                      "the 'permissions' tool." % fid)
    for ev_key in ("publishes", "subscribes"):
        if man["events"].get(ev_key) and "events" not in man["capabilities"]:
            errors.append("The plugin '%s' uses events (%s) but did not ask for "
                          "the 'events' tool." % (fid, ev_key))
    for surface in ("office_panels", "driver_panels"):
        if man["ui"].get(surface) and "panels" not in man["capabilities"]:
            errors.append("The plugin '%s' offers UI panels but did not ask for "
                          "the 'panels' tool." % fid)
    if not _is_list(man["tables"]) or not _is_list(man["permissions"]):
        errors.append("manifest for '%s': tables and permissions must be lists." % fid)
    if not isinstance(man["events"], dict) or not isinstance(man["ui"], dict):
        errors.append("manifest for '%s': events and ui must be objects." % fid)

    for table in man["tables"]:
        if table in core_tables:
            errors.append("The plugin '%s' claims the core table '%s' as its own. "
                          "Core data belongs to the core." % (fid, table))
        elif table in owners and owners[table] != fid:
            errors.append("The plugins '%s' and '%s' both claim the table '%s'. "
                          "One owner per table (rule 2)."
                          % (fid, owners[table], table))

    for perm in man["permissions"]:
        if not perm.startswith(fid + "."):
            errors.append("The plugin '%s' declares permission '%s'. Its permissions "
                          "must start with its own id, so they stay namespaced."
                          % (fid, perm))
    for event in man["events"].get("publishes", []):
        if not event.startswith(fid + "."):
            errors.append("The plugin '%s' publishes '%s'. Events a plugin publishes "
                          "must start with its own id." % (fid, event))

    for req in man.get("requires", []):
        if req == fid:
            errors.append("The plugin '%s' says it needs itself." % fid)

    if "kind" in man and not isinstance(man["kind"], str):
        errors.append("manifest for '%s': kind is a label for reports only; "
                      "it must be a short string." % fid)
    return errors


def tool_help():
    """Plain-English list of the cabinet - used by the Support App later."""
    return [{"tool": t, "meaning": TOOLS[t]} for t in sorted(TOOLS)]
