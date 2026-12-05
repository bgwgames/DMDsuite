"""TOTP - the 2FA authenticator-app standard (RFC 6238), pure stdlib.

The same algorithm Google Authenticator / Authy use. A user enrolls with a
secret; their app then shows a new 6-digit code every 30 seconds, and we
verify against the current step plus one step either side (phone clocks
drift).
"""
import base64
import hashlib
import hmac
import os
import struct
import time

STEP = 30
DIGITS = 6

def new_secret():
    return base64.b32encode(os.urandom(20)).decode()

def totp_code(secret_b32, t=None, step=STEP):
    key = base64.b32decode(secret_b32)
    counter = int((t if t is not None else time.time()) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF
    return "%0*d" % (DIGITS, value % (10 ** DIGITS))

def verify(secret_b32, code, t=None, window=1):
    """Accept the current step or one step either side."""
    code = (code or "").strip()
    if not (code.isdigit() and len(code) == DIGITS):
        return False
    base = t if t is not None else time.time()
    for offset in range(-window, window + 1):
        if hmac.compare_digest(totp_code(secret_b32, base + offset * STEP), code):
            return True
    return False

def otpauth_uri(issuer, username, secret_b32):
    """The setup link an authenticator app scans/enters."""
    return ("otpauth://totp/%s:%s?secret=%s&issuer=%s&period=%d"
            % (issuer, username, secret_b32, issuer, STEP))
