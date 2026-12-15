"""Tests for MCP-hosted literature evidence and session context."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from src.mcp_server.utils import workdir

try:
    from src.mcp_server import literature
except ImportError:
    literature = None


SIDECAR = {
    "stage": "prepared",
    "n_cells": 3,
    "n_features": 42,
    "commands": ["LoadSeuratSamples", "RunPCA"],
    "reductions": ["pca", "umap"],
}


def _assert_literature() -> None:
    assert literature is not None, "src.mcp_server.literature has not been implemented"


def _mock_client(monkeypatch, handler):
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        literature.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )


async def _seed_search(session_id: str, source_url: str) -> Path:
    root = await workdir(session_id)
    directory = root / "literature"
    directory.mkdir()
    (directory / "literature_search.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "searched_at": "2026-10-23T00:00:00+00:00",
                "source": "Europe PMC",
                "queries": ["single-cell test"],
                "records": [{"title": "Known paper", "source_url": source_url}],
                "errors": [],
            }
        )
    )
    return root


@pytest.mark.asyncio
async def test_context_reports_raw_group_labels_without_interpretation(session_id):
    _assert_literature()
    root = await workdir(session_id)
    (root / "seurat_object.json").write_text(json.dumps(SIDECAR))
    (root / "samples.tsv").write_text(
        "Sample\tRNAData\tGroup\n"
        "s1\t/data/s1\tC\n"
        "s2\t/data/s2\tCT\n"
        "s3\t/data/s3\tNC\n"
    )
    (root / "cell_types.json").write_text(
        json.dumps(
            {
                "tissue": "blood",
                "column": "celltype",
                "assignments": {"0": "T cells", "1": "T cells", "2": "B cells"},
            }
        )
    )
    (root / "cluster_markers.csv").write_text(
        "cluster,gene,avg_log2FC\n0,CD3D,2.1\n"
    )
    (root / "differential-output").mkdir()
    (root / "differential-output" / "de.csv").write_text(
        "gene,p_val_adj\nCD3D,0.001\n"
    )
    (root / "enrichment-output").mkdir()
    (root / "enrichment-output" / "enrichment.csv").write_text(
        "term,p_value\nT cell activation,0.01\n"
    )

    result = await literature.get_insight_context(session_id=session_id)

    assert result["status"] == "success"
    context = result["content"]
    assert context["sidecar"] == {
        "available": True,
        "source": "seurat_object.json",
        **SIDECAR,
    }
    assert context["sample_table"]["sample_count"] == 3
    assert context["sample_table"]["columns"] == ["Sample", "RNAData", "Group"]
    group = context["sample_table"]["group_columns"][0]
    assert group["name"] == "Group"
    assert group["label_counts"] == [
        {"label": "C", "count": 1},
        {"label": "CT", "count": 1},
        {"label": "NC", "count": 1},
    ]
    assert "control" not in json.dumps(context).casefold()
    assert context["cell_types"]["label_counts"] == [
        {"label": "T cells", "count": 2},
        {"label": "B cells", "count": 1},
    ]
    assert context["markers"]["fields"] == ["cluster", "gene", "avg_log2FC"]
    assert context["differential_expression"]["rows"][0]["gene"] == "CD3D"
    assert context["enrichment"]["files"][0]["rows"][0]["term"] == "T cell activation"
    assert set(context["available_artifacts"]) == {
        "seurat_object.json",
        "samples.tsv",
        "cell_types.json",
        "cluster_markers.csv",
        "differential-output/de.csv",
        "enrichment-output/enrichment.csv",
    }


@pytest.mark.asyncio
async def test_search_normalizes_deduplicates_and_stays_in_session_workdir(session_id, monkeypatch):
    _assert_literature()
    requests = []

    def handler(request):
        requests.append(request)
        assert request.url.params["format"] == "json"
        assert request.url.params["pageSize"] == "10"
        return httpx.Response(
            200,
            json={
                "resultList": {
                    "result": [
                        {
                            "title": "A single-cell study",
                            "authorString": "A. Author; B. Author",
                            "pubYear": "2024",
                            "journalTitle": "Journal of Tests",
                            "abstractText": "A useful abstract.",
                            "doi": "10.1234/TEST",
                            "pmid": "123",
                            "pmcid": "PMC123",
                        },
                        {
                            "title": "A single-cell study!",
                            "doi": "10.1234/test",
                            "pmid": "999",
                        },
                        {
                            "title": "A second study",
                            "authorString": "C. Author",
                            "pubYear": "2023",
                            "journalTitle": "Another Journal",
                            "abstractText": "Another abstract.",
                            "pmid": "456",
                        },
                    ]
                }
            },
        )

    _mock_client(monkeypatch, handler)
    result = await literature.search_literature(
        queries=["single-cell disease"],
        max_results_per_query=99,
        session_id=session_id,
    )

    assert result["status"] == "success"
    content = result["content"]
    assert content["queries"] == ["single-cell disease"]
    assert content["evidence_scope"] == "External evidence only; not dataset validation."
    assert len(content["records"]) == 2
    first = content["records"][0]
    assert first == {
        "title": "A single-cell study",
        "authors": "A. Author; B. Author",
        "year": "2024",
        "journal": "Journal of Tests",
        "abstract_snippet": "A useful abstract.",
        "doi": "10.1234/TEST",
        "pmid": "123",
        "pmcid": "PMC123",
        "source_url": "https://doi.org/10.1234/TEST",
    }
    assert len(requests) == 1

    root = await workdir(session_id)
    artifact = root / "literature" / "literature_search.json"
    persisted = json.loads(artifact.read_text())
    assert artifact.is_relative_to(root)
    assert persisted["source"] == "Europe PMC"
    assert persisted["queries"] == ["single-cell disease"]
    assert persisted["records"] == content["records"]
    assert str(root) not in json.dumps(content)


@pytest.mark.asyncio
async def test_search_requests_core_records_so_abstracts_are_populated(session_id, monkeypatch):
    _assert_literature()
    seen_params = []

    def handler(request):
        seen_params.append(dict(request.url.params))
        return httpx.Response(200, json={"resultList": {"result": []}})

    _mock_client(monkeypatch, handler)
    result = await literature.search_literature(
        queries=["single-cell disease"], session_id=session_id
    )

    assert result["status"] == "success"
    assert seen_params[0]["resultType"] == "core"


@pytest.mark.asyncio
async def test_search_accumulates_records_and_queries_across_calls(session_id, monkeypatch):
    _assert_literature()
    papers = {
        "alpha topic": {
            "title": "Alpha paper",
            "doi": "10.1234/alpha",
            "pmid": "111",
        },
        "beta topic": {
            "title": "Beta paper",
            "doi": "10.1234/beta",
            "pmid": "222",
        },
    }

    def handler(request):
        query = request.url.params["query"]
        results = [papers["alpha topic"]] if query == "alpha topic" else [
            papers["alpha topic"], papers["beta topic"],
        ]
        return httpx.Response(200, json={"resultList": {"result": results}})

    _mock_client(monkeypatch, handler)
    first = await literature.search_literature(
        queries=["alpha topic"], session_id=session_id
    )
    second = await literature.search_literature(
        queries=["beta topic"], session_id=session_id
    )

    assert first["status"] == "success"
    assert second["status"] == "success"
    artifact = await workdir(session_id) / "literature" / "literature_search.json"
    persisted = json.loads(artifact.read_text())
    assert [record["title"] for record in persisted["records"]] == [
        "Alpha paper",
        "Beta paper",
    ]
    assert persisted["queries"] == ["alpha topic", "beta topic"]
    assert persisted["evidence_scope"] == "External evidence only; not dataset validation."
    assert persisted["errors"] == []


@pytest.mark.asyncio
async def test_synthesis_accepts_source_from_an_earlier_search(session_id, monkeypatch):
    _assert_literature()
    papers = {
        "alpha topic": {
            "title": "Alpha paper",
            "doi": "10.1234/alpha",
            "pmid": "111",
        },
        "beta topic": {
            "title": "Beta paper",
            "doi": "10.1234/beta",
            "pmid": "222",
        },
    }

    def handler(request):
        query = request.url.params["query"]
        return httpx.Response(
            200, json={"resultList": {"result": [papers[query]]}}
        )

    _mock_client(monkeypatch, handler)
    first = await literature.search_literature(
        queries=["alpha topic"], session_id=session_id
    )
    await literature.search_literature(
        queries=["beta topic"], session_id=session_id
    )
    first_source = first["content"]["records"][0]["source_url"]

    result = await literature.write_literature_synthesis(
        queries=["alpha topic", "beta topic"],
        sources=[first_source],
        dataset_findings=["A finding."],
        analysis_proposals=[],
        limitations=[],
        session_id=session_id,
    )

    assert result["status"] == "success", result
    assert result["content"]["source_count"] == 1


@pytest.mark.asyncio
async def test_search_keeps_successes_when_another_query_times_out(session_id, monkeypatch):
    _assert_literature()

    def handler(request):
        if request.url.params["query"] == "slow query":
            raise httpx.ReadTimeout("Europe PMC timed out", request=request)
        return httpx.Response(
            200,
            json={
                "resultList": {
                    "result": [
                        {
                            "title": "Returned paper",
                            "pmid": "12345",
                            "source": "MED",
                            "id": "12345",
                        }
                    ]
                }
            },
        )

    _mock_client(monkeypatch, handler)
    result = await literature.search_literature(
        queries=["works", "slow query"], session_id=session_id
    )

    assert result["status"] == "success"
    content = result["content"]
    assert [record["title"] for record in content["records"]] == ["Returned paper"]
    assert content["errors"] == [{"query": "slow query", "error": "ReadTimeout: Europe PMC timed out"}]
    assert "slow query" not in {record["title"] for record in content["records"]}

    artifact = await workdir(session_id) / "literature" / "literature_search.json"
    assert json.loads(artifact.read_text())["errors"] == content["errors"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "queries",
    [[], [""], ["x"] * 6, ["x" * 301]],
)
async def test_search_rejects_invalid_queries(session_id, queries):
    _assert_literature()

    result = await literature.search_literature(queries=queries, session_id=session_id)

    assert result["status"] == "error"
    assert not (await workdir(session_id) / "literature" / "literature_search.json").exists()


@pytest.mark.asyncio
async def test_synthesis_rejects_unknown_sources_and_bad_agents_then_writes_valid_artifact(session_id):
    _assert_literature()
    source_url = "https://doi.org/10.1234/known"
    root = await _seed_search(session_id, source_url)
    proposal = {
        "question": "Does disease differ by cell type?",
        "rationale": "The dataset contains two groups.",
        "agent": "differential_agent",
        "request": "Compare groups within annotated cell types.",
        "requires_user_confirmation": True,
    }

    unknown = await literature.write_literature_synthesis(
        queries=["single-cell test"],
        sources=["https://doi.org/10.1234/not-searched"],
        dataset_findings=["Two groups are available."],
        analysis_proposals=[proposal],
        limitations=["Observational dataset."],
        session_id=session_id,
    )
    assert unknown["status"] == "error"

    bad_agent = await literature.write_literature_synthesis(
        queries=["single-cell test"],
        sources=[source_url],
        dataset_findings=["Two groups are available."],
        analysis_proposals=[{**proposal, "agent": "invented_agent"}],
        limitations=["Observational dataset."],
        session_id=session_id,
    )
    assert bad_agent["status"] == "error"

    result = await literature.write_literature_synthesis(
        queries=["single-cell test"],
        sources=[source_url],
        dataset_findings=["Two groups are available."],
        analysis_proposals=[proposal],
        limitations=["Observational dataset."],
        session_id=session_id,
    )

    assert result["status"] == "success"
    content = result["content"]
    assert content["source_count"] == 1
    assert content["analysis_proposals"] == [proposal]
    assert content["synthesis_url"].startswith("/resource/")

    artifact = root / "literature" / "literature_synthesis.json"
    persisted = json.loads(artifact.read_text())
    assert persisted["sources"] == [source_url]
    assert persisted["analysis_proposals"] == [proposal]
    assert not list(artifact.parent.glob("*.tmp"))
