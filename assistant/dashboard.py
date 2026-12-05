"""The Dispatch Assistant dashboard - its own software, its own port.

This used to be a tab inside DMDsuite (/api/dmd/agent/*). The owner pulled
the assistant out of the suite, so it now serves ITS OWN page on its OWN
port (default 8110) and reaches its engine instance through ITS OWN door
(/api/assistant/*). The rules it inherited are unchanged:

* one JSON door: the page may call ONLY /api/assistant/* (checked by
  DMDsuite's own suite, which still guards the contract from outside)
* the instance session token never leaves the server process
* the instance is synthetic (D13): throw-away store, fake dmd_* owner
* the model server must already be on this machine - loopback only

Start it with:  python -m assistant.dashboard [--port 8110] [--data DIR]
                [--folder PATH]...
"""
import json
import os

from . import host

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
_static_cache = {}
_CTYPE = {"index.html": "text/html; charset=utf-8",
          "style.css": "text/css; charset=utf-8",
          "app.js": "text/javascript; charset=utf-8",
          "logo.png": "image/png",
          "tokens.json": "application/json"}


def make_assistant_app():
    def application(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET")

        def ok(obj, status="200 OK"):
            start_response(status, [("Content-Type", "application/json"),
                                    ("Cache-Control", "no-store")])
            return [json.dumps(obj).encode()]

        def file_bytes(name):
            """Served from a cache with an ETAG (D10: a returning owner
            re-uses the page's files instead of re-reading them)."""
            full = os.path.join(STATIC, name)
            if not os.path.isfile(full):
                return None
            try:
                stat = os.stat(full)
            except OSError:
                return None
            tag = '"%d-%d"' % (stat.st_size, int(stat.st_mtime))
            cached = _static_cache.get(name)
            if not cached or cached["tag"] != tag:
                with open(full, "rb") as fh:
                    data = fh.read()
                cached = {"tag": tag, "data": data}
                _static_cache[name] = cached
            if (environ.get("HTTP_IF_NONE_MATCH") or "") == tag:
                start_response("304 Not Modified", [("ETag", tag)])
                return []
            start_response("200 OK", [("Content-Type",
                                       _CTYPE.get(name, "application/octet-stream")),
                                      ("ETag", tag)])
            return [cached["data"]]

        if path in ("/", "/index.html"):
            served = file_bytes("index.html")
            if served is not None:
                return served
        if path.startswith("/static/"):
            served = file_bytes(os.path.basename(path))
            if served is not None:
                return served
            start_response("404 Not Found",
                           [("Content-Type", "application/json")])
            return [b'{"error":"not found"}']

        body = None
        if method in ("POST", "PUT", "PATCH"):
            length = int(environ.get("CONTENT_LENGTH") or 0)
            body = json.loads(
                (environ["wsgi.input"].read(length).decode() if length
                 else environ["wsgi.input"].read().decode()) or "{}")

        # ---- what the assistant IS (no instance needed) ------------------
        if path == "/api/assistant/info" and method == "GET":
            return ok(host.info())
        # ---- everything else needs the instance, built on first use -----
        if host.get_host(**{}) is None:
            return ok({"error": host.failed() or
                             "the assistant instance did not start"},
                        "500 Internal Server Error")
        instance = host._host
        if path == "/api/assistant/status" and method == "GET":
            return ok(instance.state())
        if path == "/api/assistant/restart" and method == "POST":
            host.reset()
            if host.get_host() is None:
                return ok({"error": host.failed() or "the restart failed"},
                          "500 Internal Server Error")
            return ok({"message": "a fresh synthetic instance is up",
                       "store": host.store_dir()})
        if path == "/api/assistant/" or path.startswith("/api/assistant/"):
            tail = path[len("/api/assistant"):] or "/help"
            status, payload = instance.call(
                method, "/api/dmdagent" + tail, body,
                environ.get("QUERY_STRING", ""))
            return ok(payload, status)
        start_response("404 Not Found", [("Content-Type", "application/json")])
        return [b'{"error":"not found"}']

    return application


def main():
    import sys
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
        daemon_threads = True
        allow_reuse_address = True

    argv = sys.argv[1:]
    port, folders, data = 8110, [], None
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--port" and index + 1 < len(argv):
            port = int(argv[index + 1])
            index += 2
        elif item == "--folder" and index + 1 < len(argv):
            folders.append(argv[index + 1])
            index += 2
        elif item == "--data" and index + 1 < len(argv):
            data = argv[index + 1]
            index += 2
        else:
            index += 1
    host.set_host_args(data_dir=data, folders=folders)
    with make_server("127.0.0.1", port, make_assistant_app(),
                     server_class=ThreadingWSGIServer) as httpd:
        print("Dispatch Assistant:   http://127.0.0.1:%d/" % port)
        print("JSON door:            /api/assistant/* "
              "(the instance starts on first use)")
        print("Store:                %s" % host.store_dir(data))
        if folders:
            print("Attaching at first use: %s" % ", ".join(folders))
        print("(Ctrl+C to stop)")
        sys.stdout.flush()
        httpd.serve_forever()


if __name__ == "__main__":
    main()
