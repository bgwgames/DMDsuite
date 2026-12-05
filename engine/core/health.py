"""Core health / diagnostics (spec 9): what IS happening, machine-readable.

Read-only. This is the foundation the Owner App and Support App build on:
the same structure feeds the AI knowledge bundle later, so every check has
a plain-English name and detail."""
import os

from . import backups, db

def _count(con, table):
    return con.execute("SELECT COUNT(*) n FROM %s" % table).fetchone()["n"]

def diagnose(con, data_dir):
    checks = []
    def check(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # 1. database integrity (fast version)
    integrity = [r[0] for r in con.execute("PRAGMA quick_check")]
    check("database_integrity", integrity == ["ok"],
          "quick_check: %s" % ", ".join(integrity))

    # 2. schema version present
    version = db.get_setting(con, "schema_version")
    check("schema_version", version is not None,
          "schema_version=%s (current core: %d)" % (version, db.SCHEMA_VERSION))

    # 3. installed plugins are recorded
    feats = [r["id"] for r in con.execute(
        "SELECT id FROM installed_features ORDER BY id")]
    check("features_recorded", True, "%d plugin(s): %s" % (len(feats), ", ".join(feats) or "none"))

    # 4. owner exists (someone can always get in and manage)
    owners = con.execute(
        "SELECT COUNT(*) n FROM users WHERE role='owner'").fetchone()["n"]
    check("owner_account", owners >= 1, "%d owner account(s)" % owners)

    # 5. disk budget: db size + backup bounds
    row = con.execute("PRAGMA database_list").fetchone()
    db_size = os.path.getsize(row[2]) if row[2] and os.path.exists(row[2]) else 0
    blist = backups.list_backups(data_dir)
    check("backup_bound", len(blist) <= backups.BACKUP_KEEP,
          "%d backup(s), limit %d" % (len(blist), backups.BACKUP_KEEP))

    # 6. freshness of the newest backup (informational: warn after 48h)
    age = backups.newest_backup_age(data_dir)
    if age is None:
        check("backup_fresh", False, "no backups yet")
    else:
        check("backup_fresh", age < 172800,
              "newest backup %.1f hours old" % (age / 3600))

    counts = {
        "users": _count(con, "users"),
        "active_sessions": _count(con, "sessions"),
        "vehicles": _count(con, "vehicles"),
        "paired_devices": con.execute(
            "SELECT COUNT(*) n FROM devices WHERE active=1").fetchone()["n"],
        "drivers": _count(con, "drivers"),
        "jobs_by_status": {r["status"]: r["n"] for r in con.execute(
            "SELECT status, COUNT(*) n FROM jobs GROUP BY status")},
    }

    return {
        "status": "ok" if all(c["ok"] for c in checks) else "degraded",
        "schema_version": version,
        "plugins": feats,
        "db_size_bytes": db_size,
        "backups": {"count": len(blist), "limit": backups.BACKUP_KEEP,
                    "newest_age_seconds": age},
        "counts": counts,
        "checks": checks,
    }
