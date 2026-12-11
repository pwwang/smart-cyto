"""Transaction hygiene in the SQLite user store (src/users.py).

A failed write must roll back. Without it the thread's long-lived connection
keeps an open write transaction and the next writer on another connection
blocks until ``busy_timeout`` and dies with ``database is locked``.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from src import users


@pytest.fixture(autouse=True)
def isolated_users_db(monkeypatch, tmp_path):
    db = tmp_path / "users.db"
    monkeypatch.setenv("SC_USERS_DB", str(db))
    return db


def test_duplicate_create_does_not_poison_the_next_writer(isolated_users_db):
    alice = users.create_user("alice", "s3cr3tpass")
    with pytest.raises(ValueError, match="already exists"):
        users.create_user("alice", "anotherpass")

    # A second connection is what the next request thread would use.
    other = sqlite3.connect(str(isolated_users_db), timeout=0.5)
    try:
        other.execute(
            "INSERT INTO api_tokens (token_hash, user_id, label, created_at, last_used_at) "
            "VALUES (?, ?, ?, ?, NULL)",
            ("hash-1", alice["id"], "from-test", "2026-12-08T00:00:00+00:00"),
        )
        other.commit()
    finally:
        other.close()


def test_successful_create_leaves_no_open_transaction():
    users.create_user("alice", "s3cr3tpass")
    assert users._get_conn().in_transaction is False


def test_issue_token_twice_on_different_connections():
    alice = users.create_user("alice", "s3cr3tpass")
    tokens: list[str] = []
    errors: list[BaseException] = []

    def mint(label: str) -> None:
        try:
            tokens.append(users.issue_token(alice["id"], label))
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=mint, args=(f"label-{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert len(set(tokens)) == 2
