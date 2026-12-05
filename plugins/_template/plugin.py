"""Copy this folder to create a new plugin, then fill it in.

UNIVERSAL: there is no list of plugin "types" to choose from. You declare
in manifest.json which TOOLS you want from the Plugin Engine (capabilities),
and this file may use those tools and nothing else. A records plugin, a reports
plugin that talks to an outside accounting system, a lookup plugin and a behaviour-
only plugin are all the same shape - they just ask for different tools. If a
genuinely new tool is ever needed, it is added ONCE in
engine/plugins/contract.py (TOOLS) and every plugin can then use it.

Rules that the engine enforces for you (spec 4):
  * rule 1: no other plugin's data or code - exchange information through events
  * rule 2: you own only the tables your manifest declares
  * rule 3: a plugin that breaks a rule fails the BUILD, never the customer
install() runs once per start-up with this customer's chosen sub-plugins in
plugin.options. Anything the engine did not hand out is removed again when
the plugin is switched off, which is what makes removal safe.
"""


def show_rows(call):
    """The plugin's own API route. `call` carries the signed-in user, the
    request body and this plugin's guarded data access."""
    rows = call.con.execute(
        "SELECT id, note FROM my_feature_rows ORDER BY id DESC LIMIT 50").fetchall()
    return {"rows": [dict(r) for r in rows]}


def install(plugin):
    # tool: data - create ONLY tables declared in the manifest
    plugin.table("my_feature_rows",
                  "id INTEGER PRIMARY KEY, note TEXT, at REAL")

    # tool: events - listen to a core event if the sub-plugin is ON
    if plugin.options.get("extra_thing", False):
        def on_job_completed(data):
            plugin.run("INSERT INTO my_feature_rows(note, at) VALUES(?,?)",
                        ("job %s completed" % data["job_id"], 0))
            plugin.con.commit()
            plugin.emit("my_feature.happened", data)
        plugin.on("job.completed", on_job_completed)

    # tool: permissions - register declared permissions (namespaced by id)
    plugin.allow("my_feature.view", role="owner")
    plugin.allow("my_feature.edit")

    # tool: endpoints - the core serves these under /api/my_feature/* only
    plugin.route("GET", "/api/my_feature/rows", show_rows, "my_feature.view")

    # tool: panels - tells the UI shell which screens this plugin provides
    plugin.panel("office", "my_feature", "My plugin")
    plugin.con.commit()
