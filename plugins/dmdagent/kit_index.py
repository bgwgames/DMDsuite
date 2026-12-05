"""DMDagent's indexing kit - a plugin file: standard library only, and it makes
no network calls of its own (the two guarded doors in PLUGEN do that, D22/D23).

Why the plugin has three files: AGENT's guarantee holds a plugin FLAT (.json/.py),
and the work has three honest parts - index a folder, find things in it, and
answer through the doors. Each part gets its own file and docstring, so a
human can read one part at a time.

SPEED, measured rather than hoped for (D10 + D25):
  * ONE walk collects the candidate files FIRST, so a TOTAL exists and a
    progress count and a completion estimate have something measured to be
    built from;
  * character-trigram hashing is CACHED: the trigrams repeat enormously
    across a source tree, so the same digest is reused instead of re-hashed;
  * every chunk writes its WORDS into the plugin's OWN term table, which turns
    a search into an indexed lookup of CANDIDATES instead of the old scan
    of every chunk in the project (that scan is what made a search at the
    index ceiling cost seconds on the assistant this plugin replaces);
  * similarity is then scored ONLY for those candidates, bounded by a limit.

SAFETY, and it is the same read-only promise the old assistant made: a folder
is opened to be read and NOTHING else. No link or junction is followed, a
file over the byte cap is skipped, and a file holding a private key or a
credential shape is refused INTO the index, so the index can never become
the place secrets hide.
"""
import fnmatch
import hashlib
import math
import os
import re
import stat
import struct
from collections import Counter

SKIP_DIRS = {
    "node_modules", "vendor", "dist", "build", "target", "bin", "obj", "coverage",
    "secrets", "credentials", "venv", "__pycache__", "packages-lock", "out",
    ".venv", "unsloth-tmp",
}
EXTENSIONS = set("""
.py .pyi .js .jsx .ts .tsx .mjs .cjs .vue .svelte .cs .csproj .sln .slnx .fs .vb
.go .rs .java .kt .kts .swift .c .cpp .cc .h .hpp .rb .php .lua .sql .sh .ps1
.md .rst .txt .json .jsonc .toml .yaml .yml .xml .html .css .scss .ini .cfg
.proto .graphql .gradle .properties .xaml .razor .cshtml .dart .tf .dockerfile
""".split())
MAX_FILE = 256 * 1024
MAX_CHUNKS = 18000
CHUNK_LINES = 40
STRIDE = 32
DIMENSIONS = 256
VECTOR = struct.Struct("<%df" % DIMENSIONS)
WORDS = re.compile(r"[A-Za-z_][A-Za-z_0-9]*|\d+")
STOP = set(("a an and are as at be by can could do does for from how i in is it "
            "me of on or should that the this to was what when where which who "
            "will with would you").split())
SENSITIVE_NAME = re.compile(
    r"secret|credential|password|token|private[_.-]?key|id_(rsa|ed25519)|"
    r"htpasswd|\.env\b", re.I)
SENSITIVE_CONTENT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:AKIA|ASIA)[0-9A-Z]{16}|"
    r"(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[A-Za-z0-9_-]{16,}|"
    r"(?im:^[ \t]*(?:(?:export|const|let|var)\s+)?[\"']?[\w.-]*"
    r"(?:password|passwd|secret|api[_-]?key|access[_-]?token|connectionstring)"
    r"[\w.-]*[\"']?\s*[:=]\s*[\"'][^\"'\r\n]+[\"']|"
    r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?)://[^/\s:@]+:[^@\s]+@)")
# a trigram digest is computed ONCE per tree and shared by every chunk
_TRIGRAM_CACHE = {}


def words_of(value):
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value).replace("_", " ")
    return [word.lower() for word in WORDS.findall(expanded)]


def identifier_terms(value):
    """Words that came from their CODE: camelCase and snake_case pieces, kept
    whole AND split, so searching one half of an identifier still finds it."""
    out = set()
    for raw in WORDS.findall(value):
        out.add(raw.lower())
        for part in raw.split("_"):
            if len(part) > 2:
                out.add(part.lower())
        for part in re.findall(r"[A-Z][a-z0-9]*|[a-z0-9]+", raw):
            if len(part) > 2:
                out.add(part.lower())
    return out


def vector_of(value):
    """A hashed character-trigram embedding, cheap because each trigram's
    digest is cached across the whole tree."""
    plugins = Counter()
    for word in set(words_of(value)) - STOP:
        padded = "^%s$" % word
        for index in range(len(padded) - 2):
            plugins[padded[index:index + 3]] += 1
    buckets = [0.0] * DIMENSIONS
    cache = _TRIGRAM_CACHE
    for plugin, count in plugins.items():
        hit = cache.get(plugin)
        if hit is None:
            digest = hashlib.blake2s(plugin.encode(), digest_size=2).digest()
            hit = (digest[0], 1 if digest[1] & 1 else -1)
            cache[plugin] = hit
        buckets[hit[0]] += math.sqrt(count) * hit[1]
    norm = math.sqrt(sum(weight * weight for weight in buckets)) or 1.0
    return VECTOR.pack(*[weight / norm for weight in buckets])


def similarity(query_vector, blob):
    """Cosine over the packed floats: one pass, no temporary tuples."""
    values = VECTOR.unpack(blob)
    score = 0.0
    for index in range(DIMENSIONS):
        score += query_vector[index] * values[index]
    return score


def is_link(path):
    info = os.lstat(path)
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)))


def excluded(relative, patterns):
    parts = relative.lower().split("/")
    if any(part.startswith(".") or part in SKIP_DIRS
           or SENSITIVE_NAME.search(part) for part in parts):
        return True
    for pattern in patterns:
        lowered = pattern.lower().replace("\\", "/")
        if fnmatch.fnmatch(relative.lower(), lowered):
            return True
        if any(fnmatch.fnmatch(part, lowered) for part in parts):
            return True
    return False


def candidates(root, patterns, skip_here=None):
    """ONE walk, and it produces the TOTAL a progress bar counts against.

    Returns ([(path, relative)], skipped). A link, a hidden folder, a build
    folder, a sensitive name or an excluded pattern is skipped and COUNTED,
    so the owner sees what the index left out instead of guessing.
    """
    found, skipped = [], 0
    skip_here = os.path.abspath(skip_here) if skip_here else None
    for folder, dirs, files in os.walk(root, followlinks=False):
        parent = os.path.normpath(folder)
        keep = []
        for name in dirs:
            path = os.path.join(parent, name)
            try:
                if is_link(path):
                    skipped += 1
                    continue
                if skip_here and os.path.abspath(path) == skip_here:
                    skipped += 1
                    continue
            except OSError:
                skipped += 1
                continue
            if excluded(os.path.relpath(path, root).replace(os.sep, "/"),
                        patterns):
                skipped += 1
                continue
            keep.append(name)
        dirs[:] = keep
        for name in sorted(files, key=str.casefold):
            path = os.path.join(parent, name)
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            if excluded(relative, patterns):
                skipped += 1
                continue
            if (os.path.splitext(name)[1].lower() not in EXTENSIONS
                    and name.lower() not in ("dockerfile", "makefile")):
                skipped += 1
                continue
            found.append((path, relative))
    return found, skipped


def read_text(path):
    """Read ONE file, capped, and say plainly why it was refused if it was."""
    try:
        if is_link(path) or not os.path.isfile(path):
            return None, "not a plain file"
        if os.stat(path).st_size > MAX_FILE:
            return None, "over the size cap"
        with open(path, "rb") as stream:
            raw = stream.read(MAX_FILE + 1)
    except OSError as error:
        return None, "could not be opened: %s" % error.strerror
    if len(raw) > MAX_FILE:
        return None, "over the size cap"
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeError:
        return None, "not UTF-8 text"
    if "\0" in content:
        return None, "binary bytes inside"
    if SENSITIVE_CONTENT.search(content):
        return None, "holds a credential shape: refused into the index"
    return content, ""


def chunk_lines(content):
    """40-line excerpts on a 32-line stride: overlapping, so a function is
    never cut in half at the seam an answer would quote."""
    lines = content.splitlines()
    out = []
    start = 0
    while start < len(lines):
        end = min(start + CHUNK_LINES, len(lines))
        excerpt = "\n".join(lines[start:end])
        if excerpt.strip():
            out.append((start + 1, end, excerpt))
        if end >= len(lines):
            break
        start += STRIDE
    return out


def terms_for(relative, excerpt):
    """The plugin's OWN inverted index: which WORDS point at this chunk, and how
    strongly. This is what turns a search into an indexed lookup."""
    counts = Counter()
    for word in set(words_of(relative) + words_of(excerpt)) - STOP:
        counts[word] += 1
    for token in identifier_terms(excerpt):
        counts[token] += 1
    return counts


def index_estimate(done, total, elapsed_seconds):
    """Progress, stated the only honest way (D25): the rate is MEASURED from
    this run, and the estimate is labelled an estimate with its basis beside
    it. No number here is a guess dressed up as a measurement."""
    if elapsed_seconds <= 0 or total <= 0:
        return {"done": done, "total": total, "percent": 0.0,
                "rate_per_second": None, "estimate_seconds": None,
                "basis": "the walk has returned no file yet: nothing to measure"}
    rate = done / float(elapsed_seconds)
    remaining = max(0, total - done)
    return {"done": done, "total": total,
            "percent": round(min(100.0, done / float(total) * 100.0), 1),
            "rate_per_second": round(rate, 2),
            "estimate_seconds": (round(remaining / rate, 1) if rate > 0 else None),
            "basis": ("the walk found %d file(s); none has landed yet, so no "
                      "estimate is possible" % total) if done == 0 else
                      ("measured %s file(s) per second in this run"
                       % round(rate, 2))}
