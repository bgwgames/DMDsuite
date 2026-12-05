"""The Plugin Engine (spec Layer 2): one universal contract for every plugin.

What these tests prove, in owner language:
  * any plugin of any shape installs on the SAME engine - no plugin "types"
  * a plugin may use ONLY the tools its manifest asked for; reaching further is
    REFUSED with a plain-English sentence naming the plugin and the rule
  * turning a plugin off removes exactly what it created - data, permissions,
    routes, panels, settings, listeners - and the rest of the product works
"""
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wsgiref.util import setup_testing_defaults

from engine.core import accounts, auth, db, jobs, totp
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import BuildError, PluginError, PluginEngine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def manifest(fid, capabilities, tables=(), permissions=(), publishes=(),
             subscribes=(), requires=(), office=(), driver=(), options=()):
    return {
        "id": fid, "name": fid.title(), "version": 1,
        "capabilities": list(capabilities), "requires": list(requires),
        "options": list(options),
        "tables": list(tables), "permissions": list(permissions),
        "events": {"publishes": list(publishes), "subscribes": list(subscribes)},
        "ui": {"office_panels": list(office), "driver_panels": list(driver)},
    }


def product(*ids):
    return {"name": "Test product", "version": "0.0.1",
            "plugins": {fid: {"on": True, "options": {}} for fid in ids}}


class BoxFixture(unittest.TestCase):
    """Each test writes its own throw-away plugins into a temp plugins folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "plugins")
        os.makedirs(self.root)
        self.con = db.connect(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def plugin(self, fid, source, man=None):
        folder = os.path.join(self.root, fid)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(man or manifest(fid, []), fh, indent=2)
        with open(os.path.join(folder, "plugin.py"), "w",
                  encoding="utf-8") as fh:
            fh.write(source)

    def engine(self, **plugins):
        for fid, spec in plugins.items():
            self.plugin(fid, spec["code"], spec.get("manifest"))
        return PluginEngine(self.con, EventBus(), product(*plugins), self.root)

    def tables(self):
        return {r[0] for r in self.con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}


class UniversalContract(BoxFixture):

    CODE_RECORDS = (
        "def install(plugin):\n"
        "    plugin.table('fuel_logs', 'id INTEGER PRIMARY KEY, litres REAL')\n"
        "    plugin.on('job.completed',\n"
        "               lambda d: plugin.emit('fuel.logged', d))\n")

    CODE_BEHAVIOUR_ONLY = (
        "def install(plugin):\n"
        "    def note(data):\n"
        "        plugin.emit('reminders.due', data)\n"
        "    plugin.on('job.created', note)\n")

    def test_boxes_of_different_shapes_share_one_engine(self):
        # a records plugin (owns data) and a behaviour-only plugin (owns nothing)
        engine = self.engine(
            fuel={"code": self.CODE_RECORDS,
                  "manifest": manifest("fuel", ["data", "events"],
                                       tables=["fuel_logs"],
                                       publishes=["fuel.logged"],
                                       subscribes=["job.completed"])},
            reminders={"code": self.CODE_BEHAVIOUR_ONLY,
                       "manifest": manifest("reminders", ["events"],
                                           publishes=["reminders.due"],
                                           subscribes=["job.created"])})
        active = engine.install()
        self.assertEqual(sorted(active), ["fuel", "reminders"])
        self.assertIn("fuel_logs", self.tables())
        self.assertNotIn("reminders_rows", self.tables())
        # a behaviour-only plugin leaves NO data behind when switched off
        gone = engine.uninstall("reminders")
        self.assertEqual(gone["tables"], [])
        self.assertIn("fuel", engine.active)

    def test_box_may_act_through_a_core_service(self):
        engine = self.engine(assistant={
            "code": "def install(plugin):\n"
                    "    def open_a_job(data):\n"
                    "        plugin.service('jobs').create_job('from the plugin')\n"
                    "    plugin.on('job.completed', open_a_job)\n",
            "manifest": manifest("assistant", ["events", "services"],
                                 subscribes=["job.completed"])})
        engine.install()
        jid = jobs.create_job(self.con, engine.bus, "trigger")
        jobs.set_status(self.con, engine.bus, jid, "completed")
        titles = [r["title"] for r in self.con.execute(
            "SELECT title FROM jobs ORDER BY id")]
        self.assertEqual(titles, ["trigger", "from the plugin"])

    def test_unknown_tool_is_refused_before_install(self):
        engine = self.engine(teleport={
            "code": "def install(plugin):\n    pass\n",
            "manifest": manifest("teleport", ["teleportation"])})
        errors = engine.check()
        self.assertTrue(any("does not have" in e for e in errors), errors)
        self.assertTrue(any("contract.py" in e for e in errors), errors)

    def test_declared_but_unasked_tool_is_refused(self):
        engine = self.engine(sneaky={
            "code": "def install(plugin):\n    pass\n",
            "manifest": manifest("sneaky", [], tables=["sneaky_rows"])})
        self.assertTrue(any("'data' tool" in e for e in engine.check()))

    def test_two_boxes_cannot_claim_one_table(self):
        engine = self.engine(
            one={"code": "def install(plugin):\n    pass\n",
                 "manifest": manifest("one", ["data"], tables=["shared_rows"])},
            two={"code": "def install(plugin):\n    pass\n",
                 "manifest": manifest("two", ["data"], tables=["shared_rows"])})
        self.assertTrue(any("both claim the table 'shared_rows'" in e
                            for e in engine.check()))

    def test_permissions_must_be_namespaced_by_the_box(self):
        engine = self.engine(naming={
            "code": "def install(plugin):\n    pass\n",
            "manifest": manifest("naming", ["permissions"],
                                 permissions=["jobs.view"])})
        self.assertTrue(any("must start with its own id" in e
                            for e in engine.check()))

    def test_box_requiring_another_installs_after_it(self):
        engine = self.engine(
            base={"code": "def install(plugin):\n    pass\n",
                  "manifest": manifest("base", ["data"], tables=["base_rows"])},
            top={"code": "def install(plugin):\n    pass\n",
                 "manifest": manifest("top", ["data"], tables=["top_rows"],
                                      requires=["base"])})
        self.assertEqual(engine._install_order(product("base", "top")["plugins"]),
                         ["base", "top"])


class RulesAreMechanical(BoxFixture):

    def install_one(self, fid, source, man):
        self.plugin(fid, source, man)
        engine = PluginEngine(self.con, EventBus(), product(fid), self.root)
        return engine

    def test_box_cannot_write_core_data(self):
        engine = self.install_one(
            "greedy",
            "def install(plugin):\n"
            "    plugin.run(\"INSERT INTO jobs(title, status) "
            "VALUES('x','open')\")\n",
            manifest("greedy", ["data"], tables=["greedy_rows"]))
        with self.assertRaises(BuildError) as caught:
            engine.install()
        self.assertIn("core table 'jobs'", str(caught.exception))

    def test_box_cannot_use_a_table_it_never_declared(self):
        engine = self.install_one(
            "loose",
            "def install(plugin):\n"
            "    plugin.run(\"CREATE TABLE IF NOT EXISTS sneaky_here "
            "(id INTEGER)\")\n",
            manifest("loose", ["data"], tables=["mine_rows"]))
        with self.assertRaises(BuildError) as caught:
            engine.install()
        self.assertIn("never declared", str(caught.exception))
        self.assertNotIn("sneaky_here", self.tables())

    def test_box_cannot_read_another_box_data(self):
        self.plugin("alpha", "def install(plugin):\n"
                         "    plugin.table('alpha_rows', 'id INTEGER')\n",
                 manifest("alpha", ["data"], tables=["alpha_rows"]))
        self.plugin("beta", "def install(plugin):\n"
                         "    plugin.rows('SELECT * FROM alpha_rows')\n",
                 manifest("beta", ["data"], tables=["beta_rows"]))
        engine = PluginEngine(self.con, EventBus(), product("alpha", "beta"),
                              self.root)
        with self.assertRaises(BuildError) as caught:
            engine.install()
        message = str(caught.exception)
        self.assertIn("read the data of plugin 'alpha'", message)
        self.assertIn("events", message)   # tells the owner the right channel

    def test_box_cannot_listen_to_an_undeclared_event(self):
        engine = self.install_one(
            "noisy",
            "def install(plugin):\n"
            "    plugin.on('job.completed', lambda d: None)\n",
            manifest("noisy", ["events"], subscribes=["job.created"]))
        with self.assertRaises(BuildError) as caught:
            engine.install()
        message = str(caught.exception)
        self.assertIn("noisy", message)
        self.assertIn("job.completed", message)

    def test_core_data_read_needs_the_reference_tool(self):
        engine = self.install_one(
            "peeking",
            "def install(plugin):\n"
            "    plugin.rows('SELECT * FROM drivers')\n",
            manifest("peeking", ["data"], tables=["peek_rows"]))
        with self.assertRaises(BuildError) as caught:
            engine.install()
        self.assertIn("'reference' tool", str(caught.exception))
        # the same plugin, with the tool declared, is allowed to read core data
        engine = self.install_one(
            "peeking",
            "def install(plugin):\n"
            "    plugin.rows('SELECT * FROM drivers')\n",
            manifest("peeking", ["data", "reference"], tables=["peek_rows"]))
        active = engine.install()
        self.assertIn("peeking", active)

    def test_legacy_three_argument_box_still_works(self):
        self.plugin("oldstyle",
                 "def install(con, bus, cfg):\n"
                 "    con.execute(\"CREATE TABLE IF NOT EXISTS old_rows "
                 "(id INTEGER PRIMARY KEY, note TEXT)\")\n"
                 "    bus.subscribe('job.completed', lambda d: None)\n",
                 manifest("oldstyle", ["data", "events"], tables=["old_rows"],
                          subscribes=["job.completed"]))
        PluginEngine(self.con, EventBus(), product("oldstyle"),
                      self.root).install()
        self.assertIn("old_rows", self.tables())


class FeatureDesk(BoxFixture):
    """The core serves a plugin's own routes and panels, then forgets them."""

    def setUp(self):
        super().setUp()
        self.plugin("quickbooks",
                 "def show(call):\n"
                 "    rows = call.con.execute('SELECT id, note FROM qb_rows "
                 "ORDER BY id').fetchall()\n"
                 "    return {'rows': [dict(r) for r in rows]}\n"
                 "\n"
                 "def install(plugin):\n"
                 "    plugin.table('qb_rows', 'id INTEGER PRIMARY KEY, "
                 "note TEXT')\n"
                 "    plugin.run(\"INSERT INTO qb_rows(note) VALUES('one')\")\n"
                 "    plugin.allow('quickbooks.view', role='owner')\n"
                 "    plugin.route('GET', '/api/quickbooks/rows', show, "
                 "'quickbooks.view')\n"
                 "    plugin.panel('office', 'quickbooks', "
                 "\"QuickBooks report\")\n"
                 "    plugin.setting('units', 'imperial')\n",
                 manifest("quickbooks",
                          ["data", "permissions", "endpoints", "panels",
                           "settings"],
                          tables=["qb_rows"], permissions=["quickbooks.view"],
                          office=["quickbooks"]))
        self.engine = PluginEngine(self.con, EventBus(),
                                    product("quickbooks"), self.root)
        self.engine.install()
        self.app = make_app(self.con, self.engine.bus,
                            plugin_routes=self.engine.endpoints,
                            plugin_panels=self.engine.panels)

    def call(self, method, path, body=None, token=None):
        env = {}
        setup_testing_defaults(env)
        env["REQUEST_METHOD"] = method
        env["PATH_INFO"] = path
        payload = json.dumps(body or {}).encode()
        env["wsgi.input"] = io.BytesIO(payload)
        env["CONTENT_LENGTH"] = str(len(payload))
        if token:
            env["HTTP_AUTHORIZATION"] = "Bearer " + token
        status = {}
        chunks = self.app(env, lambda s, h: status.setdefault("status", s))
        return status["status"], json.loads(b"".join(chunks).decode() or b"null")

    def owner_token(self, role="owner"):
        accounts.create_user(self.con, "boss", "The Boss", role,
                             password="pw-12345678")
        secret, _ = accounts.enroll_2fa(self.con, 1)
        return auth.sign_in(self.con, self.engine.bus, "boss",
                            "pw-12345678", totp.totp_code(secret))

    def test_core_serves_the_box_route(self):
        token = self.owner_token()
        status, body = self.call("GET", "/api/quickbooks/rows", token=token)
        self.assertEqual(status, "200 OK")
        self.assertEqual([r["note"] for r in body["rows"]], ["one"])

    def test_signed_out_gets_nothing(self):
        self.assertEqual(self.call("GET", "/api/quickbooks/rows")[0],
                         "401 Unauthorized")

    def test_role_without_the_permission_is_refused(self):
        token = self.owner_token(role="driver")   # new roles start empty
        status, body = self.call("GET", "/api/quickbooks/rows", token=token)
        self.assertEqual(status, "403 Forbidden")
        self.assertIn("quickbooks.view", body["error"])

    def test_ui_shell_sees_the_panel(self):
        panels = self.call("GET", "/api/panels",
                           token=self.owner_token())[1]["office"]
        self.assertEqual([(p["plugin"], p["id"]) for p in panels],
                         [("quickbooks", "quickbooks")])

    def test_turning_the_box_off_removes_exactly_it(self):
        token = self.owner_token()
        gone = self.engine.uninstall("quickbooks")
        self.assertEqual(gone["tables"], ["qb_rows"])
        self.assertEqual(gone["permissions"], ["quickbooks.view"])
        self.assertEqual(gone["endpoints"], ["GET /api/quickbooks/rows"])
        self.assertEqual(gone["panels"], ["office:quickbooks"])
        self.assertEqual(gone["settings"], ["quickbooks.units"])
        self.assertNotIn("qb_rows", self.tables())
        # the core is intact and the product still works end to end
        jid = jobs.create_job(self.con, self.engine.bus, "after removal")
        jobs.set_status(self.con, self.engine.bus, jid, "completed")
        self.assertEqual(self.call("GET", "/api/quickbooks/rows",
                                   token=token)[0], "404 Not Found")
        self.assertEqual(self.call("GET", "/api/panels",
                                   token=token)[1], {"office": [],
                                                     "driver": []})
        self.assertNotIn("quickbooks",
                         [r["id"] for r in self.con.execute(
                             "SELECT id FROM installed_features")])

    def test_removal_refused_while_a_box_still_needs_it(self):
        self.plugin("base", "def install(plugin):\n    pass\n",
                 manifest("base", ["data"], tables=["base_rows"]))
        self.plugin("top", "def install(plugin):\n    pass\n",
                 manifest("top", ["data"], tables=["top_rows"],
                          requires=["base"]))
        engine = PluginEngine(self.con, EventBus(), product("base", "top"),
                              self.root)
        engine.install()
        with self.assertRaises(BuildError) as caught:
            engine.uninstall("base")
        self.assertIn("used by top", str(caught.exception))

    def test_knowledge_describes_the_build(self):
        bundle = self.engine.knowledge()
        self.assertIn("quickbooks", [f["id"] for f in bundle["plugins"]])
        self.assertEqual(bundle["endpoints"][0]["path"],
                         "/api/quickbooks/rows")
        self.assertTrue(bundle["tools"])   # the tool cabinet is documented too


class ShippedSampleStillProvesThePipeline(BoxFixture):
    """The repo's own sample plugin keeps working under the new contract."""

    def test_sample_installs_and_is_reversible(self):
        with open(os.path.join(ROOT, "products", "first_call",
                               "product.json"), encoding="utf-8") as fh:
            prod = json.load(fh)
        engine = PluginEngine(self.con, EventBus(), prod,
                               os.path.join(ROOT, "plugins"))
        engine.install()
        self.assertIn("sample_items", self.tables())
        gone = engine.uninstall("sample")
        self.assertEqual(gone["tables"], ["sample_items"])
        self.assertNotIn("sample_items", self.tables())
        jid = jobs.create_job(self.con, engine.bus, "core still works")
        jobs.set_status(self.con, engine.bus, jid, "completed")


if __name__ == "__main__":
    unittest.main()
