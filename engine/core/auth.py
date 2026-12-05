"""Core sign-in: password + 2FA app (TOTP) or one-time recovery code.

Wrong attempts (password OR 2FA) count toward lockout; a locked account
rejects everything - including correct credentials - until the window
passes. Sessions are bearer tokens with a fixed lifetime.
"""
import secrets
import time

from . import accounts

SESSION_TTL = 43200   # 12 hours
LOCK_AFTER = 5        # failed attempts...
LOCK_WINDOW = 900     # ...within 15 minutes
LOCK_FOR = 900        # lock for 15 minutes

class AuthError(Exception):
    pass

def lock_seconds_left(con, username):
    rows = con.execute(
        "SELECT at FROM failed_logins WHERE username=? AND at>? ORDER BY at DESC",
        (username, time.time() - LOCK_WINDOW)).fetchall()
    if len(rows) < LOCK_AFTER:
        return 0
    return max(0, int(LOCK_FOR - (time.time() - rows[0]["at"])))

def _record_failure(con, username):
    con.execute("INSERT INTO failed_logins(username, at) VALUES(?,?)",
                (username, time.time()))
    con.commit()

def sign_in(con, bus, username, password, code):
    """Returns a session token. Raises AuthError with a plain-English reason."""
    user = accounts.get_user(con, username)
    if user is None or not user["password_hash"]:
        raise AuthError("No account with that name.")
    left = lock_seconds_left(con, username)
    if left:
        raise AuthError("Too many failed attempts. Try again in %d seconds." % left)
    if not accounts.verify_password(password, user["password_hash"]):
        _record_failure(con, username)
        raise AuthError("Wrong password.")
    two_fa_ok = (user["totp_secret"] is None) or totp_verify(user["totp_secret"], code) \
        or accounts.use_recovery_code(con, user["id"], code)
    if not two_fa_ok:
        _record_failure(con, username)
        raise AuthError("That 2FA code is not valid.")
    con.execute("DELETE FROM failed_logins WHERE username=?", (username,))
    token = secrets.token_urlsafe(32)
    now = time.time()
    con.execute("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                (token, user["id"], now, now + SESSION_TTL))
    con.commit()
    bus.publish("auth.signed_in", {"username": username})
    return token

def totp_verify(secret_b32, code):
    from . import totp
    return totp.verify(secret_b32, code)

def current_user(con, token):
    if not token:
        return None
    return con.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token=? AND s.expires_at>?", (token, time.time())).fetchone()

def sign_out(con, token):
    con.execute("DELETE FROM sessions WHERE token=?", (token,))
    con.commit()
