"""Tests for role-aware env loading and MCP compute-mode config helpers."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parents[3]


def _run_config_probe(code: str, env_overrides: dict[str, str | None], cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a clean Python subprocess importing src.config with controlled env."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(AGENT_DIR),
    }
    for k, v in env_overrides.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(cwd or AGENT_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_mcp_server_import_skips_llm_without_model_env(tmp_path):
    """Importing src.config with __MCP_SERVER=1 succeeds without SC_LLM_MODEL."""
    mcp_env = tmp_path / ".mcp.env"
    mcp_env.write_text("SC_MCP_COMPUTE_MODE=local\n")
    proc = _run_config_probe(
        "import json, src.config as c; "
        "print(json.dumps({'model': c.model, 'is_mcp': c.is_mcp_server_process()}))",
        {"__MCP_SERVER": "1", "SC_MCP_ENV_FILE": str(mcp_env)},
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["model"] is None
    assert data["is_mcp"] is True


def test_env_boundary_mcp_server_reads_only_mcp_env(tmp_path):
    """MCP server process loads .mcp.env and never leaks keys from .env."""
    (tmp_path / ".env").write_text(
        "SC_LLM_API_KEY=workstation-secret\n"
        "SC_AGENT_ONLY_KEY=from-dot-env\n"
        "SC_MCP_COMPUTE_MODE=local\n"
    )
    (tmp_path / ".mcp.env").write_text(
        "SC_INTERNAL_TOKEN=hub-secret\n"
        "SC_HUB_ONLY_KEY=from-mcp-env\n"
        "SC_MCP_COMPUTE_MODE=cluster\n"
    )
    proc = _run_config_probe(
        "import json, os, src.config as c; "
        "print(json.dumps({"
        "'hub_key': os.environ.get('SC_HUB_ONLY_KEY'), "
        "'agent_key': os.environ.get('SC_AGENT_ONLY_KEY'), "
        "'llm_key': os.environ.get('SC_LLM_API_KEY'), "
        "'mode': c.mcp_compute_mode(), "
        "'model': c.model"
        "}))",
        {"__MCP_SERVER": "1", "SC_MCP_ENV_FILE": str(tmp_path / ".mcp.env")},
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["hub_key"] == "from-mcp-env"
    assert data["agent_key"] is None
    assert data["llm_key"] is None
    assert data["mode"] == "cluster"
    assert data["model"] is None


def test_env_boundary_agent_reads_only_dot_env(tmp_path):
    """Agent process loads .env and never loads keys from .mcp.env."""
    (tmp_path / ".env").write_text(
        "SC_TESTING=true\n"
        "SC_AGENT_ONLY_KEY=from-dot-env\n"
    )
    (tmp_path / ".mcp.env").write_text(
        "SC_HUB_ONLY_KEY=from-mcp-env\n"
        "SC_INTERNAL_TOKEN=hub-secret\n"
    )
    proc = _run_config_probe(
        "import json, os, src.config as c; "
        "print(json.dumps({"
        "'agent_key': os.environ.get('SC_AGENT_ONLY_KEY'), "
        "'hub_key': os.environ.get('SC_HUB_ONLY_KEY'), "
        "'internal': os.environ.get('SC_INTERNAL_TOKEN'), "
        "'is_mcp': c.is_mcp_server_process()"
        "}))",
        {"SC_ENV_FILE": str(tmp_path / ".env")},
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip())
    assert data["agent_key"] == "from-dot-env"
    assert data["hub_key"] is None
    assert data["internal"] is None
    assert data["is_mcp"] is False


def test_explicit_env_file_overrides_default_repo_root(tmp_path, monkeypatch):
    """SC_ENV_FILE and SC_MCP_ENV_FILE take precedence over repo_root files."""
    import src.config as config

    (tmp_path / ".env").write_text("SC_TEST_PRECEDENCE=default-agent\n")
    (tmp_path / ".mcp.env").write_text("SC_TEST_PRECEDENCE=default-mcp\n")
    override_agent = tmp_path / "custom.env"
    override_agent.write_text("SC_TEST_PRECEDENCE=override-agent\n")
    override_mcp = tmp_path / "custom.mcp.env"
    override_mcp.write_text("SC_TEST_PRECEDENCE=override-mcp\n")

    # Agent override wins over repo_root/.env
    monkeypatch.delenv("__MCP_SERVER", raising=False)
    monkeypatch.delenv("SC_MCP_ENV_FILE", raising=False)
    monkeypatch.delenv("SC_TEST_PRECEDENCE", raising=False)
    monkeypatch.setenv("SC_ENV_FILE", str(override_agent))
    loaded = config.load_role_env(repo_root=tmp_path)
    assert loaded == override_agent
    assert os.environ.get("SC_TEST_PRECEDENCE") == "override-agent"

    # MCP override wins over repo_root/.mcp.env
    monkeypatch.setenv("__MCP_SERVER", "1")
    monkeypatch.delenv("SC_ENV_FILE", raising=False)
    monkeypatch.delenv("SC_TEST_PRECEDENCE", raising=False)
    monkeypatch.setenv("SC_MCP_ENV_FILE", str(override_mcp))
    loaded = config.load_role_env(repo_root=tmp_path)
    assert loaded == override_mcp
    assert os.environ.get("SC_TEST_PRECEDENCE") == "override-mcp"


def test_mcp_compute_mode_validation_and_helpers(monkeypatch):
    """mcp_compute_mode defaults to local, accepts cluster, rejects invalid."""
    import src.config as config

    monkeypatch.delenv("SC_MCP_COMPUTE_MODE", raising=False)
    assert config.mcp_compute_mode() == "local"

    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "CLUSTER")
    assert config.mcp_compute_mode() == "cluster"

    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "invalid")
    with pytest.raises(ValueError, match="SC_MCP_COMPUTE_MODE"):
        config.mcp_compute_mode()

    monkeypatch.delenv("SC_MCP_BIND_HOST", raising=False)
    monkeypatch.delenv("SC_MCP_BIND_PORT", raising=False)
    monkeypatch.delenv("SC_MCP_TOKEN", raising=False)
    monkeypatch.delenv("SC_RSCRIPT", raising=False)
    monkeypatch.delenv("SC_DAEMON_DB_DIR", raising=False)
    monkeypatch.delenv("SC_DAEMON_STOP_AFTER", raising=False)
    monkeypatch.delenv("SC_MAX_DAEMONS", raising=False)
    monkeypatch.delenv("SC_MAX_DAEMONS_PER_USER", raising=False)
    monkeypatch.delenv("SC_HUB_IDLE_MINUTES", raising=False)

    assert config.mcp_bind_host() == ""
    assert config.mcp_bind_port() is None
    assert config.mcp_token() == ""
    assert config.rscript_bin() == "Rscript"
    assert config.daemon_db_dir() == ""
    assert config.daemon_stop_after() is None
    assert config.max_daemons() is None
    assert config.max_daemons_per_user() is None
    assert config.hub_idle_minutes() == 30

    monkeypatch.setenv("SC_MCP_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("SC_MCP_BIND_PORT", "9123")
    monkeypatch.setenv("SC_MCP_TOKEN", "tok-123")
    monkeypatch.setenv("SC_RSCRIPT", "/custom/Rscript")
    monkeypatch.setenv("SC_DAEMON_DB_DIR", "/tmp/dbs")
    monkeypatch.setenv("SC_DAEMON_STOP_AFTER", "120")
    monkeypatch.setenv("SC_MAX_DAEMONS", "8")
    monkeypatch.setenv("SC_MAX_DAEMONS_PER_USER", "2")
    monkeypatch.setenv("SC_HUB_IDLE_MINUTES", "45")

    assert config.mcp_bind_host() == "127.0.0.1"
    assert config.mcp_bind_port() == 9123
    assert config.mcp_token() == "tok-123"
    assert config.rscript_bin() == "/custom/Rscript"
    assert config.daemon_db_dir() == "/tmp/dbs"
    assert config.daemon_stop_after() == 120
    assert config.max_daemons() == 8
    assert config.max_daemons_per_user() == 2
    assert config.hub_idle_minutes() == 45

    monkeypatch.setenv("SC_MCP_BIND_PORT", "not-an-int")
    with pytest.raises(ValueError):
        config.mcp_bind_port()


def test_contradiction_warning_fires_once_for_empty_server_with_cluster_mode(
    tmp_path, monkeypatch, caplog
):
    """Warning fires once when agent has empty SC_MCP_SERVER + cluster mode."""
    import src.config as config

    monkeypatch.delenv("__MCP_SERVER", raising=False)
    monkeypatch.delenv("SC_MCP_ENV_FILE", raising=False)
    monkeypatch.setenv("SC_MCP_SERVER", "")
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "cluster")

    with caplog.at_level(logging.WARNING, logger="src.config"):
        assert config.warn_ignored_compute_mode(reset=True) is True
        assert config.warn_ignored_compute_mode() is False  # fires only once

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "SC_MCP_COMPUTE_MODE" in warnings[0].message
    assert "SC_MCP_SERVER" in warnings[0].message

    # Does NOT fire when SC_MCP_SERVER is set
    caplog.clear()
    monkeypatch.setenv("SC_MCP_SERVER", "http://127.0.0.1:9999")
    with caplog.at_level(logging.WARNING, logger="src.config"):
        assert config.warn_ignored_compute_mode(reset=True) is False
    assert not caplog.records

    # Does NOT fire when mode is local
    caplog.clear()
    monkeypatch.setenv("SC_MCP_SERVER", "")
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "local")
    with caplog.at_level(logging.WARNING, logger="src.config"):
        assert config.warn_ignored_compute_mode(reset=True) is False
    assert not caplog.records

    # Subprocess import proof: fires on import when agent has empty server + cluster mode
    env_file = tmp_path / ".env"
    env_file.write_text("SC_TESTING=true\nSC_MCP_SERVER=\nSC_MCP_COMPUTE_MODE=cluster\n")
    proc = _run_config_probe(
        "import logging; logging.basicConfig(level=logging.WARNING); import src.config",
        {"SC_ENV_FILE": str(env_file)},
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert "SC_MCP_COMPUTE_MODE" in proc.stderr
