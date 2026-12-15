"""Tests for per-account token helpers and the token CLI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from src import users
from src.mcp_server import token_cli

AGENT_DIR = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def isolated_users_db(monkeypatch, tmp_path):
    db = tmp_path / "users.db"
    monkeypatch.setenv("SC_USERS_DB", str(db))
    return db


def test_user_token_helpers():
    alice = users.create_user("alice", "password123")
    bob = users.create_user("bob", "password456")

    assert users.get_user_by_username("alice")["id"] == alice["id"]
    assert users.get_user_by_username("nobody") is None

    t1 = users.issue_token(alice["id"], label="a")
    t2 = users.issue_token(alice["id"], label="b")
    t_bob = users.issue_token(bob["id"])
    assert users.list_user_token_counts() == {alice["id"]: 2, bob["id"]: 1}

    assert users.revoke_user_tokens(alice["id"]) == 2
    assert users.resolve_token(t1) is None
    assert users.resolve_token(t2) is None
    assert users.resolve_token(t_bob)["id"] == bob["id"]
    assert users.list_user_token_counts() == {bob["id"]: 1}
    assert users.revoke_user_tokens(alice["id"]) == 0


def test_issue_create_prints_raw_token_and_list_hides_it(capsys):
    rc = token_cli.main(["issue", "alice", "--create", "--label", "workstation"])
    assert rc == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith("sc_")
    assert "\n" not in out
    assert users.resolve_token(out)["username"] == "alice"

    rc = token_cli.main(["list"])
    assert rc == 0
    listing = capsys.readouterr().out
    assert "alice" in listing
    assert "tokens=1" in listing
    assert out not in listing
    assert "sc_" not in listing


def test_issue_verbose_prints_key_values(capsys):
    rc = token_cli.main(["issue", "bob", "--create", "--verbose"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "user=bob" in out
    assert "token=sc_" in out
    token = out.split("token=", 1)[1].split()[0]
    assert users.resolve_token(token)["username"] == "bob"


def test_issue_unknown_user_without_create_fails(capsys):
    rc = token_cli.main(["issue", "ghost"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "ghost" in err


def test_revoke_revokes_all_tokens_and_missing_user_fails(capsys):
    users.create_user("carol", "password123")
    carol = users.get_user_by_username("carol")
    t1 = users.issue_token(carol["id"])
    t2 = users.issue_token(carol["id"])

    rc = token_cli.main(["revoke", "carol"])
    assert rc == 0
    assert "2" in capsys.readouterr().out
    assert users.resolve_token(t1) is None
    assert users.resolve_token(t2) is None

    rc = token_cli.main(["revoke", "ghost"])
    assert rc == 1
    assert "ghost" in capsys.readouterr().err


def test_mcp_token_wrapper_loads_mcp_env(tmp_path, monkeypatch):
    """`python -m src.mcp_token` sets __MCP_SERVER=1 before loading .mcp.env."""
    env_file = tmp_path / "hub.mcp.env"
    db = tmp_path / "hub-users.db"
    env_file.write_text(f"SC_USERS_DB={db}\n")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(AGENT_DIR),
        "SC_MCP_ENV_FILE": str(env_file),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "src.mcp_token", "issue", "alice", "--create"],
        cwd=str(AGENT_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    token = proc.stdout.strip()
    assert token.startswith("sc_")

    monkeypatch.setenv("SC_USERS_DB", str(db))
    resolved = users.resolve_token(token)
    assert resolved is not None
    assert resolved["username"] == "alice"
