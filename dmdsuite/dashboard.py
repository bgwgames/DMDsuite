"""DMDsuite dashboard - a small local web app (Language Pile on top).

Run it from the repo root:   python -m dmdsuite.dashboard [port]
It serves the dashboard at http://127.0.0.1:<port>/ and offers the JSON
endpoints the UI uses (Swagger-style: a catalog, single calls, group
calls):
    GET  /api/dmd/tests  -> the full test catalog (id, name, pillar, api)
    POST /api/dmd/run    {} or {"test": id} or {"pillar": name}
                          -> the whole suite, one check, or one pillar
    POST /api/dmd/live   {"url", "token", "roundtrip"} -> live checks
    GET  /api/dmd/last   -> the most recent result
    GET  /api/dmd/info   -> engine, languages + versions, pillars,
                          the AGENT pillar, locked decisions
    POST /api/dmd/scan   {"words": ["a", "b"]} -> the WORD AUDIT (D18):
                       up to five words, one READ-ONLY sweep of every text
                       file in the engine (core code, the UI, the tests,
                       plugins, the products, the two design documents)
                       grouped by AREA and labelled with a REMOVAL CLASS,
                       plus the plain-English cleanup brief an EXTERNAL AI
                       reads. {"format": "brief"} returns just that brief.
    GET  /api/dmd/scan/last -> the most recent audit

    OFFICES (customer dashboards): DMDsuite manages every office from here -
    the plugin library, new-office creation, and per-office smoke tests:

        GET  /api/dmd/library          offices, shelf, plugins, snapshot
        POST /api/dmd/library/office   {"company", ...} create one office
        POST /api/dmd/library/switch   {"office", "plugin", "on"} toggle
        POST /api/dmd/offices/check    {"office": id} run office checks

    Nothing here depends on anything outside DMDsuite: no outside software,
    no outside data, no outside door (owner, 2026-12-04).

    Static files are cached with an ETag and answered with 304 on a re-visit,
    which is the other half of a fast load.
"""
import json
import os

from . import (info, live_client, office_checks, plugin_library,
               site_host, suites, word_audit)

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
_last = {"result": None}
_last_scan = {"result": None}
_static_cache = {}


def make_dmd_app():
    def application(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET")

        def ok(obj, status="200 OK", headers=()):
            start_response(status, [("Content-Type", "application/json"), *headers])
            return [json.dumps(obj).encode()]

        def file_bytes(name, ctype):
            """Served from a cache with an ETAG: a returning owner re-uses
            the page's files instead of re-reading them (D10 lean payloads)."""
            full = os.path.join(STATIC, name)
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
                start_response("304 Not Found", [("ETag", tag)])
                return []
            start_response("200 OK", [("Content-Type", ctype), ("ETag", tag)])
            return [cached["data"]]

        if path in ("/", "/index.html"):
            return file_bytes("index.html", "text/html; charset=utf-8")
        # The product website: a page of its own, rendered from the website
        # plugin's JSON document (D9: the page reaches the engine only through
        # /api/dmd/*, and the dashboard forwards with its own server-side
        # credential - the client never carries one).
        if path in ("/website", "/website/"):
            return file_bytes("site.html", "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = os.path.basename(path)
            ctype = {"style.css": "text/css; charset=utf-8",
                     "app.js": "text/javascript; charset=utf-8",
                     "library.js": "text/javascript; charset=utf-8",
                     "site.js": "text/javascript; charset=utf-8",
                     "site_tab.js": "text/javascript; charset=utf-8",
                     "site.css": "text/css; charset=utf-8",
                     "tokens.json": "application/json",
                     "logo.png": "image/png",
                     "index.html": "text/html; charset=utf-8",
                     "site.html": "text/html; charset=utf-8"}.get(
                         name, "application/octet-stream")
            try:
                return file_bytes(name, ctype)
            except OSError:
                start_response("404 Not Found",
                               [("Content-Type", "application/json")])
                return [b'{"error":"not found"}']
        if path == "/api/dmd/tests" and method == "GET":
            return ok({"tests": suites.list_tests(),
                       "pillars": suites.PILLARS,
                       "count": len(suites.TESTS)})
        if path == "/api/dmd/info" and method == "GET":
            return ok(info.engine_info())
        if path == "/api/dmd/run" and method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            body = json.loads(
                environ["wsgi.input"].read(length).decode() or "{}")
            single, pillar = body.get("test"), body.get("pillar")
            try:
                if single:
                    result = suites.run_one(single)
                elif pillar:
                    result = suites.run_pillar(pillar)
                else:
                    result = suites.run_all()
            except KeyError as e:
                return ok({"error": str(e).strip("'")}, "404 Not Found")
            _last["result"] = result
            return ok(result)
        if path == "/api/dmd/live" and method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            data = json.loads(
                environ["wsgi.input"].read(length).decode() or "{}")
            url = (data.get("url") or "").strip()
            token = (data.get("token") or "").strip()
            if not url.startswith(("http://", "https://")):
                return ok({"error": "url must start with http:// or https://"},
                          "400 Bad Request")
            if not token:
                return ok({"error": "a bearer token is required"},
                          "400 Bad Request")
            try:
                result = live_client.run_live_checks(
                    url, token, bool(data.get("roundtrip")))
            except Exception as e:
                return ok({"error": "could not reach that instance: %s"
                            % e}, "400 Bad Request")
            _last["result"] = result
            return ok(result)
        if path == "/api/dmd/scan" and method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            data = json.loads(
                environ["wsgi.input"].read(length).decode() or "{}")
            try:
                scan = word_audit.audit(data.get("words"))
            except word_audit.AuditError as e:
                return ok({"error": str(e)}, "400 Bad Request")
            _last_scan["result"] = scan
            if data.get("format") == "brief":
                return ok({"brief": scan["brief_markdown"],
                           "words": scan["words"], "totals": scan["totals"]})
            return ok(scan)
        if path == "/api/dmd/scan/last" and method == "GET":
            return ok(_last_scan["result"])
        if path == "/api/dmd/last" and method == "GET":
            return ok(_last["result"])
        # ---- THE PLUGIN LIBRARY: the saved shelf + per-office switches ----
        # Every switch is PROVEN on a throw-away engine before product.json is
        # written, so an office can never end up in a combination the engine
        # would refuse (rule 3). Refusals come back in plain English.
        if path == "/api/dmd/library" and method == "GET":
            return ok(plugin_library.snapshot())
        if path == "/api/dmd/library/office" and method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            data = json.loads(
                environ["wsgi.input"].read(length).decode() or "{}")
            name = (data.get("name") or "").strip()
            if not name:
                return ok({"error": "the new office needs a name"},
                          "400 Bad Request")
            try:
                office_id = plugin_library.create_office(
                    name, (data.get("company") or "").strip() or None,
                    data.get("plugins") or [])
            except plugin_library.LibraryError as e:
                return ok({"error": str(e)}, "400 Bad Request")
            return ok({"office": office_id,
                       "message": "The office '%s' is ready."
                                  % name,
                       **plugin_library.snapshot()})
        if path == "/api/dmd/library/switch" and method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            data = json.loads(
                environ["wsgi.input"].read(length).decode() or "{}")
            office_id = (data.get("office") or "").strip()
            plugin_id = (data.get("plugin") or "").strip()
            action = data.get("action")
            try:
                if action == "enable":
                    message = plugin_library.enable(
                        office_id, plugin_id, data.get("options") or {})
                elif action == "disable":
                    message = plugin_library.disable(office_id, plugin_id)
                else:
                    return ok({"error": "action must be 'enable' or "
                                        "'disable'"}, "400 Bad Request")
            except plugin_library.LibraryError as e:
                return ok({"error": str(e)}, "400 Bad Request")
            return ok({"message": message, **plugin_library.snapshot()})
        # ---- OFFICE CHECKS: run the standard checks for one office ----
        if path == "/api/dmd/offices/check" and method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            body = json.loads(
                environ["wsgi.input"].read(length).decode() or "{}")
            try:
                report = office_checks.check_office(body.get("office", ""))
            except Exception as e:
                return ok({"error": str(e)}, "400 Bad Request")
            return ok(report)
        # ---- THE PRODUCT WEBSITE: the website plugin, live behind one door ----
        if path == "/api/dmd/website" or path.startswith("/api/dmd/website/"):
            if path == "/api/dmd/website/info":
                return ok(site_host.info())
            host = site_host.get_host()
            if host is None:
                return ok({"error": site_host.failed() or
                           "the website instance did not start"},
                          "500 Internal Server Error")
            tail = path[len("/api/dmd/website"):] or "/site"
            body = None
            if method in ("POST", "PUT", "PATCH"):
                length = int(environ.get("CONTENT_LENGTH") or 0)
                body = json.loads(
                    environ["wsgi.input"].read(length).decode() or "{}")
            status, payload = host.call(method, "/api/website" + tail,
                                        body, environ.get("QUERY_STRING", ""))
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

    argv, port = sys.argv[1:], 8100
    for item in argv:
        if item.isdigit():
            port = int(item)
    with make_server("127.0.0.1", port, make_dmd_app(),
                     server_class=ThreadingWSGIServer) as httpd:
        print("DMDsuite dashboard:   http://127.0.0.1:%d/" % port)
        print("(Ctrl+C to stop)")
        httpd.serve_forever()


if __name__ == "__main__":
    main()
