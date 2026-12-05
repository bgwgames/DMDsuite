"""PLUGEN - the Plugin Engine (spec Layer 2, decisions D6+D8): the
foundation every plugin is built on; the ONLY thing that talks to them.

Public surface:

    PluginEngine(con, bus, product, plugins_root, mailer=None)
        .check()      plain-English problems with this build, before install
        .install()    guarded toolkit per plugin; records what is switched on
        .uninstall(fid) removes exactly what that plugin declared
        .endpoints / .panels   the registration desk the core web layer consults
        .knowledge()  machine-readable description of this build

`install()` and `validate_product()` are kept as thin wrappers so existing
callers (run.py, tools/build.py, the tests) work unchanged.
"""
from .engine import (PluginEngine, discover, install, selected_plugins,
                     validate_product)
from .contract import TOOLS, tool_help, validate_manifest
from .errors import BuildError, PluginError
from .guard import Box, GuardedBus, GuardedConnection
from .registry import EndpointRegistry, PanelRegistry

__all__ = ["PluginEngine", "discover", "install", "selected_plugins",
           "validate_product", "TOOLS", "tool_help", "validate_manifest",
           "BuildError", "PluginError", "Box", "GuardedBus",
           "GuardedConnection", "EndpointRegistry", "PanelRegistry"]
