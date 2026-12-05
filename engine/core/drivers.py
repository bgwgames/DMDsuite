"""Core drivers. A driver may be assigned to a home vehicle."""

def create_driver(con, bus, name, vehicle_id=None):
    cur = con.execute("INSERT INTO drivers(name, vehicle_id) VALUES(?,?)", (name, vehicle_id))
    driver_id = cur.lastrowid
    con.commit()
    bus.publish("driver.added", {"driver_id": driver_id})
    return driver_id

def assign_vehicle(con, bus, driver_id, vehicle_id):
    con.execute("UPDATE drivers SET vehicle_id=? WHERE id=?", (vehicle_id, driver_id))
    con.commit()
    bus.publish("driver.assigned", {"driver_id": driver_id, "vehicle_id": vehicle_id})

def list_drivers(con):
    return [dict(r) for r in con.execute(
        "SELECT d.id, d.name, d.vehicle_id, v.code AS vehicle_code "
        "FROM drivers d LEFT JOIN vehicles v ON v.id=d.vehicle_id ORDER BY d.id")]
