"""Core job lifecycle. The status flow is the shared spine every plugin hangs off."""
import time

STATUSES = ["open", "assigned", "in_progress", "completed", "cancelled"]

def create_job(con, bus, title, driver_id=None, vehicle_id=None):
    now = time.time()
    cur = con.execute(
        "INSERT INTO jobs(title,status,driver_id,vehicle_id,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?)", (title, "open", driver_id, vehicle_id, now, now))
    job_id = cur.lastrowid
    con.commit()
    bus.publish("job.created", {"job_id": job_id, "title": title})
    return job_id

def set_status(con, bus, job_id, status):
    if status not in STATUSES:
        raise ValueError("unknown status %r" % status)
    con.execute("UPDATE jobs SET status=?, updated_at=? WHERE id=?",
                (status, time.time(), job_id))
    con.commit()
    bus.publish("job.status_changed", {"job_id": job_id, "status": status})
    if status == "completed":
        bus.publish("job.completed", {"job_id": job_id})
