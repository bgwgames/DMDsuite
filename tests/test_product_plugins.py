"""D14 scope: product-exclusive plugins (products/<name>/plugins/).

A plugin in the global plugins/ folder may be switched on by ANY product; a
plugin in a product's own plugins/ folder is visible to THAT product only.
The PLUGEN contract is identical - only visibility differs.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.core import db
from engine.core.events import EventBus
from engine.plugins import PluginEngine


def manifest(fid, capabilities, publishes=(), subscribes=()):
    return {"id": fid, "name": fid.title(), "version": 1,
            "capabilities": list(capabilities), "requires": [], "options": [],
            "tables": [], "permissions": [],
            "events": {"publishes": list(publishes),
                       "subscribes": list(subscribes)},
            "ui": {}}


def product(*ids):
    return {"name": "P", "version": "0.0.1",
            "plugins": {fid: {"on": True, "options": {}} for fid in ids}}


class ProductScope(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.global_root = os.path.join(root, "plugins")
        self.p1_root = os.path.join(root, "products", "p1", "plugins")
        os.makedirs(self.global_root)
        os.makedirs(self.p1_root)
        # a global plugin every product may use + a p1-exclusive plugin
        self._box(self.global_root, "shared", publishes=["shared.hello"])
        self._box(self.p1_root, "p1_only", publishes=["p1_only.hello"])

    def tearDown(self):
        self.tmp.cleanup()

    def _box(self, root, fid, publishes=(), subscribes=("job.created",)):
        folder = os.path.join(root, fid)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(manifest(fid, ["events"], publishes, subscribes), fh)
        with open(os.path.join(folder, "plugin.py"), "w",
                  encoding="utf-8") as fh:
            fh.write("def install(plugin):\n"
                     "    plugin.on('job.created', lambda d: "
                     "plugin.emit('%s.hello', d))\n" % fid)

    def engine(self, prod, with_p1=False):
        extra = [self.p1_root] if with_p1 else []
        return PluginEngine(db.connect(":memory:"), EventBus(), prod,
                             self.global_root, extra_roots=extra)

    def test_product_sees_its_own_boxes_and_the_globals(self):
        engine = self.engine(product("shared", "p1_only"), with_p1=True)
        active = engine.install()
        self.assertEqual(sorted(active), ["p1_only", "shared"])

    def test_other_products_cannot_see_a_product_box(self):
        engine = self.engine(product("p1_only"))   # no p1 folder
        errors = engine.check()
        self.assertTrue(any("Unknown plugin 'p1_only'" in e for e in errors))

    def test_same_id_in_two_folders_is_refused(self):
        self._box(self.p1_root, "shared", publishes=["shared.hello"])
        engine = self.engine(product("shared"), with_p1=True)
        errors = engine.check()
        self.assertTrue(any("two plugin folders" in e for e in errors))

    def test_root_for_points_at_the_owning_folder(self):
        engine = self.engine(product("shared", "p1_only"), with_p1=True)
        self.assertEqual(engine.root_for("shared"), self.global_root)
        self.assertEqual(engine.root_for("p1_only"), self.p1_root)
