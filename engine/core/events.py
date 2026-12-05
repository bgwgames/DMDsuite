"""Event bus: the message board (spec rule 1).

Core and plugins publish events; anyone may subscribe, but a plugin may
only subscribe to events it declares in its manifest. Events carry plain
data only - never live connections into another plugin. Removing a
listener means its event simply goes to nobody. Nothing breaks.
"""

class EventBus:
    def __init__(self):
        self._subs = {}
        # Chaos rule: a broken listener must never stop the other listeners
        # or the publisher. Failures are recorded here in plain English -
        # visible, never silently swallowed - and the core operation goes on.
        self.errors = []

    def subscribe(self, event, fn):
        self._subs.setdefault(event, []).append(fn)

    def unsubscribe(self, event, fn):
        """Used by the Plugin Engine when a plugin is removed: dropping its
        listeners is what makes removal safe. Missing entries are ignored."""
        subs = self._subs.get(event, [])
        if fn in subs:
            subs.remove(fn)
        if not subs:
            self._subs.pop(event, None)

    def listeners(self, event):
        return list(self._subs.get(event, []))

    def publish(self, event, data=None):
        for fn in list(self._subs.get(event, [])):
            try:
                fn(data)
            except Exception as broken:
                # a sick plugin must not take down the board (rule 1, chaos
                # test): record it in plain English and deliver to the rest
                self.errors.append({"event": event,
                                    "error": "%s: %s"
                                             % (type(broken).__name__,
                                                broken)})

    @property
    def events(self):
        return sorted(self._subs)

    def catalog(self):
        """Machine-readable: every event with a live listener and how many."""
        return {e: len(fns) for e, fns in sorted(self._subs.items())}
