"""Append-only per-user journal of instrumented tool calls, plus proposal rows."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from src.improvements.paths import improvements_dir
from src.improvements.similarity import code_hash, normalise

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  ts TEXT NOT NULL,
  tool TEXT NOT NULL,
  function_name TEXT NOT NULL DEFAULT '',
  args_json TEXT NOT NULL DEFAULT '{}',
  code TEXT NOT NULL DEFAULT '',
  code_norm TEXT NOT NULL DEFAULT '',
  code_hash TEXT NOT NULL DEFAULT '',
  ok INTEGER NOT NULL,
  error_class TEXT NOT NULL DEFAULT '',
  error_text TEXT NOT NULL DEFAULT '',
  duration_ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS calls_user_tool ON calls(user_id, tool, ts);
CREATE INDEX IF NOT EXISTS calls_user_hash ON calls(user_id, code_hash);
CREATE INDEX IF NOT EXISTS calls_user_fn ON calls(user_id, function_name, ok);

CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'proposed',
  decided_by TEXT NOT NULL DEFAULT '',
  decided_at TEXT NOT NULL DEFAULT '',
  reason_json TEXT NOT NULL DEFAULT '{}',
  artifact_dir TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(user_id, kind, key)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db_path(user_id: str) -> Path:
    return improvements_dir(user_id) / "improvements.db"


def connect(user_id: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(user_id), timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(_SCHEMA)
    return conn


def record(
    user_id: str,
    session_id: str,
    tool: str,
    *,
    function_name: str = "",
    args: dict | None = None,
    code: str = "",
    ok: bool = True,
    error_class: str = "",
    error_text: str = "",
    duration_ms: int = 0,
) -> int:
    """Append one call. Never raises into the caller (see ``instrument``)."""
    norm = normalise(code) if code else ""
    conn = connect(user_id)
    try:
        cur = conn.execute(
            "INSERT INTO calls (user_id, session_id, ts, tool, function_name,"
            " args_json, code, code_norm, code_hash, ok, error_class, error_text,"
            " duration_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                user_id,
                session_id,
                now(),
                tool,
                function_name,
                json.dumps(args or {}, sort_keys=True)[:4000],
                code[:4000],
                norm,
                code_hash(norm) if norm else "",
                1 if ok else 0,
                error_class,
                error_text[:2000],
                duration_ms,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def calls(
    user_id: str,
    *,
    tool: str | None = None,
    limit: int = 500,
) -> list[dict]:
    """The newest ``limit`` calls, returned oldest-first."""
    query = "SELECT * FROM calls WHERE user_id=?"
    params: list[object] = [user_id]
    if tool:
        query += " AND tool=?"
        params.append(tool)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    conn = connect(user_id)
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in reversed(rows)]


MAX_CALLS_PER_USER = 20000


def archive(user_id: str) -> int:
    """Move the oldest calls beyond the cap into ``calls-archive.jsonl``.

    Nothing is lost: each row is appended as one JSON object before it is
    deleted from the hot table. Returns the number of archived rows.
    """
    conn = connect(user_id)
    try:
        excess = conn.execute(
            "SELECT COUNT(*) FROM calls WHERE user_id=?", (user_id,)
        ).fetchone()[0] - MAX_CALLS_PER_USER
        if excess <= 0:
            return 0
        rows = conn.execute(
            "SELECT * FROM calls WHERE user_id=? ORDER BY id ASC LIMIT ?",
            (user_id, excess),
        ).fetchall()
        path = db_path(user_id).with_name("calls-archive.jsonl")
        with path.open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(dict(row), sort_keys=True) + "\n")
        conn.executemany(
            "DELETE FROM calls WHERE id=?", [(row["id"],) for row in rows]
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()
