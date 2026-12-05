"""The Dispatch Assistant server: its own dashboard on its own port.

One process, one job: serve the workbench page and forward its calls to the
synthetic instance through ONE door. The browser carries no credential - the
session token lives in this process only (D9), exactly the rule DMDsuite
follows for its own doors.

Doors (all under /api/assistant/*):
    GET  /api/assistant/status              everything the page needs at once
    GET  /api/assistant/projects            the indexed projects
    POST /api/assistant/attach  {folder}    index one more folder (read-only)
    GET  /api/assistant/progress?project=N  measured indexing progress
    GET  /api/assistant/search?project=N&q= word-index retrieval
    GET  /api/assistant/answer?project=N&id=...&after=N  streamed tail
    POST /api/assistant/chat {project,question,web}  start an answer
    GET  /api/assistant/model               the runner's own residency reading
    POST /api/assistant/model {action}      load/unload (re-read after)
    POST /api/assistant/web     {question}  guarded knowledge door
    GET  /api/assistant/settings            current settings
    POST /api/assistant/settings {...}      change settings
    GET  /api/assistant/help                the door's own contract
"""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .host import AgentHost, set_host_args, store_dir

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

# The ONE door: /api/assistant/<tail> -> /api/dmdagent/<tail>, forwarded
# with the query and body intact. <tail> may itself carry numbers
# (/chat/1, /answer/1/7, /search/1) - those stay as the caller wrote them.
FORWARD = (
    "status", "settings", "models", "model", "attach", "index", "files",
    "file", "search", "chat", "answer", "history", "review", "dataset",
    "web", "telemetry", "help",
)
_SAFE_TAIL = re.compile(r"^[a-z_]+(/[0-9]+)*$")


class AssistantServer:
    """The workbench on a port. Holds the ONE host instance."""

    def __init__(self, host: AgentHost, port: int = 8110):
        self.host = host
        self.port = port
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, ctype, data):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _file(self, name, ctype):
                full = os.path.join(STATIC, name)
                try:
                    with open(full, "rb") as fh:
                        data = fh.read()
                except OSError:
                    return self._send(404, "text/plain", b"not found")
                self._send(200, ctype, data)

            def _json(self, payload, status=200):
                self._send(status, "application/json",
                           json.dumps(payload).encode())

            def do_GET(self):
                path = self.path.split("?")[0]
                query = self.path.split("?", 1)[1] if "?" in self.path else ""
                if path in ("/", "/workbench"):
                    return self._file("workbench.html",
                                      "text/html; charset=utf-8")
                if path.startswith("/static/"):
                    name = os.path.basename(path)
                    ctype = {"workbench.js": "text/javascript; charset=utf-8",
                             "workbench.css": "text/css; charset=utf-8",
                             "logo.png": "image/png"}.get(
                                 name, "application/octet-stream")
                    return self._file(name, ctype)
                if path.startswith("/api/assistant/"):
                    tail = path[len("/api/assistant"):].lstrip("/")
                    if tail.split("/")[0] in FORWARD and _SAFE_TAIL.match(tail):
                        status, body = outer.host.call(
                            "GET", "/api/dmdagent/" + tail, query=query)
                        return self._json(body, int(status.split()[0]))
                self._json({"error": "no such door", "path": path}, 404)

            def do_POST(self):
                path = self.path.split("?")[0]
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._json({"error": "body must be JSON"}, 400)
                if path.startswith("/api/assistant/"):
                    tail = path[len("/api/assistant"):].lstrip("/")
                    if tail.split("/")[0] in FORWARD and _SAFE_TAIL.match(tail):
                        status, out = outer.host.call(
                            "POST", "/api/dmdagent/" + tail, body)
                        return self._json(out, int(status.split()[0]))
                self._json({"error": "no such door", "path": path}, 404)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)

    def serve_forever(self):
        self.httpd.serve_forever(poll_interval=0.2)

    def shutdown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
