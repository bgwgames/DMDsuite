"""Core bounded backups (spec 8): keep the last 10, oldest auto-deleted.

A backup is an ONLINE snapshot of the live SQLite database (sqlite3.backup),
so it is always a consistent, openable copy - taken without stopping the
instance. Backups live in <data_dir>/backups and are pruned to BACKUP_KEEP
after every new one. The platform-level nightly cross-location copy of all
tenant databases (spec 8) builds on this per-tenant mechanism in Phase 5.
"""
import os
import re
import sqlite3
import time

BACKUP_KEEP = 10
NAME_RE = re.compile(r"^backup-(\d{8}-\d{6})(-\d+)?\.sqlite$")

def backup_dir(data_dir):
    d = os.path.join(data_dir, "backups")
    os.makedirs(d, exist_ok=True)
    return d

def create_backup(con, data_dir, bus=None):
    """Snapshot the live DB into the backups folder; prune to BACKUP_KEEP."""
    d = backup_dir(data_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    # same-second backups get a counter; it must be MONOTONIC per timestamp,
    # never reused - even if an older file with that name was already pruned
    counters = []
    for f in os.listdir(d):
        m = NAME_RE.match(f)
        if m and m.group(1) == stamp and m.group(2):
            counters.append(int(m.group(2)[1:]))
    plain = os.path.join(d, "backup-%s.sqlite" % stamp)
    if counters:
        path = os.path.join(d, "backup-%s-%d.sqlite" % (stamp, max(counters) + 1))
    elif os.path.exists(plain):
        path = os.path.join(d, "backup-%s-1.sqlite" % stamp)
    else:
        path = plain
    dst = sqlite3.connect(path)
    try:
        con.backup(dst)
    finally:
        dst.close()
    pruned = _prune(d)
    if bus is not None:
        bus.publish("backup.created", {"path": path, "kept": BACKUP_KEEP,
                                       "pruned": pruned})
    return path

def _sort_key(fname):
    m = NAME_RE.match(fname)
    counter = int(m.group(2)[1:]) if m.group(2) else 0  # group carries the dash
    return (m.group(1), counter)  # timestamp, then same-second counter

def _prune(data_dir):
    """Keep the newest BACKUP_KEEP backups; delete the rest. Returns count."""
    files = [f for f in os.listdir(data_dir) if NAME_RE.match(f)]
    files.sort(key=_sort_key)
    doomed = files[:-BACKUP_KEEP] if len(files) > BACKUP_KEEP else []
    for f in doomed:
        os.remove(os.path.join(data_dir, f))
    return len(doomed)

def list_backups(data_dir):
    """Newest first: [{name, size_bytes, at}]"""
    d = backup_dir(data_dir) if os.path.isdir(os.path.join(data_dir, "backups")) else data_dir
    out = []
    matched = [f for f in os.listdir(d) if NAME_RE.match(f)]
    matched.sort(key=_sort_key, reverse=True)
    for f in matched:
        full = os.path.join(d, f)
        t = NAME_RE.match(f).group(1)
        at = time.mktime(time.strptime(t, "%Y%m%d-%H%M%S"))
        out.append({"name": f, "size_bytes": os.path.getsize(full), "at": at})
    return out

def newest_backup_age(data_dir):
    """Seconds since the newest backup, or None if there are none."""
    d = os.path.join(data_dir, "backups")
    if not os.path.isdir(d):
        return None
    files = [f for f in os.listdir(d) if NAME_RE.match(f)]
    if not files:
        return None
    newest = max(os.path.getmtime(os.path.join(d, f)) for f in files)
    return time.time() - newest

def maybe_backup(con, data_dir, bus=None, max_age=86400):
    """Backup only if the newest one is older than max_age (default: nightly)."""
    age = newest_backup_age(data_dir)
    if age is None or age > max_age:
        return create_backup(con, data_dir, bus)
    return None
