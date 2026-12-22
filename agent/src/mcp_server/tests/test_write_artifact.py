"""Tests for the explicit session-contained write_artifact MCP tool (P2)."""

import ast
import asyncio
import hashlib
import os
import uuid
from pathlib import Path

import pytest

from src.mcp_server import artifacts, main, utils
from src.mcp_server.utils import workdir

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("rel_path", "content"),
    [
        ("summary.csv", "celltype,count\nT,10\nB,5\n"),
        ("table.tsv", "gene\tlog2FC\nCD3D\t2.1\n"),
        ("meta.json", '{"status": "ok", "n": 3}\n'),
        ("notes.txt", "plain text with unicode: \u03b1-\u03b2 \U0001f9ec\n"),
        ("report_notes.md", "# Notes\n\n- item 1\n"),
        ("nested/sub/UPPER.CSV", "a,b\n1,2\n"),
    ],
)
async def test_write_artifact_supported_extensions(session_id, rel_path, content):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path=rel_path,
        content=content,
    )

    expected_bytes = content.encode("utf-8")
    expected_sha = hashlib.sha256(expected_bytes).hexdigest()
    wdir = await workdir(session_id)
    written = wdir / "artifacts" / rel_path

    assert result["status"] == "success"
    assert result["path"] == f"artifacts/{rel_path}"
    assert result["bytes"] == len(expected_bytes)
    assert result["sha256"] == expected_sha
    assert result["overwritten"] is False
    assert result["object_modified"] is False
    assert written.read_bytes() == expected_bytes
    assert list(written.parent.glob("*.tmp")) == []


@pytest.mark.parametrize(
    "subdir",
    [
        "artifacts",
        "notes",
        "tables",
        "differential-output",
        "pseudobulk-output",
        "composition-output",
        "run_1-out",
    ],
)
async def test_write_artifact_allows_safe_subdirs(session_id, subdir):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path="out.txt",
        content="ok\n",
        subdir=subdir,
    )

    assert result["status"] == "success"
    assert result["path"] == f"{subdir}/out.txt"
    assert result["object_modified"] is False
    wdir = await workdir(session_id)
    assert (wdir / subdir / "out.txt").read_text(encoding="utf-8") == "ok\n"


async def test_write_artifact_overwrite_semantics(session_id):
    first = await main.write_artifact(
        session_id=session_id,
        rel_path="summary.csv",
        content="a,b\n1,2\n",
    )
    assert first["status"] == "success"
    assert first["overwritten"] is False

    refused = await main.write_artifact(
        session_id=session_id,
        rel_path="summary.csv",
        content="a,b\n9,9\n",
    )
    assert refused["status"] == "error"
    assert refused["object_modified"] is False
    wdir = await workdir(session_id)
    target = wdir / "artifacts" / "summary.csv"
    assert target.read_text(encoding="utf-8") == "a,b\n1,2\n"

    replaced = await main.write_artifact(
        session_id=session_id,
        rel_path="summary.csv",
        content="a,b\n3,4\n",
        overwrite=True,
    )
    expected = b"a,b\n3,4\n"
    assert replaced["status"] == "success"
    assert replaced["overwritten"] is True
    assert replaced["bytes"] == len(expected)
    assert replaced["sha256"] == hashlib.sha256(expected).hexdigest()
    assert replaced["object_modified"] is False
    assert target.read_bytes() == expected


async def test_write_artifact_cleans_temp_file_on_replace_error(session_id, monkeypatch):
    wdir = await workdir(session_id)
    target = wdir / "artifacts" / "keep.txt"
    first = await main.write_artifact(
        session_id=session_id,
        rel_path="keep.txt",
        content="original\n",
    )
    assert first["status"] == "success"

    def _boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(main.os, "replace", _boom)
    failed = await main.write_artifact(
        session_id=session_id,
        rel_path="keep.txt",
        content="replacement\n",
        overwrite=True,
    )

    assert failed["status"] == "error"
    assert failed["object_modified"] is False
    assert target.read_text(encoding="utf-8") == "original\n"
    assert list(target.parent.glob("*.tmp")) == []


@pytest.mark.parametrize(
    "bad_session_id",
    ["", "   "],
)
async def test_write_artifact_rejects_missing_session_id(bad_session_id):
    result = await main.write_artifact(
        session_id=bad_session_id,
        rel_path="ok.txt",
        content="hi",
    )
    assert result["status"] == "error"
    assert result["object_modified"] is False


@pytest.mark.parametrize(
    "bad_rel_path",
    [
        "",
        "   ",
        "/etc/passwd.txt",
        "/tmp/x.csv",
        "C:/temp/x.csv",
        "D:x.csv",
        "c:\\x.csv",
        "~/secret.txt",
        "sub/~/a.txt",
        "../escape.csv",
        "a/../../escape.csv",
        "a/../b.csv",
        "a\\b.csv",
        "..\\escape.csv",
        "a\\..\\b.csv",
        "a\x00.csv",
        "a\n.csv",
        "a\r.csv",
        "sub/",
        ".",
        "..",
        "seurat_object.json",
        "seurat_object_subset.json",
        ".smart-cyto/a.txt",
        "sub/.smart-cyto/a.txt",
    ],
)
async def test_write_artifact_rejects_unsafe_rel_paths(session_id, bad_rel_path):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path=bad_rel_path,
        content="data",
    )
    assert result["status"] == "error", bad_rel_path
    assert result["object_modified"] is False
    wdir = await workdir(session_id)
    assert not (wdir / "artifacts").exists()


@pytest.mark.parametrize(
    "bad_ext_path",
    [
        "script.py",
        "analysis.R",
        "analysis.r",
        "run.sh",
        "report.html",
        "obj.qs2",
        "obj.rds",
        "noext",
        ".csv",
        "summary.csv.py",
        "archive.tar.gz",
    ],
)
async def test_write_artifact_rejects_disallowed_extensions(session_id, bad_ext_path):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path=bad_ext_path,
        content="data",
    )
    assert result["status"] == "error", bad_ext_path
    assert result["object_modified"] is False
    wdir = await workdir(session_id)
    assert not (wdir / "artifacts").exists()


@pytest.mark.parametrize(
    "bad_subdir",
    [
        "",
        "   ",
        ".smart-cyto",
        "seurat_object.qs2",
        "a/b",
        "a\\b",
        "..",
        "../other",
        "_leading_underscore",
        "-leading-dash",
        "artifacts\n",
        "bad dir",
    ],
)
async def test_write_artifact_rejects_invalid_subdirs(session_id, bad_subdir):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path="ok.txt",
        content="data",
        subdir=bad_subdir,
    )
    assert result["status"] == "error", bad_subdir
    assert result["object_modified"] is False


async def test_write_artifact_rejects_oversized_payload(session_id):
    limit = main.MAX_ARTIFACT_BYTES
    ascii_over = "a" * (limit + 1)
    res_ascii = await main.write_artifact(
        session_id=session_id,
        rel_path="big.txt",
        content=ascii_over,
    )
    assert res_ascii["status"] == "error"
    assert res_ascii["object_modified"] is False

    # Fewer characters than limit, but more UTF-8 bytes than limit (2 bytes/char).
    multibyte_over = "\u00e9" * (limit // 2 + 1)
    assert len(multibyte_over) < limit
    res_mb = await main.write_artifact(
        session_id=session_id,
        rel_path="big_utf8.txt",
        content=multibyte_over,
    )
    assert res_mb["status"] == "error"
    assert res_mb["object_modified"] is False

    wdir = await workdir(session_id)
    assert not (wdir / "artifacts").exists()


async def test_write_artifact_accepts_exact_size_limit(session_id):
    limit = main.MAX_ARTIFACT_BYTES
    exact = await main.write_artifact(
        session_id=session_id,
        rel_path="exact.txt",
        content="a" * limit,
    )
    assert exact["status"] == "success"
    assert exact["bytes"] == limit
    assert exact["object_modified"] is False

    over = await main.write_artifact(
        session_id=session_id,
        rel_path="over.txt",
        content="a" * (limit + 1),
    )
    assert over["status"] == "error"
    assert over["object_modified"] is False

    wdir = await workdir(session_id)
    assert (wdir / "artifacts" / "exact.txt").stat().st_size == limit
    assert not (wdir / "artifacts" / "over.txt").exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {"session_id": None},
        {"session_id": 123},
        {"rel_path": 123},
        {"subdir": []},
        {"content": None},
        {"overwrite": "yes"},
        {"overwrite": "true"},
    ],
)
async def test_write_artifact_rejects_invalid_arg_types(session_id, overrides):
    args = {
        "session_id": session_id,
        "rel_path": "ok.txt",
        "content": "hi",
        "subdir": "artifacts",
        "overwrite": False,
    }
    args.update(overrides)
    result = await main.write_artifact(**args)  # type: ignore[arg-type]
    assert result["status"] == "error"
    assert result["object_modified"] is False


@pytest.mark.parametrize(
    "bad_session_id",
    [
        "/tmp/x",
        "../x",
        "a/b",
        "a\\b",
        "..",
        ".",
        "bad\x00id",
        "bad\nid",
        "bad\rid",
    ],
)
async def test_write_artifact_rejects_hostile_session_ids(
    tmp_path, monkeypatch, bad_session_id
):
    async def _forbidden(*args, **kwargs):
        raise AssertionError("workdir must not be called for a hostile session id")

    monkeypatch.setattr(main, "workdir", _forbidden)
    improvements = tmp_path / ".smart-cyto" / "improvements"

    def _snapshot():
        return {
            p.relative_to(tmp_path)
            for p in tmp_path.rglob("*")
            if p not in {tmp_path, tmp_path / ".smart-cyto"}
            and not p.is_relative_to(improvements)
        }

    before = _snapshot()

    result = await main.write_artifact(
        session_id=bad_session_id,
        rel_path="ok.txt",
        content="hi",
    )

    assert result["status"] == "error", bad_session_id
    assert result["object_modified"] is False
    assert _snapshot() == before


async def test_write_artifact_accepts_uuid_session_id(tmp_path):
    sid = str(uuid.uuid4())
    result = await main.write_artifact(
        session_id=sid,
        rel_path="ok.txt",
        content="hi\n",
    )
    assert result["status"] == "success"
    assert result["path"] == "artifacts/ok.txt"
    target = tmp_path / ".smart-cyto" / sid / "artifacts" / "ok.txt"
    assert target.read_text(encoding="utf-8") == "hi\n"


@pytest.mark.parametrize(
    "bad_session_id",
    ["/tmp/x", "../x", "a/b", "a\\b", "..", ".", "bad\x00id"],
)
async def test_shared_session_id_guard_rejects_hostile(bad_session_id):
    with pytest.raises(ValueError):
        utils.session_dir(bad_session_id)
    with pytest.raises(artifacts.ArtifactError):
        artifacts.session_directory(bad_session_id)


async def test_write_artifact_rejects_unpaired_surrogate_content(session_id):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path="bad.txt",
        content="\ud800",
    )
    assert result["status"] == "error"
    assert result["object_modified"] is False
    wdir = await workdir(session_id)
    assert not (wdir / "artifacts").exists()


async def test_write_artifact_sets_delivered_file_mode_0644(session_id):
    result = await main.write_artifact(
        session_id=session_id,
        rel_path="mode.txt",
        content="ok\n",
    )
    assert result["status"] == "success"
    wdir = await workdir(session_id)
    target = wdir / "artifacts" / "mode.txt"
    assert (target.stat().st_mode & 0o777) == 0o644


async def test_write_artifact_no_overwrite_is_atomic_against_race(
    session_id, monkeypatch
):
    wdir = await workdir(session_id)
    base = wdir / "artifacts"
    base.mkdir(parents=True)
    target = base / "race.txt"
    real_fdopen = os.fdopen
    created = []

    def _racing_fdopen(fd, *args, **kwargs):
        if not created:
            target.write_text("raced\n", encoding="utf-8")
            created.append(True)
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(main.os, "fdopen", _racing_fdopen)
    result = await main.write_artifact(
        session_id=session_id,
        rel_path="race.txt",
        content="ours\n",
    )

    assert result["status"] == "error"
    assert result["object_modified"] is False
    assert "already exists" in result["content"]
    assert target.read_text(encoding="utf-8") == "raced\n"
    assert list(base.glob("*.tmp")) == []


async def test_write_artifact_overwrite_true_replaces_racing_target(
    session_id, monkeypatch
):
    wdir = await workdir(session_id)
    base = wdir / "artifacts"
    base.mkdir(parents=True)
    target = base / "race.txt"
    real_fdopen = os.fdopen
    created = []

    def _racing_fdopen(fd, *args, **kwargs):
        if not created:
            target.write_text("raced\n", encoding="utf-8")
            created.append(True)
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(main.os, "fdopen", _racing_fdopen)
    result = await main.write_artifact(
        session_id=session_id,
        rel_path="race.txt",
        content="ours\n",
        overwrite=True,
    )

    assert result["status"] == "success"
    assert target.read_text(encoding="utf-8") == "ours\n"
    assert list(base.glob("*.tmp")) == []


async def test_write_artifact_rejects_symlink_subdir(session_id, tmp_path):
    wdir = await workdir(session_id)
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    os.symlink(outside, wdir / "artifacts")

    result = await main.write_artifact(
        session_id=session_id,
        rel_path="escape.txt",
        content="nope",
        overwrite=True,
    )
    assert result["status"] == "error"
    assert result["object_modified"] is False
    assert not (outside / "escape.txt").exists()


async def test_write_artifact_rejects_symlink_inside_session(session_id):
    wdir = await workdir(session_id)
    real_dir = wdir / "notes"
    real_dir.mkdir()
    os.symlink(real_dir, wdir / "artifacts")

    result = await main.write_artifact(
        session_id=session_id,
        rel_path="link.txt",
        content="nope",
    )
    assert result["status"] == "error"
    assert not (real_dir / "link.txt").exists()


async def test_write_artifact_rejects_symlink_parent_and_target(session_id, tmp_path):
    wdir = await workdir(session_id)
    base = wdir / "artifacts"
    base.mkdir()

    outside = tmp_path / "outside_sub"
    outside.mkdir()
    os.symlink(outside, base / "sub")

    res_parent = await main.write_artifact(
        session_id=session_id,
        rel_path="sub/escape.txt",
        content="nope",
        overwrite=True,
    )
    assert res_parent["status"] == "error"
    assert not (outside / "escape.txt").exists()

    outside_file = tmp_path / "victim.txt"
    outside_file.write_text("precious\n", encoding="utf-8")
    os.symlink(outside_file, base / "victim.txt")

    res_target = await main.write_artifact(
        session_id=session_id,
        rel_path="victim.txt",
        content="clobbered\n",
        overwrite=True,
    )
    assert res_target["status"] == "error"
    assert outside_file.read_text(encoding="utf-8") == "precious\n"

    # Broken symlink target must also be refused.
    os.symlink(tmp_path / "missing.txt", base / "broken.txt")
    res_broken = await main.write_artifact(
        session_id=session_id,
        rel_path="broken.txt",
        content="nope",
        overwrite=True,
    )
    assert res_broken["status"] == "error"
    assert not (tmp_path / "missing.txt").exists()


async def test_write_artifact_rejects_directory_target_and_file_subdir(session_id):
    wdir = await workdir(session_id)
    base = wdir / "artifacts"
    (base / "dir.csv").mkdir(parents=True)

    res_dir = await main.write_artifact(
        session_id=session_id,
        rel_path="dir.csv",
        content="nope",
        overwrite=True,
    )
    assert res_dir["status"] == "error"

    file_subdir = wdir / "notes"
    file_subdir.write_text("not a dir\n", encoding="utf-8")
    res_file_sub = await main.write_artifact(
        session_id=session_id,
        rel_path="ok.txt",
        content="nope",
        subdir="notes",
    )
    assert res_file_sub["status"] == "error"


def test_write_artifact_tool_registered_and_wired_into_mutate():
    tools = asyncio.run(main.mcp.list_tools())
    by_name = {t.name: t for t in tools}
    assert "write_artifact" in by_name
    assert set(by_name["write_artifact"].inputSchema["properties"]) == {
        "session_id",
        "rel_path",
        "content",
        "subdir",
        "overwrite",
    }

    mutate_path = Path(__file__).parents[2] / "subagents" / "mutate.py"
    tree = ast.parse(mutate_path.read_text(encoding="utf-8"))
    mutate_tools = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_MUTATE_TOOLS" for t in node.targets
        ):
            mutate_tools = ast.literal_eval(node.value)
            break
    assert mutate_tools is not None
    assert "write_artifact" in mutate_tools
