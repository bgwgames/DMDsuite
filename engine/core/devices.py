"""Core trusted-device pairing (hardware pairing).

A device (tablet, laptop, phone) is paired ONCE to a target:
  * a VEHICLE   -> van tablet; gets the scoped /api/t/* routes for that van
  * a USER      -> the device acts as that person, with exactly their
                   permissions - no password ever typed on the device

After pairing, the device authenticates by its device id alone. Nothing to
phish, nothing to leak, and the business owner can UNPAIR any device at any
time, cutting its access instantly. Pairing codes are one-time and die in
15 minutes. Re-pairing a device moves its binding to the new target (the old
target loses it immediately).
"""
import secrets
import time

CODE_TTL = 900  # 15 minutes
ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"  # no vowels, no 0/O/1/I confusion
TARGETS = ("user", "vehicle")
_TABLE = {"user": "users", "vehicle": "vehicles"}

class DeviceError(Exception):
    pass

def _new_code():
    return "".join(secrets.choice(ALPHABET) for _ in range(6))

def make_pairing_code(con, bus, target_type, target_id):
    """Authorized action: mint a one-time code to pair a device to a target."""
    if target_type not in TARGETS:
        raise DeviceError("pairing target must be 'user' or 'vehicle'")
    if con.execute("SELECT 1 FROM %s WHERE id=?" % _TABLE[target_type], (target_id,)).fetchone() is None:
        raise DeviceError("that %s does not exist" % target_type)
    code = _new_code()
    now = time.time()
    con.execute("INSERT INTO pairing(code,target_type,target_id,created_at,expires_at) "
                "VALUES(?,?,?,?,?)", (code, target_type, target_id, now, now + CODE_TTL))
    con.commit()
    bus.publish("device.code_made", {"target_type": target_type, "target_id": target_id})
    return code

def peek_target(con, code):
    """(target_type, target_id) for a still-valid unused code, or None."""
    row = con.execute(
        "SELECT * FROM pairing WHERE code=? AND used=0",
        ((code or "").strip().upper(),)).fetchone()
    if row is None or row["expires_at"] < time.time():
        return None
    return (row["target_type"], row["target_id"])

def pair_device(con, bus, code, device_id, label=None):
    """Device action: redeem a pairing code. One use, then it is gone."""
    target = peek_target(con, code)
    if target is None:
        raise DeviceError("That pairing code is not valid (or has expired).")
    con.execute("UPDATE pairing SET used=1 WHERE code=?", ((code or "").strip().upper(),))
    con.execute(
        "INSERT INTO devices(device_id,label,target_type,target_id,created_at,active) "
        "VALUES(?,?,?,?,?,1) "
        "ON CONFLICT(device_id) DO UPDATE SET "
        "label=COALESCE(excluded.label, devices.label), "
        "target_type=excluded.target_type, target_id=excluded.target_id, active=1",
        (device_id, label, target[0], target[1], time.time()))
    con.commit()
    bus.publish("device.paired", {"device_id": device_id, "target_type": target[0],
                                  "target_id": target[1]})
    return target

def resolve(con, device_id):
    """What is this active device bound to? (target_type, target_id) or None."""
    if not device_id:
        return None
    row = con.execute("SELECT * FROM devices WHERE device_id=? AND active=1",
                      (device_id,)).fetchone()
    return (row["target_type"], row["target_id"]) if row else None

def unpair_device(con, bus, device_id):
    """Owner action: remote revoke. Access dies the moment this returns."""
    cur = con.execute("UPDATE devices SET active=0 WHERE device_id=?", (device_id,))
    con.commit()
    if cur.rowcount:
        bus.publish("device.unpaired", {"device_id": device_id})
    return cur.rowcount > 0

def list_devices(con):
    return [dict(r) for r in con.execute(
        "SELECT * FROM devices ORDER BY created_at DESC")]
