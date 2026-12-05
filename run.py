"""Run a product locally:  python run.py [product_name]   (default: first_call)"""
import json
import os
import sys
import threading
import time
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

from engine.core import backups, db, mail
from engine.core.events import EventBus
from engine.core.web import make_app
from engine.plugins import PluginEngine

ROOT = os.path.dirname(os.path.abspath(__file__))

class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

def main():
    product_name = sys.argv[1] if len(sys.argv) > 1 else "first_call"
    with open(os.path.join(ROOT, "products", product_name, "product.json"),
              encoding="utf-8") as fh:
        product = json.load(fh)
    data_dir = os.path.join(ROOT, "data")
    con = db.connect(os.path.join(data_dir, product_name + ".db"))
    db.init(con)
    bus = EventBus()
    mailer = mail.make_mailer(con, data_dir)
    # D14 scope: this product may carry its OWN plugins in
    # products/<name>/plugins/ - visible to this product only.
    extra_roots = []
    product_plugins = os.path.join(ROOT, "products", product_name, "plugins")
    if os.path.isdir(product_plugins):
        extra_roots.append(product_plugins)
    engine = PluginEngine(con, bus, product,
                           os.path.join(ROOT, "plugins"), mailer=mailer,
                           extra_roots=extra_roots)
    active = engine.install()
    app = make_app(con, bus, mailer, data_dir=data_dir,
                   plugin_routes=engine.endpoints,
                   plugin_panels=engine.panels)

    def nightly_backups():
        # bounded backups (spec 8): at most one per day, keep the last 10
        while True:
            time.sleep(3600)
            try:
                made = backups.maybe_backup(con, data_dir, bus)
                if made:
                    print("backup written: %s" % os.path.basename(made))
                    sys.stdout.flush()
            except Exception as e:  # a bad backup must never kill the server
                print("backup failed: %s" % e)
                sys.stdout.flush()

    threading.Thread(target=nightly_backups, daemon=True).start()

    port = int(os.environ.get("PORT", "8000"))
    print("Dispatch Engine - %s" % product["name"])
    print("Active plugins: %s" % (", ".join(sorted(active)) or "(none)"))
    print("Plugin endpoints: %s" % ", ".join(
        "%s %s" % (r["method"], r["path"]) for r in engine.endpoints.describe())
        or "(none)")
    print("Plugin panels: %s" % ", ".join(
        "%s:%s" % (p["plugin"], p["id"])
        for panels in engine.panels.describe().values() for p in panels)
        or "(none)")
    print("API: http://localhost:%d/api/health" % port)
    sys.stdout.flush()
    with make_server("127.0.0.1", port, app, server_class=Server) as server:
        server.serve_forever()

if __name__ == "__main__":
    main()
