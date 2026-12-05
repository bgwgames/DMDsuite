"""Plain-English failures raised by the Plugin Engine.

PluginError is a ValueError so the core web layer already turns it into a
400 Bad Request with the message shown to the customer. BuildError means a
plugin broke a contract BEFORE anything was installed: the builder refuses the
build (spec rule 3 + D7).
"""


class PluginError(ValueError):
    """A plugin tried to use a tool it never declared."""


class BuildError(Exception):
    """A manifest broke the contract; the build is refused."""
