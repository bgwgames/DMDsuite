"""CORE's network doors - there are TWO, and they make opposite promises.

THE RUNNER DOOR (D22, loopback only): the engine talks to a model server the
OWNER runs on their own machine. The engine still runs NO model (D17 stands):
no weights, no adapter, no inference loop lives here - this module only
carries text to 127.0.0.1 and carries text back.

THE KNOWLEDGE DOOR (D23, https + host allowlist only): public knowledge comes
IN so an answer can cite the wider internet, not just the indexed folder. Only
the OWNER's search WORDS go OUT. No source excerpt, no file path, no question
text beyond its plain words, and never anything shaped like a credential -
this is measured, not promised: every call reports the bytes it sent.

Both doors are guarded (engine/plugins/guard.py hands them out only to a plugin
that declared the tool), refuse redirects, ignore proxy environment variables,
cap what they read, count their own cost, and say plainly when a machine or a
site is simply not there.

Measured model state (D24): a model is LOADED only when the runner's OWN
reading says it is (Ollama /api/ps, llama.cpp /props). An unload is not
"asked for", it is CONFIRMED by reading the runner again.
"""
import json
import re
import time
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

# --- the runner door ---------------------------------------------------------
MODEL_DEFAULTS = {"endpoint": "http://127.0.0.1:11434/v1",
                  "model": "qwen3-coder", "context": 6}
MAX_MODEL_BYTES = 2_000_000      # a model answer over this is refused, unread
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}

# --- the knowledge door ------------------------------------------------------
WEB_HOSTS = ("html.duckduckgo.com", "duckduckgo.com", "lite.duckduckgo.com",
             "developer.mozilla.org", "docs.python.org", "en.wikipedia.org",
             "stackoverflow.com", "docs.ollama.com", "github.com",
             "raw.githubusercontent.com", "wikipedia.org")
MAX_WEB_BYTES = 240_000          # one page, read no further
WEB_TIMEOUT = 12
MAX_WORDS = 12                 # what the OWNER's typing that may leave the plugin
MAX_QUERY_CHARS = 160
MAX_SNIPPET = 400
MAX_RESULTS = 6

CREDENTIAL_SHAPES = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:AKIA|ASIA)[0-9A-Z]{16}|"
    r"(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[A-Za-z0-9_-]{8,}|"
    r"\b[A-Za-z0-9_]*(?:secret|passwd|password|token|api[_-]?key|credential)"
    r"[A-Za-z0-9_]*\b|"
    r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|https?)://\S+", re.I)
WORD = re.compile(r"[A-Za-z][A-Za-z0-9+#.]{1,40}")
STOP = set("a an and are as at be by can could do does for from how i in is it "
           "me of on or should that the this to was what when where which who "
           "will with would you please explain my our code file files here there "
           "show me the in a an of".split())
EXTENSIONED = re.compile(
    r"\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|vue|md|rst|txt|json|ya?ml|toml|ini|cfg|"
    r"csv|db|exe|dll|so|dylib|go|rs|rb|php|java|kt|cs|sql|sh|ps1|log|zip|gz)$",
    re.I)


def _is_private_shape(token):
    """A WHOLE token the knowledge door may not carry: a path, an address, an
    identifier, a named file or a credential shape. It is refused WHOLE, never
    trimmed into a safe shape - because half a path is still part of a path."""
    if CREDENTIAL_SHAPES.search(token):
        return "credential-shape"
    if any(mark in token for mark in ("/", "\\", ":", "@", "=")):
        return "path or address"
    if "_" in token or re.search(r"[a-z][A-Z]", token) or re.search(
            r"[A-Za-z][0-9]", token):
        return "identifier"
    if EXTENSIONED.search(token):
        return "named file"
    return ""


class NetError(ValueError):
    """A plain-English refusal or failure the door may show a person."""


def _opener():
    """Proxies disabled, redirects refused - one opener, both doors."""
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    return build_opener(ProxyHandler({}), NoRedirect())


def runner_endpoint(value):
    """A model URL must be loopback and end in /v1, or it is refused."""
    try:
        url = urlsplit(value)
        _ = url.port
    except ValueError:
        raise NetError("Enter a valid local model URL.") from None
    if (url.scheme not in ("http", "https")
            or url.hostname not in LOOPBACK_HOSTS
            or url.username or url.password or url.query or url.fragment
            or not url.path.rstrip("/").endswith("/v1")):
        raise NetError("The model door only accepts a loopback URL ending in "
                       "/v1, such as http://127.0.0.1:11434/v1. A cloud "
                       "endpoint would carry your code off this machine.")
    return value.rstrip("/")


def root_of(endpoint):
    """http://127.0.0.1:11434/v1 -> http://127.0.0.1:11434 (native routes live
    at the root: /api/ps, /props)."""
    base = runner_endpoint(endpoint)
    return base[: -len("/v1")] if base.endswith("/v1") else base


def public_query(text):
    """Only search WORDS leave the machine. Returns (query, words, dropped).

    Anything shaped like a credential, a URL, a path or a code identifier
    (camelCase/dunder/mixed case with digits) is dropped before it is sent,
    so the outgoing string is small, plain and provably free of the owner's
    source text.
    """
    dropped, kept = [], []
    for token in re.findall(r"\S+", str(text or "")):
        reason = _is_private_shape(token)
        if reason:
            dropped.append("%s: %s" % (reason, token[:60]))
            continue
        for word in WORD.findall(token):
            if len(word) < 3 or word.lower() in STOP:
                continue
            if _is_private_shape(word):
                dropped.append("identifier: %s" % word[:40])
                continue
            kept.append(word)
    seen, words = set(), []
    for word in kept:
        if word.lower() in seen:
            continue
        seen.add(word.lower())
        words.append(word)
        if len(words) >= MAX_WORDS:
            dropped.append("budget: the door sends at most %d words"
                           % MAX_WORDS)
            break
    query = " ".join(words)[:MAX_QUERY_CHARS]
    return query, words, dropped


# =================================================================== runner door
class Runner:
    """One owner-run model server. Every number here is the runner's own."""

    def __init__(self, endpoint, model=""):
        self.endpoint = runner_endpoint(endpoint)
        self.model = (model or "").strip()

    def _get(self, path, timeout=8, max_bytes=MAX_MODEL_BYTES):
        url = root_of(self.endpoint) + path
        try:
            with _opener().open(Request(url, headers={"Accept": "application/json"}),
                                timeout=timeout) as response:
                raw = response.read(max_bytes + 1)
        except HTTPError as error:
            with error:
                if error.code in (404, 405):
                    return None
                raise NetError("The model server answered HTTP %s at %s."
                               % (error.code, path)) from None
        except (URLError, OSError, TimeoutError):
            raise NetError("Could not reach the model server at %s. Start it "
                           "(for example: ollama serve) and try again."
                           % root_of(self.endpoint)) from None
        if len(raw) > max_bytes:
            raise NetError("The model server sent more than the size limit; "
                           "the response was refused unread.")
        try:
            return json.loads(raw.decode(errors="replace") or "null")
        except ValueError:
            raise NetError("The model server sent text that is not JSON at %s."
                           % path) from None

    def _post(self, path, payload, timeout=90, max_bytes=MAX_MODEL_BYTES):
        url = root_of(self.endpoint) + path
        data = json.dumps(payload).encode()
        try:
            with _opener().open(Request(url, data=data, headers={
                "Content-Type": "application/json",
                "Accept": "application/json"}), timeout=timeout) as response:
                raw = response.read(max_bytes + 1)
        except HTTPError as error:
            with error:
                raise NetError("The model server answered HTTP %s. Check the "
                               "endpoint and the model id." % error.code) from None
        except (URLError, OSError, TimeoutError):
            raise NetError("Could not reach the model server at %s. Start it "
                           "and try again." % root_of(self.endpoint)) from None
        if len(raw) > max_bytes:
            raise NetError("The model server sent more than the size limit; "
                           "the response was refused unread.")
        try:
            return json.loads(raw.decode(errors="replace") or "null")
        except ValueError:
            raise NetError("The model server sent text that is not JSON.") from None

    # ------------------------------------------------------- the model list --
    def models(self):
        payload = self._get("/v1/models", timeout=6)
        if payload is None:
            raise NetError("This model server does not answer /v1/models, so "
                           "the model id cannot be verified.")
        try:
            return sorted({row["id"] for row in payload["data"]
                           if isinstance(row.get("id"), str)})
        except (TypeError, KeyError):
            raise NetError("The server did not return an OpenAI-compatible "
                           "model list.") from None

    # --------------------------------------------- loaded / unloaded (D24) --
    def state(self):
        """READ the runner's own resident list. `measured` is only True when a
        real reading backs the loaded/unloaded claim, so the UI can never
        guess. Never raises: an offline runner is a STATE, not an error."""
        started = time.time()
        loaded, source, measured = [], None, False
        size_mb = 0.0
        payload = self._get("/api/ps", timeout=6)
        if payload is not None:
            source = "ollama /api/ps"
            measured = True
            for row in payload.get("models", []) or []:
                name = row.get("name") or row.get("model") or ""
                keep = float(row.get("size_vram") or row.get("size") or 0)
                size_mb += keep / 1_048_576.0
                loaded.append({"name": name, "resident_mb": round(keep / 1_048_576.0, 1),
                               "expires_at": row.get("expires_at")})
        if not measured:
            props = self._get("/props", timeout=6)      # llama.cpp
            if props is not None:
                source = "llama.cpp /props"
                measured = True
                slots = int(props.get("n_ctx") or 0)
                if props.get("add_bos_token") is not None or "n_ctx" in props:
                    loaded.append({"name": self.model, "resident_mb": 0.0,
                                   "expires_at": None, "ctx_slots": slots})
        if not measured:
            models = self._get("/v1/models", timeout=6)
            if models is not None:
                source = "/v1/models (listing, not residency)"
                measured = False      # a LIST does not prove residency
        return {"measured": measured, "source": source or "no reading",
                "loaded": loaded, "resident_mb": round(size_mb, 1),
                "model_wanted": self.model,
                "wanted_loaded": bool(self.model) and any(
                    row["name"].split(":")[0] == self.model.split(":")[0]
                    for row in loaded),
                "supports_unload": source == "ollama /api/ps",
                "ms": round((time.time() - started) * 1000, 1)}

    def unload(self, model=None):
        """Ask the runner to release the weights, then CONFIRM by re-reading."""
        model = model or self.model
        if not model:
            raise NetError("Name the model to unload.")
        before = self.state()
        if not before["supports_unload"]:
            return {"confirmed": False, "before": before,
                    "after": before,
                    "detail": "This model server has no unload door: the "
                              "weights stay resident until its own process is "
                              "stopped. Nothing was claimed."}
        self._post("/api/chat", {"model": model, "messages": [],
                                 "keep_alive": 0}, timeout=30)
        after = self.state()
        gone = not after["wanted_loaded"]
        return {"confirmed": gone, "before": before, "after": after,
                "detail": ("the runner's own /api/ps no longer lists '%s' "
                           "resident" % model) if gone else
                           ("'%s' is STILL resident after the unload request "
                            "(%s MB) - the runner did not release it"
                            % (model, after["resident_mb"]))}

    def load(self, model=None, keep_alive=3600):
        """Load on demand, then CONFIRM by re-reading the same door."""
        model = model or self.model
        if not model:
            raise NetError("Name the model to load.")
        state = self.state()
        if not state["supports_unload"]:
            return {"confirmed": False, "state": state,
                    "detail": "This model server has no load door: llama.cpp "
                              "holds the model it was started with."}
        self._post("/api/generate", {"model": model, "prompt": "",
                                     "keep_alive": keep_alive}, timeout=600)
        after = self.state()
        return {"confirmed": after["wanted_loaded"], "state": after,
                "detail": ("'%s' is resident on this machine" % model)
                          if after["wanted_loaded"] else
                          ("'%s' is not resident after the load request" % model)}

    # ------------------------------------------------------------- answer ---
    def ask(self, messages, on_delta=None, timeout=180, max_tokens=1024,
            temperature=0.2, model=None, stream=True):
        """One chat call. With `stream`, the answer arrives in pieces: `on_delta`
        is called as each piece lands, which is what makes the UI feel fast,
        and the first piece's arrival is MEASURED (time to first token)."""
        payload = {"model": model or self.model, "messages": messages,
                   "temperature": temperature, "max_tokens": max_tokens,
                   "stream": bool(stream)}
        path = "/v1/chat/completions"
        url = root_of(self.endpoint) + path
        started = time.time()
        data = json.dumps(payload).encode()
        try:
            with _opener().open(Request(url, data=data, headers={
                "Content-Type": "application/json", "Accept": "text/event-stream"
            }), timeout=timeout) as response:
                raw_all = b""
                text, first_ms, pieces = [], None, 0
                while True:
                    line = response.readline()
                    if not line:
                        break
                    if len(raw_all) + len(line) > MAX_MODEL_BYTES:
                        raise NetError("The model's answer passed the size "
                                       "limit; it was stopped and refused.")
                    raw_all += line
                    if not line.startswith(b"data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == b"[DONE]":
                        continue
                    try:
                        obj = json.loads(chunk)
                    except ValueError:
                        continue
                    piece = _delta_of(obj)
                    if piece:
                        if first_ms is None:
                            first_ms = (time.time() - started) * 1000
                        text.append(piece)
                        pieces += 1
                        if on_delta is not None:
                            on_delta(piece)
                if first_ms is None:      # a non-streaming server
                    body = json.loads(raw_all.decode(errors="replace") or "null")
                    piece = _content_of(body)
                    first_ms = (time.time() - started) * 1000
                    text, pieces = [piece], (1 if piece else 0)
                    if on_delta is not None and piece:
                        on_delta(piece)
        except HTTPError as error:
            with error:
                raise NetError("The model server answered HTTP %s. Check the "
                               "endpoint and model id." % error.code) from None
        except (URLError, OSError, TimeoutError):
            raise NetError("Could not reach the model server. Start it "
                           "(for example: ollama serve) and try again.") from None
        answer = "".join(text).strip()
        if not answer:
            raise NetError("The model returned no text. Check the model id and "
                           "its chat template.")
        ms = (time.time() - started) * 1000
        return {"answer": answer, "sent_bytes": len(data), "received_bytes":
                len(raw_all), "ms": round(ms, 1),
                "first_token_ms": round(first_ms or ms, 1),
                "pieces": pieces,
                "tokens_per_second": round(pieces / max(ms / 1000.0, 0.001), 1)}

    def v1_ask(self, messages, timeout=180, **kwargs):
        """Non-streaming variant, for a runner that cannot stream."""
        kwargs.pop("stream", None)
        return self.ask(messages, timeout=timeout, stream=False, **kwargs)


def _delta_of(obj):
    """Accept both shapes a loopback runner may answer with."""
    try:
        if isinstance(obj.get("choices"), list) and obj["choices"]:
            choice = obj["choices"][0]
            for key in ("delta", "message"):
                part = choice.get(key) or {}
                if isinstance(part.get("content"), str):
                    return part["content"]
            return None
        if isinstance(obj.get("content"), str):   # Ollama native
            return obj["content"]
    except (TypeError, AttributeError, KeyError):
        return None


def _content_of(obj):
    try:
        return obj["choices"][0]["message"]["content"]
    except (TypeError, KeyError, IndexError):
        return None


# ================================================================ knowledge door
class Web:
    """Public knowledge IN; only search WORDS OUT. Every refusal names the rule
    that stopped it, so an owner can see exactly what the door will and will
    not do."""

    def __init__(self, hosts=WEB_HOSTS, allow_local=False, search_url=None):
        self.hosts = {str(h).lower().strip() for h in hosts if str(h).strip()}
        self.allow_local = bool(allow_local)
        self.search_url = search_url or "https://lite.duckduckgo.com/lite/"
        self._guard(self.search_url)      # the search address obeys the rules
        self.calls = 0
        self.bytes_out = 0
        self.ms = 0.0

    def _guard(self, url):
        try:
            parsed = urlsplit(url)
            _ = parsed.port
        except ValueError:
            raise NetError("Enter a valid https address.") from None
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "http" and host in LOOPBACK_HOSTS:
            if not self.allow_local:
                raise NetError("The knowledge door speaks https: a local "
                               "http test address is only opened by an explicit "
                               "setting, never by a typed URL.")
        elif parsed.scheme != "https":
            raise NetError("The knowledge door only travels over https.")
        if not host:
            raise NetError("Enter a valid https address.")
        allowed = any(host == h or host.endswith("." + h) for h in self.hosts)
        if not allowed:
            raise NetError("'%s' is not on the knowledge allowlist. Add it in "
                           "the agent's own settings if you want that site, "
                           "or type an allowed one." % host)
        if parsed.username or parsed.password:
            raise NetError("Enter a plain address: credentials never travel "
                           "through the knowledge door.")
        return parsed.geturl()

    def fetch(self, url):
        """Read ONE page, up to the byte cap, no redirects, and return it as
        text - markup is stripped, so nothing a page says can become code."""
        url = self._guard(url)
        started = time.time()
        self.calls += 1
        try:
            with _opener().open(Request(url, headers={"Accept": "text/html"}),
                                timeout=WEB_TIMEOUT) as response:
                code = getattr(response, "getcode", lambda: 200)()
                if code in (301, 302, 303, 307, 308):
                    raise NetError("The site tried to send the door elsewhere; "
                                   "redirects are refused.")
                raw = response.read(MAX_WEB_BYTES + 1)
        except HTTPError as error:
            with error:
                raise NetError("That page answered HTTP %s." % error.code) from None
        except (URLError, OSError, TimeoutError):
            raise NetError("The internet did not answer for that address. The "
                           "answer can still be built from the indexed source.")
        if len(raw) > MAX_WEB_BYTES:
            raise NetError("That page is bigger than the knowledge door reads.")
        self.bytes_out += len(url.encode())
        parsed = _read_page(raw)
        self.ms += (time.time() - started) * 1000
        return {"url": url, "title": parsed["title"], "text": parsed["text"],
                "bytes": len(raw), "ms": round((time.time() - started) * 1000, 1)}

    def search(self, question, hosts=None, limit=MAX_RESULTS):
        """Send the search WORDS to one allowlisted search address and bring
        back a few plain rows. What left the machine is returned too, so the
        proof that no source text travelled is on the page, not in a promise.
        If the search address answers with nothing usable, ONE allowlisted
        fallback (Wikipedia's open-search JSON) is tried; a refused or offline
        internet is a sentence beside the answer, never a lost question."""
        started = time.time()
        query, words, dropped = public_query(question)
        if not query:
            return {"rows": [], "query": "", "words": [], "dropped": dropped,
                    "sources": [], "sent_bytes": 0, "bytes": 0, "ms": 0.0,
                    "detail": "Nothing plain enough to search for; the answer "
                              "will use the owner's own indexed source only."}
        sent = "q=" + query.replace(" ", "+")
        search = self._guard(self.search_url
                             + ("&" if "?" in self.search_url else "?") + sent)
        self.calls += 1
        self.bytes_out += len(sent.encode())
        rows, sources, problem = [], [], ""
        try:
            raw = self._read(search)
            rows = _read_results(raw)[:limit]
            sources.append(urlsplit(search).hostname)
        except NetError as error:
            problem = str(error)
        if not rows:
            # ONE more allowlisted address, and only its JSON summary rows:
            # a search site that is down or has changed hands must not mean
            # the owner gets no public knowledge at all.
            try:
                extra = self._wikipedia(query, limit)
            except NetError as refused:
                if not problem:
                    problem = str(refused)
            else:
                if extra:
                    rows, sources = extra[:limit], ["en.wikipedia.org"]
        self.ms += (time.time() - started) * 1000
        detail = ("%d search word(s) left the machine; %d row(s) came in as "
                  "plain text from %s" % (len(words), len(rows),
                                          ", ".join(sources) or "nobody"))
        if problem and not rows:
            detail += " - and the door was refused: " + problem
        return {"rows": rows, "query": query, "words": words, "dropped": dropped,
                "sources": sources, "sent_bytes": len(sent.encode()),
                "bytes": len(sent.encode()), "ms": round((time.time()
                                                         - started) * 1000, 1),
                "detail": detail}

    def _read(self, url, accept="text/html"):
        """One address: https, allowlisted, no redirect, no proxy, capped."""
        try:
            with _opener().open(Request(url, headers={
                "Accept": accept, "User-Agent": "DMDagent knowledge door"}),
                timeout=WEB_TIMEOUT) as response:
                if getattr(response, "getcode", lambda: 200)() in (301, 302, 303,
                                                                   307, 308):
                    raise NetError("The site tried to send the door elsewhere; "
                                   "redirects are refused.")
                raw = response.read(MAX_WEB_BYTES + 1)
        except HTTPError as error:
            with error:
                raise NetError("The search site answered HTTP %s."
                               % error.code) from None
        except (URLError, OSError, TimeoutError):
            raise NetError("The internet did not answer. The answer will still "
                           "be built from the owner's own indexed source.") from None
        except NetError:
            raise
        if len(raw) > MAX_WEB_BYTES:
            raise NetError("The search page exceeded the knowledge door's size "
                           "limit; it was refused unread.")
        return raw

    def _wikipedia(self, query, limit):
        """Wikipedia's own open-search JSON: a small, allowlisted summary."""
        url = self._guard("https://en.wikipedia.org/w/api.php?action=opensearch"
                          "&format=json&limit=%d&search=%s"
                          % (max(2, min(limit, MAX_RESULTS)),
                             quote(query, safe="")))
        try:
            payload = json.loads(self._read(url, "application/json")
                                 .decode("utf-8", errors="replace"))
            titles, snippets, links = payload[1], payload[2], payload[3]
        except (NetError, ValueError, TypeError, IndexError, KeyError):
            return []
        rows = []
        for index, title in enumerate(titles):
            rows.append({"url": links[index] if index < len(links) else "",
                         "title": str(title)[:200],
                         "snippet": str(snippets[index] if index < len(snippets)
                                        else "")[:MAX_SNIPPET]})
        return rows


class _Stripper(HTMLParser):
    """Text in, text out: tags are dropped, entity names decoded, and script
    or style bodies are skipped, so a page can never hand the UI markup."""

    def __init__(self):
        HTMLParser.__init__(self)
        self._skip = 0
        self.out = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title and not self.title:
            self.title = " ".join(data.split())[:200]
        if self._skip:
            return
        self.out.append(data)


def _read_page(raw):
    text = raw.decode("utf-8", errors="replace")
    stripper = _Stripper()
    try:
        stripper.feed(text)
        stripper.close()
    except Exception:
        pass
    body = " ".join("".join(stripper.out).split())
    return {"title": stripper.title or "", "text": body[:8000]}


def _read_results(raw):
    """Result rows of the allowlisted search addresses, taken as TEXT ONLY.

    Anchor classes are matched in either quoting style, and a redirect wrapper
    (``/l/?uddg=``) is UNWRAPPED so the row reports the address the site is
    actually pointing at. No tag survives: a page can never hand the UI markup.
    """
    import html as _html
    text = raw.decode("utf-8", errors="replace")
    link_re = re.compile(
        r"<a[^>]*class=[\"'][^\"']*result-link[^\"']*[\"'][^>]*href="
        r"[\"'](?P<href>[^\"']*)[\"'][^>]*>(?P<label>[\s\S]*?)</a>"
        r"|<a[^>]*href=[\"'](?P<href2>[^\"']*)[\"'][^>]*class=[\"'][^\"']*"
        r"result-link[^\"']*[\"'][^>]*>(?P<label2>[\s\S]*?)</a>", re.I)
    rows = []
    for match in link_re.finditer(text):
        href = match.group("href") or match.group("href2") or ""
        label = match.group("label") or match.group("label2") or ""
        target = _html.unescape(href)
        if "uddg=" in target:
            try:
                target = dict(parse_qsl(target.split("?", 1)[-1])
                              ).get("uddg", target)
            except ValueError:
                target = href
        if not target.startswith("http"):
            continue
        rows.append({"url": target,
                     "title": _html.unescape(" ".join(label.split()))[:200]})
    snippet_re = re.compile(
        r"<(?:a|td|div)[^>]*class=[\"'][^\"']*result-snippet[^\"']*[\"'][^>]*>"
        r"([\s\S]*?)</(?:a|td|div)>", re.I)
    snippets = [_html.unescape(" ".join(block.split()))[:MAX_SNIPPET]
                for block in snippet_re.findall(text)]
    for row, snippet in zip(rows, snippets):
        row["snippet"] = snippet
    return [row for row in rows if row.get("title")][:MAX_RESULTS]
