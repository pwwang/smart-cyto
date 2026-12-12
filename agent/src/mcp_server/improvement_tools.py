"""MCP tools for reviewing and approving per-user improvement proposals."""

from __future__ import annotations

import shutil
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from src.mcp_server import identity


def _user(session_id: str) -> str:
    return identity.effective_user(session_id) if session_id else identity.current_user()


def register(mcp: FastMCP) -> None:
    from src.improvements import detect, journal, paths, proposals

    @mcp.tool()
    def list_improvements(status: str = "proposed", session_id: str = "") -> dict:
        """List improvement proposals for the current account.

        Args:
            status: ``proposed``, ``approved``, ``rejected``, or ``all``.
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        rows = proposals.list_for(uid, None if status == "all" else status)
        return {"status": "success", "proposals": rows}

    @mcp.tool()
    def get_improvement(proposal_id: str, session_id: str = "") -> dict:
        """Read one proposal and the text of its artifacts.

        Args:
            proposal_id: The ``id`` from ``list_improvements``.
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        row = proposals.get(uid, proposal_id)
        if row is None:
            return {"status": "error", "content": "No such proposal for this account."}
        directory = Path(row["artifact_dir"])
        files = {
            p.name: p.read_text(errors="replace")
            for p in sorted(directory.glob("*"))
            if p.is_file()
        } if directory.is_dir() else {}
        return {"status": "success", "proposal": row, "files": files}

    @mcp.tool()
    def approve_improvement(proposal_id: str, session_id: str = "") -> dict:
        """Approve a proposal. R functions are installed into the account's library.

        The orchestrator may approve its own proposals: the decision is recorded
        with the account id and a timestamp, and the artifacts stay beside it.

        Args:
            proposal_id: The ``id`` from ``list_improvements``.
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        row = proposals.get(uid, proposal_id)
        if row is None:
            return {"status": "error", "content": "No such proposal for this account."}
        installed = []
        if row["kind"] == "function":
            source = Path(row["artifact_dir"]) / "candidate.R"
            doc = Path(row["artifact_dir"]) / "candidate.md"
            if not source.exists():
                return {"status": "error", "content": "candidate.R is missing."}
            target = paths.r_lib_dir(uid) / f"{row['key']}.R"
            shutil.copyfile(source, target)
            installed.append(str(target))
            if doc.exists():
                catalog = paths.catalog_dir(uid) / f"{row['key']}.md"
                shutil.copyfile(doc, catalog)
                installed.append(str(catalog))
        updated = proposals.set_status(uid, proposal_id, "approved", actor=uid)
        return {"status": "success", "proposal": updated, "installed": installed}

    @mcp.tool()
    def scan_improvements(session_id: str = "") -> dict:
        """Run the detectors now and return any new proposals.

        Args:
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        created = (
            detect.detect_function_candidates(uid)
            + detect.detect_guidance_candidates(uid)
            + detect.detect_skill_candidates(uid)
        )
        journal.archive(uid)
        return {"status": "success", "created": created}

    @mcp.tool()
    def list_user_r_functions(session_id: str = "") -> dict:
        """List the R functions this account has approved.

        Args:
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        docs = sorted(paths.catalog_dir(uid).glob("*.md"))
        return {
            "status": "success",
            "functions": [
                {"name": p.stem, "doc": p.read_text(errors="replace")} for p in docs
            ],
        }

    @mcp.tool()
    def get_r_guidance(function_name: str = "", session_id: str = "") -> dict:
        """Return recorded guidance for an R function, if any.

        Args:
            function_name: Function name, e.g. ``FindClusters``.
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        prefix = "".join(
            c if c.isalnum() else "-" for c in function_name.lower()
        )
        rows = [
            p
            for p in proposals.list_for(uid, "approved") + proposals.list_for(uid, "proposed")
            if p["kind"] == "guidance" and p["key"].startswith(prefix + "__")
        ]
        docs = []
        for row in rows:
            path = Path(row["artifact_dir"]) / "guidance.md"
            if path.exists():
                docs.append({"key": row["key"], "doc": path.read_text(errors="replace")})
        return {"status": "success", "function": function_name, "guidance": docs}

    @mcp.tool()
    def list_skills(session_id: str = "") -> dict:
        """List approved and proposed skills for this account.

        Args:
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        rows = [
            r for r in proposals.list_for(uid)
            if r["kind"] == "skill"
        ]
        return {"status": "success", "skills": rows}

    @mcp.tool()
    def get_skill(name: str = "", session_id: str = "") -> dict:
        """Return one skill's Markdown.

        Args:
            name: The skill key from ``list_skills``.
            session_id: Session ID provided in your task description.
        """
        uid = _user(session_id)
        row = next(
            (r for r in proposals.list_for(uid, "approved") if r["kind"] == "skill" and r["key"] == name),
            None,
        ) or next(
            (r for r in proposals.list_for(uid, "proposed") if r["kind"] == "skill" and r["key"] == name),
            None,
        )
        if row is None:
            return {"status": "error", "content": "No such skill for this account."}
        path = Path(row["artifact_dir"]) / "SKILL.md"
        if not path.exists():
            return {"status": "error", "content": "SKILL.md is missing."}
        return {"status": "success", "skill": row, "doc": path.read_text(errors="replace")}


def guidance_for(user_id: str, function_name: str) -> str:
    """The first paragraph of recorded guidance for ``function_name``, or ''."""
    from pathlib import Path
    from src.improvements import proposals

    prefix = "".join(c if c.isalnum() else "-" for c in function_name.lower()) + "__"
    for row in proposals.list_for(user_id) + proposals.list_for(user_id, "approved"):
        if row["kind"] == "guidance" and row["key"].startswith(prefix):
            path = Path(row["artifact_dir"]) / "guidance.md"
            if path.exists():
                return path.read_text(errors="replace")
    return ""
