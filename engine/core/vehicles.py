"""Core vehicles. Tablet pairing lives in the core trusted-device layer
(engine/core/devices.py); these are the vehicle-scoped convenience wrappers."""
from . import devices

class PairingError(Exception):
    pass

def create_vehicle(con, bus, name, code=None):
    if code is None:
        n = con.execute("SELECT COUNT(*) n FROM vehicles").fetchone()["n"] + 1
        while True:
            code = "VAN-%02d" % n
            if con.execute("SELECT 1 FROM vehicles WHERE code=?", (code,)).fetchone() is None:
                break
            n += 1
    cur = con.execute("INSERT INTO vehicles(name, code) VALUES(?,?)", (name, code))
    vehicle_id = cur.lastrowid
    con.commit()
    bus.publish("vehicle.added", {"vehicle_id": vehicle_id, "code": code})
    return vehicle_id

def make_pairing_code(con, bus, vehicle_id):
    """Office action: mint a one-time pairing code for this vehicle."""
    return devices.make_pairing_code(con, bus, "vehicle", vehicle_id)

def pair_tablet(con, bus, code, tablet_id):
    """Tablet action: redeem a code. The code must have been issued for THIS kind of target."""
    target = devices.peek_target(con, code)
    if target is None:
        raise PairingError("That pairing code is not valid (or has expired).")
    if target[0] != "vehicle":
        raise PairingError("That pairing code was issued for a user account.")
    _, vehicle_id = devices.pair_device(con, bus, code, tablet_id)
    # domain alias: plugins that care about vans subscribe to this name
    bus.publish("vehicle.paired", {"vehicle_id": vehicle_id, "tablet_id": tablet_id})
    return vehicle_id

def unpair(con, bus, vehicle_id):
    """Release whatever device is currently bound to this vehicle."""
    row = con.execute(
        "SELECT device_id FROM devices WHERE target_type='vehicle' AND target_id=? AND active=1",
        (vehicle_id,)).fetchone()
    if row is None:
        return False
    return devices.unpair_device(con, bus, row["device_id"])

def tablet_for(con, tablet_id):
    """The vehicle this device is paired to, or None."""
    binding = devices.resolve(con, tablet_id)
    if binding and binding[0] == "vehicle":
        return con.execute("SELECT * FROM vehicles WHERE id=?", (binding[1],)).fetchone()
    return None
