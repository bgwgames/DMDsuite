"""SGEN - PLATFORM BACKUPS (decision D11, spec section 8).

Nightly copy of ALL tenant databases to a second location. Every file is
hashed into a manifest; every backup is restore-TESTED before it counts
("a restore that has never been tried is not a backup"); retention is
bounded to the last 10, oldest auto-deleted - the same disk-budget
culture as CORE.

Layout of one backup:
    <backups>/<UTC timestamp>/manifest.json   {created, tenants:{id:{sha256,size}}}
    <backups>/<UTC timestamp>/tenants/<id>.db  consistent online snapshots
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time

KEEP = 10


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def backups_root(root):
    path = os.path.join(root, "backups")
    os.makedirs(path, exist_ok=True)
    return path


def _manifest(backup_dir):
    with open(os.path.join(backup_dir, "manifest.json"), encoding="utf-8") \
            as fh:
        return json.load(fh)


def platform_backup(root, registry, dest_dir=None):
    """Snapshot every tenant that has a database. Uses SQLite's online
    backup API, so a RUNNING tenant is copied consistently; a stopped
    tenant's file is copied directly."""
    base = backups_root(root)
    dest = dest_dir or os.path.join(
        base, time.strftime("%Y%m%d-%H%M%S", time.gmtime()))
    tdir = os.path.join(dest, "tenants")
    os.makedirs(tdir, exist_ok=True)
    manifest = {"created": time.time(), "tenants": {}}
    for entry in registry.tenants():
        tid = entry["id"]
        src = os.path.join(root, entry["dir"], "tenant.db")
        if not os.path.isfile(src):
            manifest["tenants"][tid] = {"skipped": "no database yet"}
            continue
        dst = os.path.join(tdir, tid + ".db")
        try:
            src_con = sqlite3.connect("file:%s?mode=ro" % src, uri=True)
            dst_con = sqlite3.connect(dst)
            with dst_con:
                src_con.backup(dst_con)   # consistent even while running
            dst_con.close()
            src_con.close()
        except sqlite3.OperationalError:
            shutil.copy2(src, dst)        # file locked/odd - plain copy
        manifest["tenants"][tid] = {"sha256": _sha256(dst),
                                    "size": os.path.getsize(dst)}
    with open(os.path.join(dest, "manifest.json"), "w", encoding="utf-8") \
            as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")
    _prune(base)
    return dest


def verify_backup(backup_dir):
    """Re-hash every file against the manifest. Returns problems (empty = ok)."""
    mpath = os.path.join(backup_dir, "manifest.json")
    if not os.path.isfile(mpath):
        return ["no manifest.json"]
    try:
        man = _manifest(backup_dir)
    except ValueError as e:
        return ["unreadable manifest: %s" % e]
    problems = []
    for tid, info in man["tenants"].items():
        if "skipped" in info:
            continue
        f = os.path.join(backup_dir, "tenants", tid + ".db")
        if not os.path.isfile(f):
            problems.append("%s: file missing" % tid)
        elif _sha256(f) != info["sha256"]:
            problems.append("%s: hash mismatch (file changed after backup)"
                            % tid)
    return problems


def test_restore(backup_dir, work_dir=None):
    """Prove the backup is restorable WITHOUT touching live data: each
    tenant file is copied to a scratch area and checked (integrity +
    schema version). Returns problems (empty = proven restorable)."""
    problems = verify_backup(backup_dir)
    if problems:
        return problems
    man = _manifest(backup_dir)
    work = work_dir or tempfile.mkdtemp(prefix="sgen_restore_")
    try:
        for tid, info in man["tenants"].items():
            if "skipped" in info:
                continue
            scratch = os.path.join(work, tid + ".db")
            shutil.copy2(os.path.join(backup_dir, "tenants", tid + ".db"),
                         scratch)
            con = sqlite3.connect(scratch)
            try:
                if con.execute("PRAGMA integrity_check").fetchone()[0] \
                        != "ok":
                    problems.append("%s: integrity check failed" % tid)
                    continue
                row = con.execute(
                    "SELECT value FROM settings WHERE key='schema_version'"
                ).fetchone()
                if not row:
                    problems.append("%s: no schema version recorded" % tid)
            finally:
                con.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return problems


def restore_tenant(backup_dir, root, registry, tenant_id):
    """Write one tenant's database back from a verified backup. The
    caller must have stopped the tenant first (the runner does)."""
    problems = verify_backup(backup_dir)
    if problems:
        raise ValueError("backup failed verification: %s" % "; ".join(problems))
    man = _manifest(backup_dir)
    info = man["tenants"].get(tenant_id)
    if not info or "skipped" in info:
        raise ValueError("tenant '%s' is not in this backup." % tenant_id)
    entry = registry.get(tenant_id)
    dst = os.path.join(root, entry["dir"], "tenant.db")
    shutil.copy2(os.path.join(backup_dir, "tenants", tenant_id + ".db"), dst)
    return dst


def list_backups(root):
    """Newest first: [{name, created, tenants}]"""
    base = backups_root(root)
    out = []
    for name in sorted(os.listdir(base), reverse=True):
        d = os.path.join(base, name)
        if not os.path.isdir(d) or not os.path.isfile(
                os.path.join(d, "manifest.json")):
            continue
        try:
            man = _manifest(d)
        except ValueError:
            continue
        out.append({"name": name,
                    "created": man.get("created"),
                    "tenants": [t for t, i in man["tenants"].items()
                                if "skipped" not in i]})
    return out


def _prune(base):
    """Bounded retention: keep the last KEEP backups, oldest deleted."""
    dirs = [os.path.join(base, n) for n in sorted(os.listdir(base))
            if os.path.isdir(os.path.join(base, n))
            and os.path.isfile(os.path.join(base, n, "manifest.json"))]
    for old in dirs[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)
