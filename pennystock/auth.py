# free signals: https://194-242-56-10.sslip.io/m/gh
"""Sign-in: password (Argon2), 2FA (TOTP), sessions and attempt limits."""

import hashlib
import hmac
import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from . import config
from .db import db

_ph = PasswordHasher()
# Used when the user does not exist, so that response time does not reveal usernames
_DUMMY_HASH = _ph.hash("not-a-real-password-for-timing-only")

IP_WINDOW_SECONDS = 15 * 60
IP_MAX_FAILS = 10
USER_MAX_FAILS = 5
USER_LOCK_SECONDS = 15 * 60
ATTEMPT_RETENTION_SECONDS = 30 * 24 * 3600


def now() -> int:
    return int(time.time())


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------- passwords ----------

def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _ph.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# ---------- TOTP ----------

def new_totp_secret() -> str:
    return pyotp.random_base32()


def check_totp(secret: str, code: str, last_step: int):
    """Returns the accepted time step or None.

    Accepts the code of the previous, current and next 30 s window.
    A code that has been used once is not accepted again.
    """
    code = (code or "").strip().replace(" ", "")
    if len(code) != 6 or not code.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    current = now() // 30
    for step in (current - 1, current, current + 1):
        if step <= last_step:
            continue
        if hmac.compare_digest(totp.at(step * 30), code):
            return step
    return None


# ---------- sign-in ----------

def _record_attempt(conn, ip: str, username: str, success: bool) -> None:
    t = now()
    conn.execute(
        "INSERT INTO login_attempts (ip, username, success, at) VALUES (?, ?, ?, ?)",
        (ip, username[:64], 1 if success else 0, t),
    )
    conn.execute("DELETE FROM login_attempts WHERE at < ?", (t - ATTEMPT_RETENTION_SECONDS,))


def audit(event: str, detail: str = "") -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO audit_log (at, event, detail) VALUES (?, ?, ?)",
            (now(), event, detail[:500]),
        )


def authenticate(username: str, password: str, code: str, ip: str):
    """Returns (user_id or None, reason). The reason is for the log only, never shown to the user."""
    username = (username or "").strip()
    t = now()
    with db() as conn:
        fails = conn.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE ip = ? AND success = 0 AND at > ?",
            (ip, t - IP_WINDOW_SECONDS),
        ).fetchone()[0]
        if fails >= IP_MAX_FAILS:
            _record_attempt(conn, ip, username, False)
            return None, "ip-limit"

        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row is None:
            verify_password(_DUMMY_HASH, password or "")
            _record_attempt(conn, ip, username, False)
            return None, "unknown-user"

        if row["locked_until"] > t:
            _record_attempt(conn, ip, username, False)
            return None, "user-locked"

        password_ok = verify_password(row["password_hash"], password or "")
        step = check_totp(row["totp_secret"], code, row["totp_last_step"]) if password_ok else None

        if not password_ok or step is None:
            failed = row["failed_count"] + 1
            if failed >= USER_MAX_FAILS:
                conn.execute(
                    "UPDATE users SET failed_count = 0, locked_until = ? WHERE id = ?",
                    (t + USER_LOCK_SECONDS, row["id"]),
                )
            else:
                conn.execute("UPDATE users SET failed_count = ? WHERE id = ?", (failed, row["id"]))
            _record_attempt(conn, ip, username, False)
            return None, "wrong-password" if not password_ok else "wrong-2fa"

        conn.execute(
            "UPDATE users SET failed_count = 0, locked_until = 0, totp_last_step = ? WHERE id = ?",
            (step, row["id"]),
        )
        if _ph.check_needs_rehash(row["password_hash"]):
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (_ph.hash(password), row["id"]),
            )
        _record_attempt(conn, ip, username, True)
        return row["id"], "ok"


# ---------- sessions ----------

def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    t = now()
    with db() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE last_seen < ? OR created_at < ?",
            (t - config.SESSION_IDLE_SECONDS, t - config.SESSION_MAX_SECONDS),
        )
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, last_seen) "
            "VALUES (?, ?, ?, ?, ?)",
            (_hash_token(token), user_id, csrf, t, t),
        )
    return token


def get_session(token):
    if not token:
        return None
    t = now()
    token_hash = _hash_token(token)
    with db() as conn:
        row = conn.execute(
            "SELECT s.token_hash, s.user_id, s.csrf_token, s.created_at, s.last_seen, u.username "
            "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        if row["last_seen"] < t - config.SESSION_IDLE_SECONDS or row["created_at"] < t - config.SESSION_MAX_SECONDS:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None
        if t - row["last_seen"] > 60:
            conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (t, token_hash))
        return dict(row)


def delete_session(token) -> None:
    if not token:
        return
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))


def delete_all_sessions() -> int:
    with db() as conn:
        cur = conn.execute("DELETE FROM sessions")
        return cur.rowcount
