"""SQLite-backed user accounts and API tokens for per-user isolation."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOCAL_USER_ID = "local"
SESSION_COOKIE = "sc_session"
_PBKDF2_ITERATIONS = 200_000
_MIN_PASSWORD_LEN = 8
_VALID_AUTH_MODES = ("off", "optional", "required")
LAST_USED_REFRESH_SECONDS = 60

_lock = threading.RLock()
_conn_local = threading.local()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    created_at TEXT,
    disabled INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS api_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    label TEXT,
    created_at TEXT,
    last_used_at TEXT
);
"""


def auth_mode() -> str:
    """Return SC_AUTH_MODE: 'off' | 'optional' (default) | 'required'."""
    mode = os.environ.get("SC_AUTH_MODE", "optional").strip().lower()
    return mode if mode in _VALID_AUTH_MODES else "optional"


def allow_signup() -> bool:
    """Return True unless SC_ALLOW_SIGNUP is explicitly 'false'."""
    return os.environ.get("SC_ALLOW_SIGNUP", "true").strip().lower() != "false"


def _db_path() -> Path:
    env = os.environ.get("SC_USERS_DB", "").strip()
    if env:
        return Path(env).expanduser()
    from src.config import WORKDIR

    return Path(WORKDIR) / "users.db"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_conn() -> sqlite3.Connection:
    path = str(_db_path().resolve())
    cached_path = getattr(_conn_local, "path", None)
    conn = getattr(_conn_local, "conn", None)
    if conn is not None and cached_path == path:
        return conn
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(_SCHEMA_SQL)
    conn.commit()
    _conn_local.path = path
    _conn_local.conn = conn
    return conn


def _row_to_user(row: tuple) -> dict:
    return {
        "id": row[0],
        "username": row[1],
        "role": row[2],
        "created_at": row[3],
        "disabled": bool(row[4]),
    }


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """Derive a PBKDF2-HMAC-SHA256 hex digest and salt."""
    salt_hex = salt if salt is not None else secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_hex.encode("utf-8"),
        _PBKDF2_ITERATIONS,
    ).hex()
    return digest, salt_hex


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    """Constant-time password check; empty hash/salt never verifies."""
    if not password_hash or not salt:
        return False
    computed, _ = hash_password(password, salt)
    return hmac.compare_digest(computed, password_hash)


def ensure_local_user() -> dict:
    """Create the anonymous/legacy ``local`` user idempotently (no usable password)."""
    with _lock:
        conn = _get_conn()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO users "
                "(id, username, password_hash, salt, role, created_at, disabled) "
                "VALUES (?, ?, '', '', 'user', ?, 0)",
                (LOCAL_USER_ID, LOCAL_USER_ID, _utcnow()),
            )
        row = conn.execute(
            "SELECT id, username, role, created_at, disabled FROM users WHERE id = ?",
            (LOCAL_USER_ID,),
        ).fetchone()
    return _row_to_user(row)


def create_user(username: str, password: str, role: str = "user") -> dict:
    """Create a new user. Rejects duplicates, invalid names, and passwords < 8 chars."""
    clean = (username or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean or "\x00" in clean:
        raise ValueError("Invalid username")
    if clean == LOCAL_USER_ID:
        raise ValueError("Username already exists")
    if not isinstance(password, str) or len(password) < _MIN_PASSWORD_LEN:
        raise ValueError(f"Password must be at least {_MIN_PASSWORD_LEN} characters")

    pw_hash, salt = hash_password(password)
    user_id = uuid.uuid4().hex
    now = _utcnow()

    with _lock:
        conn = _get_conn()
        try:
            conn.execute(
                "INSERT INTO users "
                "(id, username, password_hash, salt, role, created_at, disabled) "
                "VALUES (?, ?, ?, ?, ?, ?, 0)",
                (user_id, clean, pw_hash, salt, role, now),
            )
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            raise ValueError(f"Username already exists: {clean}") from exc
        else:
            conn.commit()

    return {
        "id": user_id,
        "username": clean,
        "role": role,
        "created_at": now,
        "disabled": False,
    }


def authenticate(username: str, password: str) -> dict | None:
    """Verify username and password; returns user dict or None (disabled -> None)."""
    clean = (username or "").strip()
    if not clean or not password:
        return None
    with _lock:
        row = _get_conn().execute(
            "SELECT id, username, role, created_at, disabled, password_hash, salt "
            "FROM users WHERE username = ?",
            (clean,),
        ).fetchone()
    if row is None or row[4]:
        return None
    if not verify_password(password, row[5], row[6]):
        return None
    return _row_to_user(row[:5])


def issue_token(user_id: str, label: str | None = None) -> str:
    """Mint an ``sc_<urlsafe>`` token for ``user_id`` and store its SHA-256 hash."""
    with _lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT id, disabled FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if row is None or row[1]:
            raise ValueError(f"Cannot issue token for unknown or disabled user: {user_id}")
        raw = f"sc_{secrets.token_urlsafe(32)}"
        with conn:
            conn.execute(
                "INSERT INTO api_tokens (token_hash, user_id, label, created_at, last_used_at) "
                "VALUES (?, ?, ?, ?, NULL)",
                (_sha256_hex(raw), user_id, label, _utcnow()),
            )
    return raw


def revoke_token(token: str) -> bool:
    """Delete a token by its raw value. Returns True if it existed."""
    if not token:
        return False
    with _lock:
        conn = _get_conn()
        with conn:
            cur = conn.execute(
                "DELETE FROM api_tokens WHERE token_hash = ?",
                (_sha256_hex(token),),
            )
    return cur.rowcount > 0


def resolve_token(token: str) -> dict | None:
    """Resolve a raw token to its active user, updating ``last_used_at``."""
    if not token:
        return None
    token_hash = _sha256_hex(token)
    with _lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT u.id, u.username, u.role, u.created_at, u.disabled "
            "FROM api_tokens t JOIN users u ON t.user_id = u.id "
            "WHERE t.token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None or row[4]:
            return None
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(seconds=LAST_USED_REFRESH_SECONDS)).isoformat()
        cur = conn.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE token_hash = ? "
            "AND (last_used_at IS NULL OR last_used_at < ?)",
            (now.isoformat(), token_hash, cutoff),
        )
        if cur.rowcount:
            conn.commit()
        else:
            conn.rollback()
    return _row_to_user(row)


def get_user(user_id: str) -> dict | None:
    """Return a user dict by id, or None."""
    with _lock:
        row = _get_conn().execute(
            "SELECT id, username, role, created_at, disabled FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return _row_to_user(row) if row is not None else None


def get_user_by_username(username: str) -> dict | None:
    """Return a user dict by username, or None."""
    clean = (username or "").strip()
    if not clean:
        return None
    with _lock:
        row = _get_conn().execute(
            "SELECT id, username, role, created_at, disabled FROM users WHERE username = ?",
            (clean,),
        ).fetchone()
    return _row_to_user(row) if row is not None else None


def revoke_user_tokens(user_id: str) -> int:
    """Delete all API tokens for ``user_id``; return how many were revoked."""
    with _lock:
        conn = _get_conn()
        with conn:
            cur = conn.execute(
                "DELETE FROM api_tokens WHERE user_id = ?", (user_id,)
            )
    return cur.rowcount


def list_user_token_counts() -> dict[str, int]:
    """Return ``{user_id: token_count}`` for users holding tokens."""
    with _lock:
        rows = _get_conn().execute(
            "SELECT user_id, COUNT(*) FROM api_tokens GROUP BY user_id"
        ).fetchall()
    return {row[0]: row[1] for row in rows}


def list_users() -> list[dict]:
    """List all users ordered by creation time."""
    with _lock:
        rows = _get_conn().execute(
            "SELECT id, username, role, created_at, disabled "
            "FROM users ORDER BY created_at ASC"
        ).fetchall()
    return [_row_to_user(r) for r in rows]


def set_user_disabled(user_id: str, disabled: bool) -> bool:
    """Enable or disable a user. Returns True if the user existed."""
    with _lock:
        conn = _get_conn()
        with conn:
            cur = conn.execute(
                "UPDATE users SET disabled = ? WHERE id = ?",
                (1 if disabled else 0, user_id),
            )
    return cur.rowcount > 0


def delete_user(user_id: str) -> bool:
    """Delete a user and all of their API tokens. Returns True if the user existed."""
    with _lock:
        conn = _get_conn()
        with conn:
            conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))
            cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return cur.rowcount > 0
