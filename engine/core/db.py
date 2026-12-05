"""Core database: SQLite, schema versioning, settings.

Disk rules (spec 8): WAL mode with bounded journal, small writes,
bounded backups. Plugin tables are created by plugins themselves (rule 2).
"""
import json
import os
import sqlite3

SCHEMA_VERSION = 2

CORE_SQL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, name TEXT,
    role TEXT NOT NULL, email TEXT, password_hash TEXT, totp_secret TEXT);
CREATE TABLE IF NOT EXISTS roles (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS permissions (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS role_permissions (
    role_id INTEGER REFERENCES roles(id), permission_id TEXT REFERENCES permissions(id),
    PRIMARY KEY(role_id, permission_id));
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id),
    created_at REAL, expires_at REAL);
CREATE TABLE IF NOT EXISTS failed_logins (id INTEGER PRIMARY KEY, username TEXT, at REAL);
CREATE TABLE IF NOT EXISTS recovery_codes (
    user_id INTEGER REFERENCES users(id), code_hash TEXT, used INTEGER DEFAULT 0,
    PRIMARY KEY(user_id, code_hash));
CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY, name TEXT, code TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS pairing (
    code TEXT PRIMARY KEY, target_type TEXT, target_id INTEGER,
    created_at REAL, expires_at REAL, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY, label TEXT, target_type TEXT, target_id INTEGER,
    created_at REAL, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS drivers (
    id INTEGER PRIMARY KEY, name TEXT, vehicle_id INTEGER REFERENCES vehicles(id));
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    driver_id INTEGER REFERENCES drivers(id), vehicle_id INTEGER REFERENCES vehicles(id),
    created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY, driver_id INTEGER REFERENCES drivers(id),
    starts REAL, ends REAL);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY, sender TEXT, vehicle_id INTEGER REFERENCES vehicles(id),
    body TEXT, at REAL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS installed_features (
    id TEXT PRIMARY KEY, version INTEGER, options TEXT, capabilities TEXT);
"""

CORE_TABLES = [
    "meta", "users", "roles", "permissions", "role_permissions", "sessions",
    "failed_logins", "recovery_codes", "vehicles", "pairing", "devices",
    "drivers", "jobs", "shifts", "chat_messages", "settings",
    "installed_features",
]

def connect(path):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con

def _migrate(con):
    """Pre-release schema moves (no customer data exists yet)."""
    cols = [r["name"] for r in con.execute("PRAGMA table_info(vehicles)")]
    if "paired_tablet" in cols:
        con.execute("ALTER TABLE vehicles DROP COLUMN paired_tablet")
    row = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='pairing'").fetchone()
    if row and "vehicle_id" in (row["sql"] or ""):
        con.execute("DROP TABLE pairing")  # replaced by generic device pairing
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                   "name='installed_features'").fetchone():
        cols = [r["name"] for r in
                con.execute("PRAGMA table_info(installed_features)")]
        if "capabilities" not in cols:
            con.execute("ALTER TABLE installed_features "
                        "ADD COLUMN capabilities TEXT")

def init(con):
    _migrate(con)
    con.executescript(CORE_SQL)
    set_setting(con, "schema_version", str(SCHEMA_VERSION))
    con.commit()

def get_setting(con, key, default=None):
    row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default

def set_setting(con, key, value):
    con.execute("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value)))
