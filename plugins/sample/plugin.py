"""Sample plugin: proves the plug-in pipeline end to end.

It asks the Plugin Engine for four tools - data, events, permissions,
panels - and receives nothing else. Copy plugins/_template for a new plugin.
Rules (spec 4): touch only your declared tables, talk to other plugins only
through events.
"""
import time


def install(plugin):
    # "data" tool: creates the table this plugin declared (rule 2)
    plugin.table("sample_items",
                  "id INTEGER PRIMARY KEY, note TEXT, at REAL")

    if plugin.options.get("notes", True):
        # "events" tool: react to a core event without importing anything else.
        # Sub-plugin OFF: this listener is never registered and the event
        # simply goes to nobody.
        def on_job_completed(data):
            plugin.run("INSERT INTO sample_items(note, at) VALUES(?,?)",
                        ("job %s completed" % data["job_id"], time.time()))
            plugin.con.commit()
            plugin.emit("sample.added", data)
        plugin.on("job.completed", on_job_completed)

    # "permissions" + "panels" tools: registered through the engine so turning
    # this plugin off also removes them again.
    plugin.allow("sample.view")
    plugin.panel("office", "sample", "Sample log")
    plugin.con.commit()
