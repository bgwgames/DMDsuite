"""Run the SGEN platform locally (practice mode).

    python -m engine.fleet [options]

Starts the gateway on :8200 by default: the Owner App at /owner/, the
Support App at /support/, and customer traffic routed to each tenant's
own process. Tenants are started from the Owner App (or --start-all).
"""
import argparse
import os
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(description="SGEN - the platform "
                                             "front door.")
    ap.add_argument("--port", type=int, default=8200)
    ap.add_argument("--root",
                    default=os.path.join(
                        os.path.dirname(os.path.dirname(
                            os.path.dirname(os.path.abspath(__file__)))),
                        "data", "fleet"))
    ap.add_argument("--plugins-root",
                    default=os.path.join(
                        os.path.dirname(os.path.dirname(
                            os.path.dirname(os.path.abspath(__file__)))),
                        "plugins"))
    ap.add_argument("--start-all", action="store_true",
                    help="start every registered tenant at boot")
    args = ap.parse_args(argv)

    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    from .gateway import make_gateway_app
    from .runner import FleetRunner

    class Server(ThreadingMixIn, WSGIServer):
        daemon_threads = True
        allow_reuse_address = os.name != "nt"

    runner = FleetRunner(args.root, plugins_root=args.plugins_root)
    if args.start_all:
        for entry in runner.registry.tenants():
            runner.start_tenant(entry["id"])
    app = make_gateway_app(runner)
    with make_server("127.0.0.1", args.port, app,
                     server_class=Server) as server:
        print("SGEN platform:  http://127.0.0.1:%d/" % args.port)
        print("Owner App:      http://127.0.0.1:%d/owner/" % args.port)
        print("Support App:    http://127.0.0.1:%d/support/" % args.port)
        for entry in runner.registry.tenants():
            state = "running" if entry["id"] in runner.procs else "stopped"
            print("tenant %-12s port %-6d env %-10s (%s)" % (
                entry["id"], entry["port"], entry["env"], state))
        print("(Ctrl+C to stop)")
        sys.stdout.flush()
        try:
            server.serve_forever()
        finally:
            runner.stop_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
