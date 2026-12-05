"""Core roles & permissions. The owner role always exists and holds everything."""

CORE_PERMISSIONS = [
    "jobs.view", "jobs.create", "jobs.assign", "jobs.complete",
    "drivers.manage", "vehicles.manage", "schedule.manage",
    "chat.use", "vehicles.pair", "schedule.view", "users.manage",
    "settings.manage", "export.data",
]

def seed(con):
    for perm in CORE_PERMISSIONS:
        con.execute("INSERT OR IGNORE INTO permissions(id) VALUES(?)", (perm,))
    row = con.execute("SELECT id FROM roles WHERE name='owner'").fetchone()
    if row is None:
        cur = con.execute("INSERT INTO roles(name) VALUES('owner')")
        role_id = cur.lastrowid
    else:
        role_id = row["id"]
    for perm in CORE_PERMISSIONS:
        con.execute("INSERT OR IGNORE INTO role_permissions(role_id,permission_id) "
                    "VALUES(?,?)", (role_id, perm))
    con.commit()

def ensure_role(con, name):
    row = con.execute("SELECT id FROM roles WHERE name=?", (name,)).fetchone()
    if row is None:
        cur = con.execute("INSERT INTO roles(name) VALUES(?)", (name,))
        con.commit()
        return cur.lastrowid
    return row["id"]

def grant(con, role_name, perm):
    if con.execute("SELECT 1 FROM permissions WHERE id=?", (perm,)).fetchone() is None:
        raise ValueError("unknown permission %r" % perm)
    con.execute("INSERT OR IGNORE INTO role_permissions(role_id,permission_id) VALUES(?,?)",
                (ensure_role(con, role_name), perm))
    con.commit()

def revoke(con, role_name, perm):
    con.execute("DELETE FROM role_permissions WHERE permission_id=? AND role_id="
                "(SELECT id FROM roles WHERE name=?)", (perm, role_name))
    con.commit()

def has_perm(con, user_id, perm):
    return con.execute(
        "SELECT 1 FROM users u JOIN roles r ON r.name=u.role "
        "JOIN role_permissions rp ON rp.role_id=r.id "
        "WHERE u.id=? AND rp.permission_id=?", (user_id, perm)).fetchone() is not None

def permissions_for(con, user_id):
    return [r["permission_id"] for r in con.execute(
        "SELECT rp.permission_id FROM users u JOIN roles r ON r.name=u.role "
        "JOIN role_permissions rp ON rp.role_id=r.id WHERE u.id=?", (user_id,))]
