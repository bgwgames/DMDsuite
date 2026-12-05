"""DMDagent - the official plugin (decisions D8 + D22), built ON PLUGEN.

This is the assistant rebuilt where it belongs: a plugin in `plugins/`, so it
installs on the engine's foundation, talks to the core ONLY through the tools
it declared, and can be switched off without breaking anything (rules 1+2 are
enforced by the guard, and rule 3 is proven by the CI gate).

WHAT THE BOX IS FOR: the owner attaches a source folder, DMDagent indexes it
into the plugin's OWN tables, and answers through the owner's OWN loopback model
server, with public knowledge brought in over the https door. The engine still
runs no model (D17 stands): no weights, no adapter and no inference loop live
here - the runner is somebody else's process on this machine.

The promises this file keeps, and where each one is enforced:
  * READ-ONLY forever: no route writes, patches or runs anything inside an
    attached folder; the only writes are into the plugin's own tables (rule 2);
  * NOTHING of the owner's source leaves the machine: the runner door is
    loopback-only (D22) and the knowledge door sends search WORDS only (D23);
  * a loaded/unloaded claim is the RUNNER's own reading, re-read after the
    action (D24) - the page cannot say "unloaded" unless it was proven;
  * every long-running job reports measured progress and an estimate labelled
    an estimate (D25), and every answer arrives in streamed pieces with its
    time-to-first-token measured (D26);
  * a job or an answer this process is NOT running may not keep claiming it
    is: `install` turns such a row into `interrupted`, with the reason.
"""
import importlib.util
import json
import os
import re
import sys
import threading
import time

KIT = {}


def _kit(name):
    """Load a sibling plugin file by path: a plugin is flat .json/.py, and PLUGEN
    loads it the same way, so nothing in here is a package."""
    module_name = "dmdagent_%s" % name
    found = sys.modules.get(module_name)
    if found is not None:
        return found
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


DEFAULTS = {"endpoint": "http://127.0.0.1:11434/v1", "model": "qwen3-coder",
            "context": 6, "max_tokens": 1024, "keep_alive": 300,
            "web_on": True, "web_hosts": [], "web_search_url": "",
            "web_local": False}
MAX_QUESTION = 6000
MAX_EXCLUSIONS = 40


class Busy(ValueError):
    """A plain-English refusal the owner can act on, never a stack trace."""


def _hosts_of(plugin):
    """The knowledge allowlist THIS build declared; empty means the engine's
    own default list in engine/core/netio.py - never a wildcard."""
    hosts = plugin.setting("web_hosts")
    return list(hosts) if isinstance(hosts, list) and hosts else []


# ================================================================== state ==
class Workbench:
    """One plugin's live state: the index job in flight, the answers streaming,
    the LAST measured reading of the model server, and this plugin's own cost
    counters, so cost is visible on the page instead of assumed."""

    def __init__(self, plugin):
        self.f = plugin
        self.lock = threading.Lock()
        self.db_lock = threading.Lock()
        self.jobs = {}            # project -> live index progress
        self.streams = {}         # exchange id -> text arriving now
        self.chatting = set()
        self.model_reading = None
        self.cost = {"index_ms": 0.0, "retrieval_ms": 0.0, "retrievals": 0,
                     "answers": 0, "index_runs": 0, "web_rows": 0,
                     "last_answer_ms": None, "last_ttf_ms": None,
                     "last_pieces_per_second": None, "last_retrieval_ms": None,
                     "last_web_ms": None, "last_web_sent_bytes": None,
                     "last_index_ms": None, "last_unload_detail": None,
                     "last_unload_confirmed": None}

    # ------------------------------------------------------------- settings -
    def settings(self):
        out = {}
        for key, default in DEFAULTS.items():
            value = self.f.setting(key)
            out[key] = default if value is None else value
        return out

    def save(self, values):
        current = self.settings()
        endpoint = values.get("endpoint", current["endpoint"])
        self.f.runner.check(endpoint)     # loopback only, or refused
        model = values.get("model", current["model"])
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise Busy("Enter the model id your own server lists.")
        saved = {"endpoint": endpoint.strip(), "model": model.strip()}
        for key, high in (("context", 16), ("max_tokens", 4096)):
            value = values.get(key, current[key])
            if type(value) is not int or not 1 <= value <= high:
                raise Busy("%s must be a whole number between 1 and %d."
                           % (key, high))
            saved[key] = value
        keep = values.get("keep_alive", current["keep_alive"])
        if type(keep) is not int or not 0 <= keep <= 86400:
            raise Busy("keep_alive must be whole seconds between 0 and 86400 "
                       "(0 means: release the model after each answer).")
        saved["keep_alive"] = keep
        web_on = values.get("web_on", current["web_on"])
        if type(web_on) is not bool:
            raise Busy("web_on must be true or false.")
        saved["web_on"] = web_on
        hosts = values.get("web_hosts", current["web_hosts"])
        if (not isinstance(hosts, list) or len(hosts) > 25
                or any(not isinstance(h, str) or len(h) > 100 for h in hosts)):
            raise Busy("web_hosts must be a list of up to 25 plain host names.")
        for host_name in hosts:
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", host_name):
                raise Busy("web_hosts must be plain host NAMES: no scheme, no "
                           "path, no wildcard - '%s' is not one." % host_name)
        saved["web_hosts"] = hosts
        local = values.get("web_local", current["web_local"])
        if type(local) is not bool:
            raise Busy("web_local must be true or false: a plain http address "
                       "is only ever opened for a local test door.")
        saved["web_local"] = local
        url = values.get("web_search_url", current["web_search_url"])
        if not isinstance(url, str) or len(url) > 300:
            raise Busy("web_search_url must be one address of up to 300 "
                       "characters.")
        saved["web_search_url"] = url.strip()
        # the address is PROVED against the rules NOW, at the setting, not
        # later in the middle of an answer: https (or this local test door),
        # and a host that THIS build put on its own allowlist.
        self.f.web.door(hosts=saved["web_hosts"],
                        allow_local=saved["web_local"],
                        search_url=saved["web_search_url"] or None)
        for key in saved:
            self.f.setting(key, saved[key])
        return saved

    # ---------------------------------------------------------- the data door
    def query(self, sql, params=()):
        with self.db_lock:
            return [dict(row) for row in
                    self.f.con.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def write(self, sql, params=()):
        with self.db_lock:
            cursor = self.f.con.execute(sql, params)
            self.f.con.commit()
            return cursor

    def write_many(self, sql, rows):
        with self.db_lock:
            self.f.con.executemany(sql, rows)
            self.f.con.commit()


# ================================================================ index job ==
def read_project(wb, project_id):
    row = wb.one("SELECT * FROM dmdagent_projects WHERE id=?", (project_id,))
    if not row:
        raise Busy("That folder is not attached in this build.")
    row["exclusions"] = json.loads(row["exclusions"] or "[]")
    return row


def wipe(wb, project_id):
    """Remove THIS project's own rows before a fresh snapshot lands - and after
    a failed one, so a half index is never shown as an index."""
    for sql in ("DELETE FROM dmdagent_chunks WHERE project=?",
                "DELETE FROM dmdagent_terms WHERE project=?",
                "DELETE FROM dmdagent_words WHERE project=?"):
        wb.write(sql, (project_id,))


def set_job(wb, project_id, state, done=0, total=0, chunks=0, skipped=0,
            rate=None, eta=None, error=None, started_at=None, elapsed=None):
    """Persist the job AND keep a live copy, so a restart reports `interrupted`
    from the row instead of a claim this process can no longer honour."""
    with wb.lock:
        wb.jobs[project_id] = {"state": state, "done": done, "total": total,
                               "chunks": chunks, "skipped": skipped,
                               "rate": rate, "eta": eta, "error": error,
                               "started_at": started_at, "elapsed": elapsed}
    wb.write("INSERT OR REPLACE INTO dmdagent_jobs(project,state,files,total,"
             "chunks,skipped,rate,eta,started_at,updated_at,error) "
             "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
             (project_id, state, done, total, chunks, skipped, rate, eta,
              started_at, time.time(), error))


def index_run(wb, project_id, root, exclusions):
    """One snapshot: walk, read, chunk, hash, and index the WORDS. Progress
    lands as it happens, which is what a counting timer is measured against."""
    kit = KIT["kit_index"]
    started = time.time()
    files_done = chunks_done = skipped = processed = 0
    term_rows, word_rows = [], set()
    truncated = False
    found = []
    try:
        found, walk_skipped = kit.candidates(root, exclusions)
        skipped = walk_skipped
        total = len(found)
        set_job(wb, project_id, "indexing", 0, total, 0, skipped,
                started_at=started)
        wipe(wb, project_id)
        for path, relative in found:
            content, _why = kit.read_text(path)
            processed += 1        # every candidate is COUNTED, refused or not
            if content is None:
                skipped += 1
                continue
            pieces = kit.chunk_lines(content)
            if not pieces:
                files_done += 1
                continue
            if chunks_done + len(pieces) > kit.MAX_CHUNKS:
                truncated = True
                break
            for start, end, excerpt in pieces:
                blob = kit.vector_of("%s %s" % (relative, excerpt))
                cursor = wb.write(
                    "INSERT INTO dmdagent_chunks(project,path,start,end,"
                    "excerpt,vector) VALUES(?,?,?,?,?,?)",
                    (project_id, relative, start, end, excerpt, blob))
                chunks_done += 1
                for word, count in kit.terms_for(relative, excerpt).items():
                    term_rows.append((word, project_id, cursor.lastrowid,
                                      float(count)))
                    word_rows.add((word, project_id))
            files_done += 1
            if len(term_rows) >= 4000:
                _flush(wb, term_rows, word_rows)
                term_rows, word_rows = [], set()
            if processed % 25 == 0:
                _flush(wb, term_rows, word_rows)
                term_rows, word_rows = [], set()
                elapsed = time.time() - started
                estimate = kit.index_estimate(processed, total, elapsed)
                set_job(wb, project_id, "indexing", processed, total,
                        chunks_done, skipped, estimate["rate_per_second"],
                        estimate["estimate_seconds"], started_at=started)
        _flush(wb, term_rows, word_rows)
        wb.write("UPDATE dmdagent_projects SET indexed_at=?, files=?, "
                 "chunks=?, skipped=?, truncated=? WHERE id=?",
                 (time.time(), files_done, chunks_done, skipped,
                  1 if truncated else 0, project_id))
        elapsed_ms = (time.time() - started) * 1000.0
        with wb.lock:
            wb.cost["last_index_ms"] = round(elapsed_ms, 1)
            wb.cost["index_ms"] += elapsed_ms
            wb.cost["index_runs"] += 1
        set_job(wb, project_id, "ready", processed, total, chunks_done,
                skipped, started_at=started, elapsed=elapsed_ms / 1000.0)
        wb.f.emit("dmdagent.indexed", {"project": project_id, "files": files_done,
                                       "chunks": chunks_done, "skipped": skipped,
                                       "truncated": truncated,
                                       "ms": round(elapsed_ms, 1)})
    except (Busy, OSError, ValueError) as error:
        wipe(wb, project_id)
        set_job(wb, project_id, "error", processed, len(found), 0, skipped,
                error=str(error), started_at=started)
    except Exception as error:
        wipe(wb, project_id)
        set_job(wb, project_id, "error", processed, len(found), 0, skipped,
                error="%s: %s" % (type(error).__name__, error),
                started_at=started)


def _flush(wb, term_rows, word_rows):
    if term_rows:
        wb.write_many("INSERT OR IGNORE INTO dmdagent_terms(term,project,chunk,"
                      "weight) VALUES(?,?,?,?)", term_rows)
    if word_rows:
        wb.write_many("INSERT OR IGNORE INTO dmdagent_words(word,project) "
                      "VALUES(?,?)", list(word_rows))


# ============================================================= retrieval ===
def begin_index(wb, project_id, root, exclusions):
    """Start a snapshot the way the page needs it: the job row is written
    FIRST, so the very first poll already sees `indexing` instead of a
    moment of silence while a thread warms up."""
    set_job(wb, project_id, "indexing", 0, 0, 0, 0, started_at=time.time())
    threading.Thread(target=index_run, args=(wb, project_id, root,
                                             exclusions),
                     daemon=True).start()


def retrieve(wb, project_id, query, limit=None):
    """Find things the honest way: the plugin's own term table picks the CANDIDATES
    (so the cost is bounded by candidates, not by the size of the project),
    and only those candidates are scored by similarity."""
    kit = KIT["kit_index"]
    settings = wb.settings()
    limit = limit or settings["context"]
    terms = [word for word in dict.fromkeys(kit.words_of(query))
             if word not in kit.STOP][:16]
    started = time.time()
    if not terms:
        return [], 0.0, 0
    marks = ",".join(["?"] * len(terms))
    rows = wb.query(
        "SELECT chunk, SUM(weight) AS score FROM dmdagent_terms "
        "WHERE project=? AND term IN (%s) GROUP BY chunk ORDER BY score DESC "
        "LIMIT 240" % marks, tuple([project_id] + terms))
    candidates = {row["chunk"]: float(row["score"]) for row in rows}
    if not candidates:
        # identifier halves and near-misses: look the WORD up among the distinct
        # words of THIS project, then follow the same term table
        for term in terms:
            if len(term) < 4:
                continue
            for hit in wb.query(
                    "SELECT word FROM dmdagent_words WHERE project=? AND "
                    "word LIKE ? LIMIT 24", (project_id, "%" + term + "%")):
                for link in wb.query(
                        "SELECT chunk, weight FROM dmdagent_terms WHERE "
                        "project=? AND term=? LIMIT 24",
                        (project_id, hit["word"])):
                    candidates[link["chunk"]] = (
                        candidates.get(link["chunk"], 0.0)
                        + float(link["weight"]) * 0.35)
    ids = list(candidates)[:240]
    if not ids:
        return [], round((time.time() - started) * 1000.0, 1), 0
    marks = ",".join(["?"] * len(ids))
    chunks = wb.query(
        "SELECT id,path,start,end,excerpt,vector FROM dmdagent_chunks "
        "WHERE project=? AND id IN (%s)" % marks, tuple([project_id] + ids))
    query_vector = kit.vector_of(" ".join(terms))
    scored = []
    for row in chunks:
        cosine = kit.similarity(query_vector, row["vector"])
        score = candidates[row["id"]] * 1.15 + (cosine if cosine > 0.15 else 0.0)
        scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    per_file, picked = {}, []
    for score, row in scored:
        if per_file.get(row["path"], 0) >= 2:
            continue
        per_file[row["path"]] = per_file.get(row["path"], 0) + 1
        picked.append({"path": row["path"], "start": row["start"],
                       "end": row["end"], "excerpt": row["excerpt"],
                       "score": round(score, 3)})
        if len(picked) >= limit:
            break
    ms = round((time.time() - started) * 1000.0, 1)
    with wb.lock:
        wb.cost["retrievals"] += 1
        wb.cost["retrieval_ms"] += ms
        wb.cost["last_retrieval_ms"] = ms
    return picked, ms, len(ids)


def stitch(wb, project_id, path):
    """A whole indexed file, put back together from its overlapping chunks."""
    rows = wb.query("SELECT start,excerpt FROM dmdagent_chunks WHERE project=?"
                    " AND path=? ORDER BY start", (project_id, path))
    if not rows:
        raise Busy("That file is not in the current index.")
    lines = []
    for row in rows:
        offset = row["start"] - 1
        lines.extend([""] * max(0, offset - len(lines)))
        lines.extend(row["excerpt"].split("\n")[max(0, len(lines) - offset):])
    return "\n".join(lines)


# ==================================================== the two doors, used ===
def read_model_state(wb, refresh=True):
    """The measured residency reading (D24). `measured` False means the runner
    gave no reading at all, so the page must NOT claim loaded or unloaded."""
    settings = wb.settings()
    if not refresh and wb.model_reading:
        return dict(wb.model_reading)
    try:
        reading = wb.f.runner.state(settings["endpoint"], settings["model"])
    except (Busy, ValueError) as error:
        reading = {"measured": False, "source": "no reading", "loaded": [],
                   "resident_mb": None, "model_wanted": settings["model"],
                   "wanted_loaded": False, "supports_unload": False,
                   "detail": str(error), "ms": 0.0}
    reading["at"] = time.time()
    wb.model_reading = reading
    return reading


def release_model(wb):
    """Release the weights, then CONFIRM by re-reading the same door. Never
    claims a release the runner did not give."""
    settings = wb.settings()
    result = wb.f.runner.unload(settings["endpoint"], settings["model"])
    with wb.lock:
        wb.cost["last_unload_detail"] = result["detail"]
        wb.cost["last_unload_confirmed"] = result["confirmed"]
    wb.model_reading = result["after"]
    return result


def knowledge_for(wb, question):
    """The internet channel: only search WORDS go out, and every row that
    comes back arrives as plain text. An offline internet is a sentence, not
    a crash: the answer is then built from the indexed source alone."""
    settings = wb.settings()
    if not settings["web_on"]:
        return [], {"detail": "the knowledge door is switched off in settings",
                    "rows": 0, "ms": 0.0, "sent_bytes": 0}
    started = time.time()
    try:
        door = wb.f.web.door(hosts=_hosts_of(wb.f),
                             allow_local=settings["web_local"],
                             search_url=settings["web_search_url"] or None)
        result = wb.f.web.search(door, question, limit=6)
    except (Busy, ValueError) as error:
        # a refused door is a SENTENCE beside the answer, never a lost question:
        # the answer is still built from the owner's own indexed source.
        return [], {"detail": str(error), "rows": 0,
                    "ms": round((time.time() - started) * 1000.0, 1),
                    "sent_bytes": 0}
    rows = []
    for row in result["rows"]:
        url = row.get("url") or ""
        host = url.split("//")[-1].split("/")[0] if "//" in url else ""
        rows.append({"host": host, "title": row.get("title") or "",
                     "snippet": row.get("snippet") or "", "url": url})
    meta = {"detail": result["detail"], "rows": len(rows),
            "ms": result["ms"], "sent_bytes": result["sent_bytes"],
            "query": result["query"], "words": result["words"],
            "dropped": result["dropped"]}
    with wb.lock:
        wb.cost["web_rows"] += len(rows)
        wb.cost["last_web_ms"] = result["ms"]
        wb.cost["last_web_sent_bytes"] = result["sent_bytes"]
    return rows, meta


# ============================================================ the answer ===
def start_answer(wb, project_id, question, use_web=True):
    """Begin ONE answer and return IMMEDIATELY, with the evidence already
    found. The model's text then arrives in pieces (D26), which is what
    makes the assistant feel fast without pretending it is faster."""
    kit = KIT["kit_answer"]
    settings = wb.settings()
    if not isinstance(question, str) or not question.strip():
        raise Busy("Enter the question you want answered.")
    if len(question) > MAX_QUESTION:
        raise Busy("Use a question of up to 6,000 characters.")
    question = question.strip()
    with wb.lock:
        if project_id in wb.chatting:
            raise Busy("One answer at a time per project: this one is still "
                       "being written.")
        wb.chatting.add(project_id)
    try:
        project = read_project(wb, project_id)
        if not project["indexed_at"]:
            raise Busy("Wait for the index to finish before asking.")
        sources, retrieval_ms, candidates = retrieve(
            wb, project_id, question, settings["context"])
        knowledge_rows, web_meta = [], None
        if use_web and wb.f.manifest["options"]:
            knowledge_rows, web_meta = knowledge_for(wb, question)
        cursor = wb.write(
            "INSERT INTO dmdagent_exchanges(project,question,answer,state,"
            "started_at,sources,knowledge) VALUES(?,?,?,?,?,?,?)",
            (project_id, question, "", "streaming", time.time(),
             json.dumps(sources), json.dumps(knowledge_rows)))
        exchange_id = cursor.lastrowid
        wb.streams[exchange_id] = {"text": [], "pieces": 0,
                                    "started_at": time.time()}
        threading.Thread(target=run_answer, args=(
            wb, exchange_id, project_id, settings, project["name"], question,
            sources, knowledge_rows), daemon=True).start()
        return {"id": exchange_id, "state": "streaming", "question": question,
                "sources": sources, "knowledge": knowledge_rows,
                "retrieval_ms": retrieval_ms, "candidates": candidates,
                "web": web_meta,
                "answer_url": "/api/dmdagent/answer/%d/%d" % (project_id,
                                                              exchange_id),
                "estimate": kit.answer_estimate(0, 0, settings["max_tokens"])}
    except Exception:
        with wb.lock:
            wb.chatting.discard(project_id)
        raise


def run_answer(wb, exchange_id, project_id, settings, project_name, question,
               sources, knowledge_rows):
    """The model call, in its own thread. Deltas land in memory AND are
    persisted every dozen pieces, so a restart cannot leave the page showing
    text the engine had actually lost."""
    kit = KIT["kit_answer"]
    stream = wb.streams.get(exchange_id)
    history = wb.query(
        "SELECT question,answer FROM dmdagent_exchanges WHERE project=?"
        " AND state='ready' ORDER BY id DESC LIMIT 3", (project_id,))
    messages = [{"role": "system", "content": kit.system_prompt(
        bool(knowledge_rows))}]
    messages.extend(kit.history_rows(history))
    messages.append({"role": "user", "content": json.dumps(
        kit.evidence_pack(project_name, question, sources, knowledge_rows),
        ensure_ascii=False)})

    def on_delta(piece):
        stream["text"].append(piece)
        stream["pieces"] += 1
        if stream["pieces"] % 12 == 0:
            wb.write("UPDATE dmdagent_exchanges SET answer=? WHERE id=?",
                     ("".join(stream["text"]), exchange_id))

    started = time.time()
    try:
        result = wb.f.runner.ask(
            settings["endpoint"], settings["model"], messages,
            on_delta=on_delta, timeout=180,
            max_tokens=settings["max_tokens"], temperature=0.2)
    except (Busy, ValueError) as error:
        wb.write("UPDATE dmdagent_exchanges SET answer='', state='error',"
                 " error=?, ms=? WHERE id=?",
                 (str(error), round((time.time() - started) * 1000.0, 1),
                  exchange_id))
        with wb.lock:
            wb.chatting.discard(project_id)
            wb.streams.pop(exchange_id, None)
        return
    answer = result["answer"]
    patch = kit.extract_patch(answer)
    invented = kit.invented_ids(answer, kit.with_ids(sources, knowledge_rows))
    released = None
    if settings["keep_alive"] == 0:
        released = release_model(wb)
    wb.write("UPDATE dmdagent_exchanges SET answer=?, state='ready', patch=?,"
             " ms=?, first_ms=?, pieces=?, tps=?, timings=?, error=NULL"
             " WHERE id=?",
             (answer, patch, result["ms"], result["first_token_ms"],
              result["pieces"], result["tokens_per_second"],
              json.dumps({"invented_ids": invented, "released": released,
                         "sent_bytes": result["sent_bytes"],
                         "received_bytes": result["received_bytes"]}),
              exchange_id))
    with wb.lock:
        wb.cost["answers"] += 1
        wb.cost["last_answer_ms"] = result["ms"]
        wb.cost["last_ttf_ms"] = result["first_token_ms"]
        wb.cost["last_pieces_per_second"] = result["tokens_per_second"]
        wb.chatting.discard(project_id)
        wb.streams.pop(exchange_id, None)
    wb.f.emit("dmdagent.answered", {"project": project_id, "id": exchange_id,
                                    "ms": result["ms"],
                                    "first_token_ms": result["first_token_ms"]})


# ============================================================== the door ==
SCHEMA = {
    "dmdagent_projects":
        "id INTEGER PRIMARY KEY, name TEXT, root TEXT UNIQUE NOT NULL,"
        " exclusions TEXT DEFAULT '[]', indexed_at REAL,"
        " files INTEGER DEFAULT 0, chunks INTEGER DEFAULT 0,"
        " skipped INTEGER DEFAULT 0, truncated INTEGER DEFAULT 0",
    "dmdagent_chunks":
        "id INTEGER PRIMARY KEY, project INTEGER, path TEXT, start INTEGER,"
        " end INTEGER, excerpt TEXT, vector BLOB",
    "dmdagent_terms":
        "term TEXT, project INTEGER, chunk INTEGER, weight REAL,"
        " PRIMARY KEY(term, project, chunk)",
    "dmdagent_words":
        "word TEXT, project INTEGER, PRIMARY KEY(word, project)",
    "dmdagent_exchanges":
        "id INTEGER PRIMARY KEY, project INTEGER, question TEXT, answer TEXT,"
        " sources TEXT, knowledge TEXT, patch TEXT, review TEXT,"
        " training INTEGER DEFAULT 0, state TEXT, error TEXT, started_at REAL,"
        " ms REAL, first_ms REAL, pieces INTEGER, tps REAL, timings TEXT",
    "dmdagent_jobs":
        "project INTEGER PRIMARY KEY, state TEXT, files INTEGER, total INTEGER,"
        " chunks INTEGER, skipped INTEGER, rate REAL, eta REAL,"
        " started_at REAL, updated_at REAL, error TEXT",
}


def _handler(wb, function):
    """One wrapper, so a plugin route receives the ordinary call object the
    core hands out."""
    def wrapped(call):
        return function(wb, call)
    return wrapped


def _attach_of(wb, folder, name, exclusions):
    """Register a folder READ-ONLY. A path that is not a folder, is relative,
    or is already attached gets a plain sentence, never a traceback."""
    if not isinstance(folder, str) or not folder.strip():
        raise Busy("Enter the full path to a project folder.")
    candidate = os.path.abspath(os.path.expanduser(folder.strip()))
    if not os.path.isdir(candidate):
        raise Busy("That folder could not be opened: %s" % candidate)
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise Busy("Use a project name of up to 80 characters.")
    if (not isinstance(exclusions, list) or len(exclusions) > MAX_EXCLUSIONS
            or any(not isinstance(p, str) or len(p) > 240 for p in exclusions)):
        raise Busy("Use up to %d exclusion patterns, each up to 240 characters."
                   % MAX_EXCLUSIONS)
    patterns = [p.strip() for p in exclusions if p.strip()]
    cursor = wb.write(
        "INSERT INTO dmdagent_projects(name,root,exclusions) VALUES(?,?,?)",
        (name.strip() or os.path.basename(candidate),
         candidate.replace(os.sep, "/"), json.dumps(patterns)))
    return cursor.lastrowid, candidate, patterns


def _progress(wb, project_id):
    """Live progress from THIS run when one is going, from the persisted row
    otherwise - and an estimate that always names the measurement it came
    from (D25)."""
    kit = KIT["kit_index"]
    with wb.lock:
        live = dict(wb.jobs.get(project_id) or {})
    row = wb.one("SELECT * FROM dmdagent_jobs WHERE project=?", (project_id,))
    source = live or (dict(row) if row else {})
    if not source:
        return {"state": "awaiting index", "done": 0, "total": 0}
    done = int(source["done"] if "done" in source
               else source.get("files") or 0)
    total = int(source.get("total") or 0)
    started_at = source.get("started_at")
    elapsed = (float(source["elapsed"]) if source.get("elapsed")
               else (time.time() - float(started_at)) if started_at else None)
    estimate = kit.index_estimate(done, total, elapsed or 0.0)
    return {"state": source.get("state") or "awaiting index",
            "done": done, "total": total,
            "chunks": int(source.get("chunks") or 0),
            "skipped": int(source.get("skipped") or 0),
            "percent": estimate["percent"],
            "rate_per_second": estimate["rate_per_second"],
            "estimate_seconds": estimate["estimate_seconds"],
            "estimate_basis": estimate["basis"],
            "elapsed_seconds": (round(elapsed, 1) if elapsed else None),
            "error": source.get("error")}


def h_help(wb, call):
    manifest = wb.f.manifest
    return {"id": manifest["id"], "name": manifest["name"],
            "description": manifest.get("description", ""),
            "tools": manifest.get("capabilities", []),
            "endpoints": manifest.get("endpoints", []),
            "limits": manifest.get("limits", {}),
            "decisions": manifest.get("decisions", []),
            "sub_features": manifest.get("options", []),
            "chosen_options": wb.f.options,
            "own_tables": manifest.get("tables", [])}


def h_status(wb, call):
    settings = wb.settings()
    projects = []
    for row in wb.query("SELECT * FROM dmdagent_projects ORDER BY id"):
        projects.append({
            "id": row["id"], "name": row["name"], "root": row["root"],
            "indexed_at": row["indexed_at"], "files": row["files"],
            "chunks": row["chunks"], "skipped": row["skipped"],
            "truncated": bool(row["truncated"]),
            "job": _progress(wb, row["id"])})
    with wb.lock:
        reading = wb.model_reading
    return {"projects": projects,
            "model": reading or {"measured": False,
                                 "detail": "no reading taken yet in this session"},
            "settings": {"endpoint": settings["endpoint"],
                         "model": settings["model"],
                         "context": settings["context"],
                         "max_tokens": settings["max_tokens"],
                         "keep_alive": settings["keep_alive"],
                         "web_on": settings["web_on"],
                         "web_hosts": (settings["web_hosts"]
                                       or "engine default list")},
            "cost": wb.cost}


def h_settings_read(wb, call):
    return wb.settings()


def h_settings_write(wb, call):
    return {"saved": wb.save(call.data or {})}


def h_models(wb, call):
    settings = wb.settings()
    return {"models": wb.f.runner.models(settings["endpoint"],
                                        settings["model"])}


def h_model_read(wb, call):
    return read_model_state(wb, refresh=True)


def h_model_act(wb, call):
    action = (call.data or {}).get("action")
    if action == "unload":
        return release_model(wb)
    if action == "load":
        settings = wb.settings()
        keep = call.data.get("keep_alive", 3600)
        return wb.f.runner.load(settings["endpoint"], settings["model"],
                                int(keep) if type(keep) is int else 3600)
    raise Busy("action must be 'unload' or 'load'.")


def h_attach(wb, call):
    data = call.data or {}
    project_id, root, patterns = _attach_of(
        wb, data.get("folder"), data.get("name") or "",
        data.get("exclusions") or [])
    begin_index(wb, project_id, root, patterns)
    return {"id": project_id, "state": "indexing",
            "detail": "the walk starts now: its first reading gives a TOTAL to "
                      "count against, so the timer and the estimate have a "
                      "measured basis"}


def h_index_start(wb, call):
    project_id = int(call.params["project"])
    project = read_project(wb, project_id)
    begin_index(wb, project_id, project["root"], project["exclusions"])
    return {"id": project_id, "state": "indexing"}


def h_index_progress(wb, call):
    project_id = int(call.params["project"])
    read_project(wb, project_id)
    return {"id": project_id, "progress": _progress(wb, project_id)}


def h_files(wb, call):
    project_id = int(call.params["project"])
    read_project(wb, project_id)
    return {"rows": wb.query(
        "SELECT path, MAX(end) AS lines, COUNT(*) AS chunks FROM dmdagent_chunks "
        "WHERE project=? GROUP BY path ORDER BY path LIMIT 2000",
        (project_id,))}


def h_file(wb, call):
    project_id = int(call.params["project"])
    path = (call.q.get("path") or "").replace("\\", "/").lstrip("/")
    return {"path": path, "text": stitch(wb, project_id, path)}


def h_search(wb, call):
    project_id = int(call.params["project"])
    read_project(wb, project_id)
    query = (call.q.get("q") or "")[:400]
    rows, ms, candidates = retrieve(wb, project_id, query)
    return {"rows": rows, "ms": ms, "candidates": candidates,
            "detail": "the plugin's own term index chose %d candidate(s); only "
                      "those were scored, in %s ms" % (candidates, ms)}


def h_chat(wb, call):
    project_id = int(call.params["project"])
    question = (call.data or {}).get("question")
    web_wanted = (call.data or {}).get("web", wb.settings()["web_on"])
    started = start_answer(wb, project_id, question, bool(web_wanted))
    return started


def h_answer(wb, call):
    """The streamed tail: ask for what is NEW since the last poll, so a long
    answer never re-sends itself, and get the timers beside it (D26 + D25)."""
    kit = KIT["kit_answer"]
    project_id = int(call.params["project"])
    exchange_id = int(call.params["id"])
    frm = max(0, int(call.q.get("from", 0) or 0))
    row = wb.one("SELECT * FROM dmdagent_exchanges WHERE id=? AND project=?",
                 (exchange_id, project_id))
    if not row:
        raise Busy("No answer with that id on this project.")
    with wb.lock:
        stream = wb.streams.get(exchange_id)
    settings = wb.settings()
    if stream:
        text = "".join(stream["text"])
        started_at = stream["started_at"]
        pieces = stream["pieces"]
    else:
        text = row["answer"] or ""
        started_at = row["started_at"] or time.time()
        pieces = row["pieces"] or 0
    return {"state": row["state"], "text": text[frm:], "next": len(text),
            "chars": len(text), "pieces": pieces,
            "elapsed_seconds": round(time.time() - float(started_at), 2),
            "first_token_ms": row["first_ms"], "answer_ms": row["ms"],
            "estimate": kit.answer_estimate(
                pieces, (time.time() - float(started_at)) * 1000.0,
                settings["max_tokens"], row["first_ms"]),
            "error": row["error"], "patch": row["patch"],
            "sources": json.loads(row["sources"] or "[]"),
            "knowledge": json.loads(row["knowledge"] or "[]")}


def h_history(wb, call):
    project_id = int(call.params["project"])
    read_project(wb, project_id)
    rows = wb.query(
        "SELECT id,question,state,answer,patch,review,training,ms,first_ms,"
        " pieces,tps FROM dmdagent_exchanges WHERE project=? ORDER BY id DESC "
        "LIMIT 100", (project_id,))
    keys = ("id", "question", "state", "answer", "patch", "review", "training",
            "ms", "first_ms", "pieces", "tps")
    return [{key: row[key] for key in keys} for row in rows]


def h_review(wb, call):
    project_id = int(call.params["project"])
    data = call.data or {}
    exchange_id = data.get("exchange")
    review = data.get("review")
    training = data.get("training", False)
    if type(exchange_id) is not int or review not in (None, "approved",
                                                     "rejected"):
        raise Busy("Send an exchange id, and a review of approved or rejected.")
    if type(training) is not bool:
        raise Busy("training must be true or false.")
    row = wb.one("SELECT patch,review FROM dmdagent_exchanges WHERE id=?"
                 " AND project=?", (exchange_id, project_id))
    if not row:
        raise Busy("Answer not found on this project.")
    if review and not row["patch"]:
        raise Busy("This answer carries no patch to review.")
    if training and row["patch"] and (review or row["review"]) != "approved":
        raise Busy("Approve the patch before selecting this example for export.")
    wb.write("UPDATE dmdagent_exchanges SET review=?, training=? WHERE id=?"
             " AND project=?", (review, training, exchange_id, project_id))
    return {"ok": True, "review": review, "training": training}


def h_dataset(wb, call):
    """The exit row for reviewed work: approved patches only, as chat rows a
    training step could read. It writes NOTHING to the attached folder."""
    project_id = int(call.params["project"])
    read_project(wb, project_id)
    rows = wb.query(
        "SELECT question,answer FROM dmdagent_exchanges WHERE project=?"
        " AND training=1 AND state='ready' AND (patch IS NULL OR "
        " review='approved') ORDER BY id", (project_id,))
    lines = "".join(json.dumps(
        {"messages": [{"role": "user", "content": row["question"]},
                     {"role": "assistant", "content": row["answer"]}]},
        ensure_ascii=False) + "\n" for row in rows)
    return {"lines": lines, "count": len(rows),
            "detail": "%d approved row(s) ready to download" % len(rows)}


def h_web(wb, call):
    """The knowledge door on its own, so the owner can see EXACTLY which words
    left the machine, which were refused before they could, and what came back
    as plain text."""
    question = (call.data or {}).get("question") or ""
    rows, meta = knowledge_for(wb, question)
    return {"rows": rows, "meta": meta}


def h_telemetry(wb, call):
    """This plugin's OWN cost, measured: retrieval, index, the answer's time-to-
    first-token, and how many bytes the knowledge door sent out."""
    settings = wb.settings()
    with wb.lock:
        reading = wb.model_reading
    return {"cost": wb.cost, "net": wb.f.net,
            "model": reading or {"measured": False,
                                 "detail": "no reading taken yet in this session"},
            "budget": {"max_answer_bytes": 2_000_000,
                       "max_knowledge_bytes": 240_000,
                       "max_words_out": 12, "max_pages": 1,
                       "index_chunk_cap": KIT["kit_index"].MAX_CHUNKS,
                       "keep_alive_seconds": settings["keep_alive"]}}


ROUTES = [
    ("GET", "/api/dmdagent/help", h_help, "dmdagent.view"),
    ("GET", "/api/dmdagent/status", h_status, "dmdagent.view"),
    ("GET", "/api/dmdagent/settings", h_settings_read, "dmdagent.view"),
    ("POST", "/api/dmdagent/settings", h_settings_write, "dmdagent.use"),
    ("GET", "/api/dmdagent/models", h_models, "dmdagent.view"),
    ("GET", "/api/dmdagent/model", h_model_read, "dmdagent.view"),
    ("POST", "/api/dmdagent/model", h_model_act, "dmdagent.use"),
    ("POST", "/api/dmdagent/attach", h_attach, "dmdagent.index"),
    ("POST", "/api/dmdagent/index/<project>", h_index_start, "dmdagent.index"),
    ("GET", "/api/dmdagent/index/<project>", h_index_progress, "dmdagent.view"),
    ("GET", "/api/dmdagent/files/<project>", h_files, "dmdagent.view"),
    ("GET", "/api/dmdagent/file/<project>", h_file, "dmdagent.view"),
    ("GET", "/api/dmdagent/search/<project>", h_search, "dmdagent.view"),
    ("POST", "/api/dmdagent/chat/<project>", h_chat, "dmdagent.use"),
    ("GET", "/api/dmdagent/answer/<project>/<id>", h_answer, "dmdagent.view"),
    ("GET", "/api/dmdagent/history/<project>", h_history, "dmdagent.view"),
    ("POST", "/api/dmdagent/review/<project>", h_review, "dmdagent.review"),
    ("GET", "/api/dmdagent/dataset/<project>", h_dataset, "dmdagent.view"),
    ("POST", "/api/dmdagent/web", h_web, "dmdagent.web"),
    ("GET", "/api/dmdagent/telemetry", h_telemetry, "dmdagent.view"),
]


def install(plugin):
    """ONE install: the plugin's OWN tables, permissions, doors and panel.

    The restart honesty fix lives here: a job or an answer this process is
    NOT running may not keep claiming it is in flight. Such a row becomes
    `interrupted`, with the reason, until a run actually starts it.
    """
    KIT["kit_index"] = _kit("kit_index")
    KIT["kit_answer"] = _kit("kit_answer")
    for name, definition in SCHEMA.items():
        plugin.table(name, definition)
    for permission in ("dmdagent.view", "dmdagent.use", "dmdagent.index",
                       "dmdagent.review", "dmdagent.web"):
        plugin.allow(permission, role="owner")
    workbench = Workbench(plugin)
    plugin.con.execute(
        "UPDATE dmdagent_jobs SET state='interrupted', error=?"
        " WHERE state='indexing'",
        ("this instance started without that job: press Refresh index",))
    plugin.con.execute(
        "UPDATE dmdagent_exchanges SET state='interrupted', error=?"
        " WHERE state='streaming'",
        ("the answer was in flight when this instance stopped: nothing landed",))
    plugin.con.commit()
    for method, path, function, permission in ROUTES:
        plugin.route(method, path, _handler(workbench, function), permission)
    plugin.panel("office", "dmdagent",
                  "DMDagent - your code in context, your model on this machine")
    plugin.con.commit()
