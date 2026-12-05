"""Core accounts: users, password hashing, 2FA enrollment, recovery codes."""
import hashlib
import os
import secrets

from . import totp

RECOVERY_COUNT = 10

def hash_password(password):
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return "pbkdf2$120000$%s$%s" % (salt.hex(), dk.hex())

def verify_password(password, stored):
    try:
        _, iters, salt, dk = stored.split("$")
    except (AttributeError, ValueError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
    return secrets.compare_digest(candidate.hex(), dk)

def create_user(con, username, name, role, email=None, password=None):
    cur = con.execute(
        "INSERT INTO users(username,name,role,email,password_hash) VALUES(?,?,?,?,?)",
        (username, name, role, email, hash_password(password) if password else None))
    con.commit()
    return cur.lastrowid

def get_user(con, username):
    return con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()

def enroll_2fa(con, user_id):
    """Give a user a TOTP secret + one-time recovery codes.

    Returns (secret_b32, [recovery codes shown ONCE to the user]).
    Recovery codes are stored hashed; the plaintext exists only in this
    return value, so the user must write them down.
    """
    secret = totp.new_secret()
    con.execute("UPDATE users SET totp_secret=? WHERE id=?", (secret, user_id))
    codes = []
    for _ in range(RECOVERY_COUNT):
        code = secrets.token_hex(5)  # 10 hex chars, shown once
        con.execute("INSERT INTO recovery_codes(user_id, code_hash) VALUES(?,?)",
                    (user_id, hashlib.sha256(code.encode()).hexdigest()))
        codes.append(code)
    con.commit()
    return secret, codes

def use_recovery_code(con, user_id, code):
    """Consume one unused recovery code. Returns True if it was valid."""
    digest = hashlib.sha256((code or "").strip().lower().encode()).hexdigest()
    row = con.execute(
        "SELECT 1 FROM recovery_codes WHERE user_id=? AND code_hash=? AND used=0",
        (user_id, digest)).fetchone()
    if row is None:
        return False
    con.execute("UPDATE recovery_codes SET used=1 WHERE user_id=? AND code_hash=?",
                (user_id, digest))
    con.commit()
    return True

def remaining_recovery_codes(con, user_id):
    return con.execute(
        "SELECT COUNT(*) AS n FROM recovery_codes WHERE user_id=? AND used=0",
        (user_id,)).fetchone()["n"]
