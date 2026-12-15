"""Per-user memory: path, loader, and the MCP tools that write it."""

import pytest

from src.mcp_server import utils
from src import user_memory


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


def test_memory_path_is_beside_the_sessions_of_each_user(root):
    assert user_memory.memory_path("local") == root / ".smart-cyto" / "MEMORY.md"
    assert user_memory.memory_path("alice") == (
        root / "users" / "alice" / ".smart-cyto" / "MEMORY.md"
    )


def test_middleware_loads_only_the_callers_file(root):
    from deepagents.backends.filesystem import FilesystemBackend

    alice = user_memory.memory_path("alice")
    alice.parent.mkdir(parents=True)
    alice.write_text("- alice prefers Wilcoxon\n")
    bob = user_memory.memory_path("bob")
    bob.parent.mkdir(parents=True)
    bob.write_text("- bob prefers MAST\n")

    mw = user_memory.UserMemoryMiddleware(backend=FilesystemBackend(root_dir="/"))
    got_alice = mw.before_agent({}, None, {"configurable": {"user_id": "alice"}})
    got_bob = mw.before_agent({}, None, {"configurable": {"user_id": "bob"}})

    assert got_alice["memory_contents"] == {user_memory.MEMORY_KEY: "- alice prefers Wilcoxon\n"}
    assert got_bob["memory_contents"] == {user_memory.MEMORY_KEY: "- bob prefers MAST\n"}


def test_missing_file_loads_nothing(root):
    from deepagents.backends.filesystem import FilesystemBackend

    mw = user_memory.UserMemoryMiddleware(backend=FilesystemBackend(root_dir="/"))
    got = mw.before_agent({}, None, {"configurable": {"user_id": "alice"}})
    assert got["memory_contents"] == {}


def test_the_loaded_text_reaches_the_system_prompt(root):
    from deepagents.backends.filesystem import FilesystemBackend

    p = user_memory.memory_path("alice")
    p.parent.mkdir(parents=True)
    p.write_text("- the 350921 study is the reference run\n")
    mw = user_memory.UserMemoryMiddleware(backend=FilesystemBackend(root_dir="/"))
    contents = mw.before_agent({}, None, {"configurable": {"user_id": "alice"}})["memory_contents"]
    text = mw._format_agent_memory(contents)
    assert "the 350921 study is the reference run" in text
    assert "<agent_memory>" in text


def _runtime(uid="alice"):
    from types import SimpleNamespace

    return SimpleNamespace(config={"configurable": {"user_id": uid}})


def test_read_memory_tool_reads_the_callers_file(root):
    p = user_memory.memory_path("alice")
    p.parent.mkdir(parents=True)
    p.write_text("- alice prefers Wilcoxon\n")

    assert "alice prefers Wilcoxon" in user_memory.read_memory.func(_runtime("alice"))
    assert "No memory" in user_memory.read_memory.func(_runtime("bob"))


def test_edit_memory_tool_changes_only_the_callers_file(root):
    p = user_memory.memory_path("alice")
    p.parent.mkdir(parents=True)
    p.write_text("# Memory\n\n- old\n")
    bob = user_memory.memory_path("bob")
    bob.parent.mkdir(parents=True)
    bob.write_text("- bob entry\n")

    out = user_memory.edit_memory.func("- old", "- new", _runtime("alice"))

    assert "1 replacement" in out
    assert "- new" in p.read_text() and "- old" not in p.read_text()
    assert bob.read_text() == "- bob entry\n"


def test_edit_memory_reports_a_missing_old_string(root):
    p = user_memory.memory_path("alice")
    p.parent.mkdir(parents=True)
    p.write_text("- one\n")
    out = user_memory.edit_memory.func("- nope", "- x", _runtime("alice"))
    assert "not found" in out.lower()
    assert p.read_text() == "- one\n"


def test_write_memory_replaces_the_file(root):
    out = user_memory.write_memory.func("# Memory\n\n- only\n", _runtime("alice"))
    assert "success" in out.lower() or "written" in out.lower()
    assert user_memory.memory_path("alice").read_text() == "# Memory\n\n- only\n"


def test_the_tools_expose_no_runtime_argument():
    for name in ("read_memory", "edit_memory", "write_memory"):
        tool = getattr(user_memory, name)
        assert "runtime" not in tool.args


def test_the_prompt_names_the_local_tools(root):
    for name in ("read_memory", "edit_memory", "write_memory"):
        assert name in user_memory.MEMORY_SYSTEM_PROMPT
