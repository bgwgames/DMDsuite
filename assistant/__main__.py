"""Dispatch Assistant - its own software (python -m assistant).

    python -m assistant [--port 8110] [--data DIR] [--folder PATH]...

Serves the workbench on 127.0.0.1 only. The instance is synthetic (D13):
its own store, a fake owner, the dmdagent plugin installed through the same
engine every product uses. Nothing real is read, written or sent.
"""
import argparse
import os
import sys

from .host import AgentHost, store_dir
from .server import AssistantServer


def main(argv=None):
    ap = argparse.ArgumentParser(prog="assistant")
    ap.add_argument("--port", type=int, default=8110)
    ap.add_argument("--data", default=None,
                    help="store folder (default %%LOCALAPPDATA%%\\DMD"
                         "\\dispatch-assistant)")
    ap.add_argument("--folder", action="append", default=[],
                    help="a folder to index (read-only); repeatable")
    args = ap.parse_args(argv)

    host = AgentHost(data_dir=args.data, folders=args.folder)
    server = AssistantServer(host, port=args.port)
    print("Dispatch Assistant")
    print("  store : %s" % store_dir(args.data))
    print("  plugin: dmdagent v%s active: %s"
          % (host.options.get("plugin_version", "?"),
             ", ".join(sorted(host.active)) or "(none)"))
    print("  workbench: http://127.0.0.1:%d/" % args.port)
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        host.close()


if __name__ == "__main__":
    main()
