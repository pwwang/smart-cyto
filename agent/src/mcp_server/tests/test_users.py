"""Tests for SQLite-backed user store and API token management (src/users.py)."""

from __future__ import annotations

import sqlite3

import pytest

from src import users


@pytest.fixture(autouse=True)
def isolated_users_db(monkeypatch, tmp_path):
    db = tmp_path / "users.db"
    monkeypatch.setenv("SC_USERS_DB", str(db))
    return db


def test_password_hash_and_verify_round_trip():
    pw_hash, salt = users.hash_password("correct-horse-battery")
    assert pw_hash
    assert salt
    assert users.verify_password("correct-horse-battery", pw_hash, salt) is True
    assert users.verify_password("wrong-password", pw_hash, salt) is False
    # Empty hash or salt (e.g. local user) never verifies.
    assert users.verify_password("", "", "") is False
    assert users.verify_password("anything", "", salt) is False

    # Same salt reproduces the exact same digest.
    pw_hash2, salt2 = users.hash_password("correct-horse-battery", salt=salt)
    assert salt2 == salt
    assert pw_hash2 == pw_hash


def test_create_user_validation_and_duplicate_rejection():
    alice = users.create_user("alice", "s3cr3tpass")
    assert alice["username"] == "alice"
    assert alice["role"] == "user"
    assert alice["disabled"] is False
    assert "password_hash" not in alice
    assert "salt" not in alice

    # Duplicate username rejected.
    with pytest.raises(ValueError, match="already exists"):
        users.create_user("alice", "anotherpass")

    # Min password length 8 enforced.
    with pytest.raises(ValueError, match="at least 8"):
        users.create_user("bob", "short77")

    # Invalid usernames and reserved 'local' rejected.
    for bad in ("", "   ", "../evil", "a/b", "local"):
        with pytest.raises(ValueError):
            users.create_user(bad, "validpass123")


def test_authenticate_and_disabled_user():
    alice = users.create_user("alice", "s3cr3tpass")
    assert users.authenticate("alice", "s3cr3tpass")["id"] == alice["id"]
    assert users.authenticate("alice", "wrongpass") is None
    assert users.authenticate("nobody", "s3cr3tpass") is None

    assert users.set_user_disabled(alice["id"], True) is True
    assert users.authenticate("alice", "s3cr3tpass") is None


def test_token_issue_resolve_revoke_and_disabled(isolated_users_db):
    alice = users.create_user("alice", "s3cr3tpass")
    token = users.issue_token(alice["id"], label="cli")
    assert token.startswith("sc_")

    resolved = users.resolve_token(token)
    assert resolved is not None
    assert resolved["id"] == alice["id"]
    assert resolved["username"] == "alice"

    # Stored as SHA-256 hash, never plaintext, and last_used_at is populated.
    with sqlite3.connect(isolated_users_db) as conn:
        row = conn.execute(
            "SELECT token_hash, last_used_at FROM api_tokens WHERE user_id = ?",
            (alice["id"],),
        ).fetchone()
    assert row is not None
    assert row[0] != token
    assert len(row[0]) == 64
    assert row[1] is not None

    # Disabled user's token stops resolving and cannot mint new ones.
    users.set_user_disabled(alice["id"], True)
    assert users.resolve_token(token) is None
    with pytest.raises(ValueError):
        users.issue_token(alice["id"])

    # Re-enable and revoke explicitly.
    users.set_user_disabled(alice["id"], False)
    assert users.resolve_token(token) is not None
    assert users.revoke_token(token) is True
    assert users.resolve_token(token) is None
    assert users.revoke_token(token) is False


def test_resolve_token_sets_null_last_used_at(isolated_users_db):
    alice = users.create_user("alice", "s3cr3tpass")
    token = users.issue_token(alice["id"], label="cli")

    with sqlite3.connect(isolated_users_db) as conn:
        before = conn.execute(
            "SELECT last_used_at FROM api_tokens WHERE user_id = ?",
            (alice["id"],),
        ).fetchone()[0]
    assert before is None

    assert users.resolve_token(token)["id"] == alice["id"]

    with sqlite3.connect(isolated_users_db) as conn:
        after = conn.execute(
            "SELECT last_used_at FROM api_tokens WHERE user_id = ?",
            (alice["id"],),
        ).fetchone()[0]
    assert after is not None


def test_resolve_token_throttles_last_used_at_write(isolated_users_db):
    alice = users.create_user("alice", "s3cr3tpass")
    token = users.issue_token(alice["id"], label="cli")
    users.resolve_token(token)

    with sqlite3.connect(isolated_users_db) as conn:
        first = conn.execute(
            "SELECT last_used_at FROM api_tokens WHERE user_id = ?",
            (alice["id"],),
        ).fetchone()[0]

    # A second call inside the window leaves the timestamp untouched and
    # performs no write on the shared connection.
    conn = users._get_conn()
    changes_before = conn.total_changes
    assert users.resolve_token(token) is not None
    assert conn.total_changes == changes_before
    assert conn.in_transaction is False
    with sqlite3.connect(isolated_users_db) as fresh:
        second = fresh.execute(
            "SELECT last_used_at FROM api_tokens WHERE user_id = ?",
            (alice["id"],),
        ).fetchone()[0]
    assert second == first

    # Backdate past the window: the next resolve refreshes it again.
    stale = "2020-01-01T00:00:00+00:00"
    with sqlite3.connect(isolated_users_db) as fresh:
        fresh.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE user_id = ?",
            (stale, alice["id"]),
        )
        fresh.commit()
    assert users.resolve_token(token) is not None
    assert conn.total_changes > changes_before
    with sqlite3.connect(isolated_users_db) as fresh:
        third = fresh.execute(
            "SELECT last_used_at FROM api_tokens WHERE user_id = ?",
            (alice["id"],),
        ).fetchone()[0]
    assert third != stale
    assert third > stale


def test_ensure_local_user_idempotent_and_unusable_password():
    u1 = users.ensure_local_user()
    u2 = users.ensure_local_user()
    assert u1["id"] == "local"
    assert u1["username"] == "local"
    assert u1["disabled"] is False
    assert u2["id"] == u1["id"]
    assert users.authenticate("local", "") is None
    assert users.authenticate("local", "local") is None


def test_get_list_and_delete_user_cascades_tokens():
    users.ensure_local_user()
    alice = users.create_user("alice", "password123")
    bob = users.create_user("bob", "password456")
    tok_a = users.issue_token(alice["id"])
    tok_b = users.issue_token(bob["id"])

    assert users.get_user(alice["id"])["username"] == "alice"
    assert {u["username"] for u in users.list_users()} == {"local", "alice", "bob"}

    assert users.delete_user(alice["id"]) is True
    assert users.delete_user(alice["id"]) is False
    assert users.get_user(alice["id"]) is None
    assert users.resolve_token(tok_a) is None
    assert users.resolve_token(tok_b)["id"] == bob["id"]
