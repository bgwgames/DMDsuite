"""SGEN - ONE PROCESS PER BUSINESS (decision D11, TENANT RULE).

This module IS a tenant: a single isolated process that opens exactly
one SQLite database (its own) and serves exactly one product. It never
sees any other tenant's data - isolation is not a rule we follow, it is
the shape of the program.

Started by the fleet runner as:
    python -m engine.fleet.tenant --dir <tenant dir> --port <port>
        [--plugins-root <repo>/plugins] [--extra-roots ...]
The tenant dir holds product.json (its checkbox file) and receives its
tenant.db, outbox.txt and bounded backups.
"""
import argparse
import json
import os
import sys
import threading
import time


def serve_tenant(tenant_dir, port, plugins_root, extra_roots=()):
    """Wire up this tenant exactly like run.py wires a product - but the
    database and everything else live INSIDE the tenant dir."""
    from engine.core import backups, db, mail
    from engine.core.events import EventBus
    from engine.core.web import make_app
    from engine.plugins import PluginEngine

    with open(os.path.join(tenant_dir, "product.json"), encoding="utf-8") \
            as fh:
        product = json.load(fh)
    con = db.connect(os.path.join(tenant_dir, "tenant.db"))
    db.init(con)
    bus = EventBus()
    mailer = mail.make_mailer(con, tenant_dir)
    engine = PluginEngine(con, bus, product, plugins_root, mailer=mailer,
                           extra_roots=list(extra_roots))
    active = engine.install()
    app = make_app(con, bus, mailer, data_dir=tenant_dir,
                   plugin_routes=engine.endpoints,
                   plugin_panels=engine.panels,
                   platform_token=os.environ.get("SGEN_PLATFORM_TOKEN") or None)

    def nightly_backups():
        # per-tenant bounded backups (CORE): keep the last 10
        while True:
            time.sleep(3600)
            try:
                made = backups.maybe_backup(con, tenant_dir, bus)
                if made:
                    print("backup written: %s" % os.path.basename(made))
                    sys.stdout.flush()
            except Exception as e:  # a bad backup must never kill the tenant
                print("backup failed: %s" % e)
                sys.stdout.flush()

    threading.Thread(target=nightly_backups, daemon=True).start()

    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class Server(ThreadingMixIn, WSGIServer):
        daemon_threads = True
        allow_reuse_address = os.name != "nt"

    with make_server("127.0.0.1", port, app, server_class=Server) as server:
        print("tenant %r on http://127.0.0.1:%d - plugins: %s" % (
            product.get("name", "?"), port,
            ", ".join(sorted(active)) or "(none)"))
        sys.stdout.flush()
        server.serve_forever()


def main(argv=None):
    ap = argparse.ArgumentParser(description="One tenant: one process, "
                                             "one database.")
    ap.add_argument("--dir", required=True, help="the tenant's data dir")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--plugins-root",
                    default=os.path.join(os.path.dirname(
                        os.path.dirname(os.path.dirname(
                            os.path.abspath(__file__)))), "plugins"))
    ap.add_argument("--extra-roots", nargs="*", default=[])
    args = ap.parse_args(argv)
    try:
        serve_tenant(args.dir, args.port, args.plugins_root,
                     tuple(args.extra_roots))
    except KeyboardInterrupt:
        pass
    except Exception as e:  # a tenant that cannot start must say why
        print("tenant failed to start: %s: %s" % (type(e).__name__, e))
        sys.stdout.flush()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
