"""Core office-driver chat. Messages live per vehicle; tablets show the
last 24 hours (the window a dispatcher cares about)."""
import time

WINDOW = 86400  # 24 hours

def send(con, bus, sender, vehicle_id, body):
    body = (body or "").strip()
    if not body:
        raise ValueError("empty message")
    cur = con.execute(
        "INSERT INTO chat_messages(sender, vehicle_id, body, at) VALUES(?,?,?,?)",
        (sender, vehicle_id, body, time.time()))
    message_id = cur.lastrowid
    con.commit()
    bus.publish("chat.message", {"message_id": message_id, "vehicle_id": vehicle_id})
    return message_id

def recent(con, vehicle_id, window=WINDOW):
    """Newest-first messages within the window (default 24h)."""
    rows = con.execute(
        "SELECT * FROM chat_messages WHERE vehicle_id=? AND at>=? ORDER BY at DESC",
        (vehicle_id, time.time() - window)).fetchall()
    return [dict(r) for r in reversed(rows)]

def unread_count(con, vehicle_id, since):
    return con.execute(
        "SELECT COUNT(*) n FROM chat_messages WHERE vehicle_id=? AND at>?",
        (vehicle_id, since)).fetchone()["n"]
