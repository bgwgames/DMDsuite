"""The registration desk: where a plugin's own routes and panels are kept.

The core stays plugin-agnostic (rule: core knows no plugin). It only asks
this desk "did some plugin register this path?" and enforces the permission the
plugin declared. Removing a plugin removes exactly its entries here - which is
half of the "remove anything, nothing breaks" guarantee.
"""
import re


def _compile(path):
    """/api/fuel/logs/<id> -> regex with named parts. Core paths are never
    reachable from here because a plugin's path must start with its own prefix."""
    parts = []
    for segment in path.strip("/").split("/"):
        if segment.startswith("<") and segment.endswith(">"):
            parts.append("(?P<%s>[^/]+)" % segment[1:-1])
        elif segment == "*":
            parts.append("(?P<rest>.*)")
        else:
            parts.append(re.escape(segment))
    return re.compile("^/" + "/".join(parts) + "$")


class EndpointRegistry:
    def __init__(self):
        self._routes = []

    def register(self, feature_id, method, path, handler, permission=None,
                 con=None, bus=None):
        # con/bus are the plugin's OWN guarded toolkit: a route handler therefore
        # still cannot reach outside the plugin's declared data.
        self._routes.append({"plugin": feature_id, "method": method.upper(),
                             "path": path, "regex": _compile(path),
                             "handler": handler, "permission": permission,
                             "con": con, "bus": bus})

    def resolve(self, path, method):
        for route in self._routes:
            if route["method"] != method.upper():
                continue
            match = route["regex"].match(path)
            if match:
                found = dict(route)
                found["params"] = {k: v for k, v in match.groupdict().items()}
                return found
        return None

    def remove(self, feature_id):
        kept, gone = [], []
        for route in self._routes:
            if route["plugin"] == feature_id:
                gone.append("%s %s" % (route["method"], route["path"]))
            else:
                kept.append(route)
        self._routes = kept
        return gone

    def describe(self):
        """Sorted by a KEY, not by the dicts: a plugin with more than one route
        used to make this raise a TypeError (the DMDagent plugin, with twenty
        routes, is what found it)."""
        return sorted(({"plugin": r["plugin"], "method": r["method"],
                       "path": r["path"], "permission": r["permission"]}
                      for r in self._routes),
                      key=lambda item: (item["plugin"], item["method"],
                                        item["path"]))


class PanelRegistry:
    def __init__(self):
        self._panels = {"office": [], "driver": []}

    def register(self, feature_id, surface, panel_id, label=None):
        if surface not in self._panels:
            raise ValueError(
                "Unknown UI surface '%s'. The apps are: %s."
                % (surface, ", ".join(sorted(self._panels))))
        self._panels[surface].append({"plugin": feature_id, "id": panel_id,
                                      "label": label or panel_id})

    def remove(self, feature_id):
        gone = []
        for surface in self._panels:
            kept = [p for p in self._panels[surface] if p["plugin"] != feature_id]
            gone.extend("%s:%s" % (surface, p["id"])
                        for p in self._panels[surface] if p["plugin"] == feature_id)
            self._panels[surface] = kept
        return gone

    def describe(self):
        """What the UI shell reads: load only panels present in this build."""
        out = {}
        for surface, panels in self._panels.items():
            out[surface] = sorted(
                [{"plugin": p["plugin"], "id": p["id"], "label": p["label"]}
                 for p in panels],
                key=lambda p: p["plugin"] + ":" + p["id"])
        return out
