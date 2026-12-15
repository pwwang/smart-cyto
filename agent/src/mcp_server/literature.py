"""Literature evidence and session-context tools for the main agent.

MCP-hosted: every file lives under the session's working directory, never on
the agent host. ``get_insight_context`` summarises the session's own
artifacts *without interpreting them* (raw group labels are reported as-is);
``search_literature`` queries Europe PMC and persists a search artifact;
``write_literature_synthesis`` validates proposed next analyses against the
persisted search and writes the synthesis artifact.

Registered from ``main`` only — the main server owns the literature tools.
"""

from __future__ import annotations

import asyncio
import csv
import itertools
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

from src.mcp_server import utils

EUROPE_PMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
MAX_QUERIES = 5
MAX_QUERY_CHARS = 300
DEFAULT_PAGE_SIZE = 5
EVIDENCE_SCOPE = "External evidence only; not dataset validation."

# The agents a synthesis proposal may hand work to.
ALLOWED_AGENTS = {
    "differential_agent",
    "mutate_agent",
    "clustering_agent",
    "celltype_annotation",
    "preprocessing_agent",
}

PROPOSAL_KEYS = {
    "question",
    "rationale",
    "agent",
    "request",
    "requires_user_confirmation",
}

# samples.tsv columns written by discovery; everything else is metadata.
BASE_SAMPLE_COLUMNS = {"Sample", "RNAData", "Format"}

# Read budget — the context is a summary, never the files.
MAX_CONTEXT_ROWS = 100
MAX_LABEL_COUNTS = 50


# ---------------------------------------------------------------------------
# Insight context
# ---------------------------------------------------------------------------


def _read_csv(path: Path, delimiter: str = ",") -> list[dict]:
    with path.open(newline="") as f:
        return [
            dict(row)
            for row in itertools.islice(
                csv.DictReader(f, delimiter=delimiter), MAX_CONTEXT_ROWS
            )
        ]


def _count_labels(labels) -> list[dict]:
    counts: dict[str, int] = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    return [
        {"label": label, "count": n}
        for label, n in counts.items()
    ][:MAX_LABEL_COUNTS]


def _csv_dir(directory: Path) -> list[tuple[str, list[dict]]]:
    if not directory.is_dir():
        return []
    return [
        (f"{directory.name}/{path.name}", _read_csv(path))
        for path in sorted(directory.glob("*.csv"))
    ]


async def get_insight_context(session_id: str = "") -> dict:
    """Summarise the session's own analysis artifacts for literature work.

    Reports raw labels exactly as stored — never interprets them (no
    control/treatment inference from group names).

    Args:
        session_id: Session ID provided in your task description.

    Returns:
        ``status`` and a bounded ``content`` with one section per artifact
        (``sidecar``, ``sample_table``, ``cell_types``, ``markers``,
        ``differential_expression``, ``enrichment``), each carrying its
        ``source``, plus ``available_artifacts`` (relative paths).
    """
    root = await utils.workdir(session_id)
    content: dict = {}
    available: list[str] = []

    sidecar_path = utils.active_sidecar_path(root)
    if sidecar_path.exists():
        sidecar = json.loads(sidecar_path.read_text())
        content["sidecar"] = {
            "available": True,
            "source": sidecar_path.name,
            **sidecar,
        }
        available.append(sidecar_path.name)
    else:
        content["sidecar"] = {
            "available": False,
            "source": sidecar_path.name,
        }

    samples_path = root / "samples.tsv"
    if samples_path.exists():
        rows = _read_csv(samples_path, delimiter="\t")
        columns = list(rows[0].keys()) if rows else []
        content["sample_table"] = {
            "source": samples_path.name,
            "sample_count": len(rows),
            "columns": columns,
            "group_columns": [
                {
                    "name": column,
                    "label_counts": _count_labels(row[column] for row in rows),
                }
                for column in columns
                if column not in BASE_SAMPLE_COLUMNS
            ],
        }
        available.append(samples_path.name)

    cell_types_path = root / "cell_types.json"
    if cell_types_path.exists():
        cell_types = json.loads(cell_types_path.read_text())
        content["cell_types"] = {
            "source": cell_types_path.name,
            "tissue": cell_types.get("tissue"),
            "label_counts": _count_labels(
                cell_types.get("assignments", {}).values()
            ),
        }
        available.append(cell_types_path.name)

    markers_path = root / "cluster_markers.csv"
    if markers_path.exists():
        rows = _read_csv(markers_path)
        content["markers"] = {
            "source": markers_path.name,
            "fields": list(rows[0].keys()) if rows else [],
            "rows": rows,
        }
        available.append(markers_path.name)

    de_files = _csv_dir(root / "differential-output")
    if de_files:
        rels = [rel for rel, _ in de_files]
        content["differential_expression"] = {
            "source": rels[0] if len(rels) == 1 else "differential-output/*.csv",
            "rows": [row for _, rows in de_files for row in rows],
        }
        available.extend(rels)

    enrichment_files = _csv_dir(root / "enrichment-output")
    if enrichment_files:
        content["enrichment"] = {
            "files": [
                {"source": rel, "rows": rows} for rel, rows in enrichment_files
            ]
        }
        available.extend(rel for rel, _ in enrichment_files)

    content["available_artifacts"] = available
    return {"status": "success", "content": content}


# ---------------------------------------------------------------------------
# Literature search (Europe PMC)
# ---------------------------------------------------------------------------


def _normalize_record(hit: dict) -> dict:
    title = str(hit.get("title") or "").strip()
    doi = str(hit.get("doi") or "").strip()
    pmid = str(hit.get("pmid") or "").strip()
    record = {
        "title": title,
        "authors": str(hit.get("authorString") or ""),
        "year": str(hit.get("pubYear") or ""),
        "journal": str(hit.get("journalTitle") or ""),
        "abstract_snippet": str(hit.get("abstractText") or ""),
        "doi": doi,
        "pmid": pmid,
        "pmcid": str(hit.get("pmcid") or ""),
        "source_url": "",
    }
    if doi:
        record["source_url"] = f"https://doi.org/{doi}"
    elif pmid:
        record["source_url"] = f"https://europepmc.org/article/MED/{pmid}"
    elif hit.get("id") and hit.get("source"):
        record["source_url"] = (
            f"https://europepmc.org/article/{hit['source']}/{hit['id']}"
        )
    else:
        record["source_url"] = f"https://europepmc.org/search?query={title}"
    return record


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.casefold())


def _is_duplicate(
    record: dict,
    seen_dois: set[str],
    seen_pmids: set[str],
    seen_titles: set[str],
) -> bool:
    doi = str(record.get("doi") or "").casefold()
    pmid = str(record.get("pmid") or "")
    title = _normalize_title(str(record.get("title") or ""))
    if doi and doi in seen_dois:
        return True
    if pmid and pmid in seen_pmids:
        return True
    if title and title in seen_titles:
        return True
    if doi:
        seen_dois.add(doi)
    if pmid:
        seen_pmids.add(pmid)
    if title:
        seen_titles.add(title)
    return False


async def _atomic_write(path: Path, data: dict) -> None:
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    await asyncio.to_thread(tmp.write_text, json.dumps(data))
    await asyncio.to_thread(os.replace, tmp, path)


async def search_literature(
    queries: list[str],
    max_results_per_query: int = DEFAULT_PAGE_SIZE,
    session_id: str = "",
) -> dict:
    """Search Europe PMC and persist the deduplicated results.

    Args:
        queries: 1-5 search strings, each at most 300 characters.
        max_results_per_query: Hits per query, clamped to 1-10.
        session_id: Session ID provided in your task description.

    Returns:
        ``status`` and ``content`` with ``queries``, ``evidence_scope``,
        ``records`` (normalized, deduplicated) and per-query ``errors``; the
        artifact is persisted to the session's ``literature/`` directory,
        accumulating ``records`` and ``queries`` across calls in the session
        (``errors`` are from this call only).
    """
    if not queries or len(queries) > MAX_QUERIES:
        return {
            "status": "error",
            "message": f"Provide 1-{MAX_QUERIES} non-empty queries.",
        }
    for query in queries:
        if not isinstance(query, str) or not query.strip():
            return {"status": "error", "message": "Queries must be non-empty strings."}
        if len(query) > MAX_QUERY_CHARS:
            return {
                "status": "error",
                "message": f"Each query must be at most {MAX_QUERY_CHARS} characters.",
            }

    page_size = min(max(int(max_results_per_query), 1), 10)

    records: list[dict] = []
    errors: list[dict] = []
    seen_dois: set[str] = set()
    seen_pmids: set[str] = set()
    seen_titles: set[str] = set()

    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
        for query in queries:
            try:
                response = await client.get(
                    EUROPE_PMC_SEARCH,
                    params={
                        "query": query,
                        "format": "json",
                        "resultType": "core",
                        "pageSize": str(page_size),
                    },
                )
                response.raise_for_status()
                hits = response.json().get("resultList", {}).get("result", []) or []
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(
                    {"query": query, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            for hit in hits:
                record = _normalize_record(hit)
                if _is_duplicate(record, seen_dois, seen_pmids, seen_titles):
                    continue
                records.append(record)

    search_path = (
        (await utils.workdir(session_id)) / "literature" / "literature_search.json"
    )
    previous: dict = {}
    try:
        loaded = json.loads(await asyncio.to_thread(search_path.read_text))
        if isinstance(loaded, dict):
            previous = loaded
    except (OSError, ValueError):
        pass
    previous_records = previous.get("records")
    previous_queries = previous.get("queries")
    if not isinstance(previous_records, list):
        previous_records = []
    if not isinstance(previous_queries, list):
        previous_queries = []

    seen_dois: set[str] = set()
    seen_pmids: set[str] = set()
    seen_titles: set[str] = set()
    merged_records: list[dict] = []
    for record in [*previous_records, *records]:
        if not isinstance(record, dict):
            continue
        if _is_duplicate(record, seen_dois, seen_pmids, seen_titles):
            continue
        merged_records.append(record)
    merged_queries = list(dict.fromkeys(
        [q for q in previous_queries if isinstance(q, str)] + list(queries)
    ))

    content = {
        "queries": merged_queries,
        "evidence_scope": EVIDENCE_SCOPE,
        "records": merged_records,
        "errors": errors,
    }
    await _atomic_write(
        search_path,
        {
            "schema_version": 1,
            "searched_at": datetime.now(timezone.utc).isoformat(),
            "source": "Europe PMC",
            **content,
        },
    )
    return {"status": "success", "content": content}


# ---------------------------------------------------------------------------
# Synthesis
# ---------------------------------------------------------------------------


async def write_literature_synthesis(
    queries: list[str],
    sources: list[str],
    dataset_findings: list[str],
    analysis_proposals: list[dict],
    limitations: list[str],
    session_id: str = "",
) -> dict:
    """Persist a validated synthesis of literature and dataset findings.

    Args:
        queries: The queries the search was run with.
        sources: ``source_url`` values from the persisted search records.
        dataset_findings: Free-text findings about the dataset.
        analysis_proposals: Proposed next analyses; each needs ``question``,
            ``rationale``, ``agent``, ``request`` and
            ``requires_user_confirmation``; ``agent`` must be one of the
            registered subagents.
        limitations: Known limitations of the synthesis.
        session_id: Session ID provided in your task description.

    Returns:
        ``status`` and ``content`` with ``source_count``,
        ``analysis_proposals`` and a ``synthesis_url`` (``/resource/`` path);
        on any validation failure ``status`` is ``error`` and nothing is
        written.
    """
    root = await utils.workdir(session_id)
    search_path = root / "literature" / "literature_search.json"
    if not search_path.exists():
        return {
            "status": "error",
            "message": "No literature search artifact; run search_literature first.",
        }
    searched = json.loads(search_path.read_text())
    known_sources = {
        str(record.get("source_url")) for record in searched.get("records", [])
    }
    unknown = [source for source in sources if source not in known_sources]
    if unknown:
        return {
            "status": "error",
            "message": f"Source not in the persisted search: {unknown[0]}",
        }
    for proposal in analysis_proposals:
        if not isinstance(proposal, dict) or not PROPOSAL_KEYS.issubset(proposal):
            return {
                "status": "error",
                "message": (
                    "Each proposal needs question, rationale, agent, request "
                    "and requires_user_confirmation."
                ),
            }
        if proposal.get("agent") not in ALLOWED_AGENTS:
            return {
                "status": "error",
                "message": f"Unknown agent: {proposal.get('agent')}",
            }

    path = root / "literature" / "literature_synthesis.json"
    await _atomic_write(
        path,
        {
            "schema_version": 1,
            "synthesized_at": datetime.now(timezone.utc).isoformat(),
            "queries": list(queries),
            "sources": list(sources),
            "dataset_findings": list(dataset_findings),
            "analysis_proposals": analysis_proposals,
            "limitations": list(limitations),
        },
    )
    return {
        "status": "success",
        "content": {
            "source_count": len(sources),
            "analysis_proposals": analysis_proposals,
            "synthesis_url": "/resource/" + str(path).lstrip("/"),
        },
    }


def register(mcp: FastMCP) -> None:
    """Register the literature tools on ``mcp``."""
    mcp.tool()(get_insight_context)
    mcp.tool()(search_literature)
    mcp.tool()(write_literature_synthesis)
