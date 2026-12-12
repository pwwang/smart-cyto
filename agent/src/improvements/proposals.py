"""Proposal records: one row per (user, kind, key), never overwritten."""

from __future__ import annotations

import json
import uuid

from src.improvements import journal


def create(user_id: str, kind: str, key: str, reason: dict, artifact_dir: str) -> dict:
    """Insert, or return the existing row for this (user, kind, key)."""
    conn = journal.connect(user_id)
    try:
        existing = conn.execute(
            "SELECT * FROM proposals WHERE user_id=? AND kind=? AND key=?",
            (user_id, kind, key),
        ).fetchone()
        if existing is not None:
            return dict(existing)
        pid = uuid.uuid4().hex
        ts = journal.now()
        conn.execute(
            "INSERT INTO proposals (id, user_id, kind, key, status, reason_json,"
            " artifact_dir, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (pid, user_id, kind, key, "proposed", json.dumps(reason, sort_keys=True), artifact_dir, ts, ts),
        )
        conn.commit()
        return dict(
            conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        )
    finally:
        conn.close()


def list_for(user_id: str, status: str | None = None) -> list[dict]:
    query = "SELECT * FROM proposals WHERE user_id=?"
    params: list[object] = [user_id]
    if status:
        query += " AND status=?"
        params.append(status)
    query += " ORDER BY created_at DESC"
    conn = journal.connect(user_id)
    try:
        return [dict(r) for r in conn.execute(query, params).fetchall()]
    finally:
        conn.close()


def get(user_id: str, proposal_id: str) -> dict | None:
    conn = journal.connect(user_id)
    try:
        row = conn.execute(
            "SELECT * FROM proposals WHERE user_id=? AND id=?", (user_id, proposal_id)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def exists(user_id: str, kind: str, key: str) -> bool:
    conn = journal.connect(user_id)
    try:
        return conn.execute(
            "SELECT 1 FROM proposals WHERE user_id=? AND kind=? AND key=?",
            (user_id, kind, key),
        ).fetchone() is not None
    finally:
        conn.close()


def set_status(
    user_id: str, proposal_id: str, status: str, actor: str = ""
) -> dict | None:
    conn = journal.connect(user_id)
    try:
        decided = status in {"approved", "rejected"}
        cur = conn.execute(
            "UPDATE proposals SET status=?, decided_by=?, decided_at=?, updated_at=?"
            " WHERE user_id=? AND id=?",
            (
                status,
                (actor or user_id) if decided else "",
                journal.now() if decided else "",
                journal.now(),
                user_id,
                proposal_id,
            ),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        return dict(
            conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        )
    finally:
        conn.close()
