"""Core schedules: shifts per driver. Drivers see their shifts on the tablet."""

def add_shift(con, bus, driver_id, starts, ends):
    if ends <= starts:
        raise ValueError("a shift must end after it starts")
    cur = con.execute("INSERT INTO shifts(driver_id, starts, ends) VALUES(?,?,?)",
                      (driver_id, starts, ends))
    shift_id = cur.lastrowid
    con.commit()
    bus.publish("shift.added", {"shift_id": shift_id, "driver_id": driver_id})
    return shift_id

def shifts_for(con, driver_id, t=None):
    """Shifts covering time t (default: now)."""
    import time as _time
    t = t if t is not None else _time.time()
    return [dict(r) for r in con.execute(
        "SELECT * FROM shifts WHERE driver_id=? AND starts<=? AND ends>? ORDER BY starts",
        (driver_id, t, t))]

def upcoming(con, driver_id, limit=10):
    import time as _time
    return [dict(r) for r in con.execute(
        "SELECT * FROM shifts WHERE driver_id=? AND ends>=? ORDER BY starts LIMIT ?",
        (driver_id, _time.time(), limit))]
