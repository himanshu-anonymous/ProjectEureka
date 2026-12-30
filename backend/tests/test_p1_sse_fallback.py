"""Regression tests for P1 UAT Nirdeshak SSE timeout, memory skip, and Qdrant fusion."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = BACKEND_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from eureka.api.auth import TokenData
from eureka.copilot import router as copilot_router
from eureka.copilot import memory as memory_mod, retrieval_tool
from eureka.copilot.config import CopilotSettings
from eureka.copilot.gemma_client import GemmaClient
from eureka.copilot.intent_router import match_fast_path
from eureka.copilot.memory import CopilotMemoryManager
from eureka.copilot.tools import CopilotPrincipal
from eureka.models.enums import UserRole


def _parse_sse_events(raw_events: list[str]) -> tuple[list[dict], dict]:
    full = "".join(raw_events)
    chunks = []
    for m in re.finditer(r"event: chunk\ndata: (\{.*\})", full):
        chunks.append(json.loads(m.group(1)))
    done_matches = re.findall(r"event: done\ndata: (\{.*\})", full)
    assert done_matches, f"Expected event: done in SSE stream, got:\n{full}"
    return chunks, json.loads(done_matches[-1])


def test_topical_district_query_fuses_qdrant_search_while_pure_profile_stays_profile_only(monkeypatch):
    principal = CopilotPrincipal(username="dg_admin", role="DG State Admin")
    qdrant_calls = []
    fake_event_id = str(uuid.uuid4())

    def fake_search_verified_evidence(query: str, districts, limit: int):
        qdrant_calls.append({"query": query, "districts": districts, "limit": limit})
        return [
            {
                "source_type": "canonical_events",
                "source_id": fake_event_id,
                "district_code": "MH-20",
                "score": 0.92,
                "text": "Beed (MH-20) kharif crop insurance claim disbursement review conducted by district administration.",
            }
        ]

    monkeypatch.setattr(
        retrieval_tool,
        "get_copilot_settings",
        lambda: CopilotSettings(COPILOT_EVIDENCE_INDEX_ENABLED=True, THESYS_API_KEY=None),
    )
    monkeypatch.setattr(retrieval_tool, "search_verified_evidence", fake_search_verified_evidence)
    monkeypatch.setattr(retrieval_tool, "revalidate_evidence_hits", lambda hits, _districts: hits)

    # Pure single-district profile queries must NOT invoke Qdrant search_verified_evidence
    profile_match = match_fast_path("Show Palghar profile", principal)
    assert profile_match is not None and profile_match[0] == "district_profile"
    assert qdrant_calls == []

    thane_news_match = match_fast_path("how many news are there about thane", principal)
    assert thane_news_match is not None and thane_news_match[0] == "district_profile"
    assert qdrant_calls == []

    # Topical district + policy query ("Beed crop insurance") MUST fuse Qdrant search_verified_evidence
    beed_match = match_fast_path("Beed crop insurance", principal)
    assert beed_match is not None
    tool_name, tool_args, tool_result = beed_match
    assert tool_name == "district_profile"
    assert tool_args["district_code"] == "MH-20"
    assert len(qdrant_calls) == 1
    assert qdrant_calls[0]["districts"] == ["MH-20"]
    assert "crop insurance" in qdrant_calls[0]["query"].lower()
    assert tool_result.get("topical_query") is True
    snippets = tool_result.get("topical_snippets") or []
    assert len(snippets) == 1
    assert snippets[0]["source_table"] == "canonical_events"
    assert snippets[0]["source_id"] == fake_event_id
    assert snippets[0]["district_code"] == "MH-20"


def test_scoped_topical_profile_drops_snippets_mentioning_foreign_districts(monkeypatch):
    from eureka.copilot import intent_router

    monkeypatch.setattr(intent_router, "tool_district_profile", lambda *_: {"data": {"district_code": "MH-03"}})
    snippets = [
        {"district_code": "MH-03", "title": "Water supply", "snippet": "A Palghar water supply update."},
        {"district_code": "MH-03", "title": "Water supply", "snippet": "The project also covers Thane (MH-04)."},
        {"district_code": "MH-03", "title": "Thane project", "snippet": "Water supply review."},
        {"district_code": "MH-04", "title": "Water supply", "snippet": "Water supply review."},
    ]
    monkeypatch.setattr(retrieval_tool, "tool_search_media_and_text", lambda *_: {"data": {"snippets": snippets}})
    query = "Assess Jal Jeevan Mission drinking water supply grievances in Palghar (MH-03)."
    collector = CopilotPrincipal(username="collector", role="District Collector", district_code="MH-03")
    admin = CopilotPrincipal(username="admin", role="DG State Admin")

    assert match_fast_path(query, collector)[2]["topical_snippets"] == snippets[:1]
    assert match_fast_path(query, admin)[2]["topical_snippets"] == snippets


@pytest.mark.asyncio
async def test_memory_manager_skips_mem0_when_thesys_key_absent_or_mem0_missing(monkeypatch):
    settings = CopilotSettings(
        COPILOT_MEMORY_ENABLED=True,
        THESYS_API_KEY=None,
        ENVIRONMENT="development",
    )
    monkeypatch.setattr(memory_mod, "get_copilot_settings", lambda: settings)

    # Simulate missing mem0 package as well
    orig_find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a, **kw: None if name == "mem0" else orig_find_spec(name, *a, **kw),
    )

    mgr = CopilotMemoryManager()
    t0 = time.monotonic()
    prefs = await mgr.search_preferences("dg_admin", "Beed crop insurance")
    await mgr.add_preference_async("dg_admin", "DG State Admin", "en", "Please use Marathi bar chart")
    elapsed = time.monotonic() - t0

    assert prefs == []
    assert mgr._get_mem0() is None
    assert elapsed < 0.2


@pytest.mark.asyncio
async def test_beed_crop_insurance_sse_bounded_fallback_on_upstream_503_and_timeout(monkeypatch):
    fake_event_id = str(uuid.uuid4())
    qdrant_calls = []

    def fake_search_verified_evidence(query: str, districts, limit: int):
        qdrant_calls.append({"query": query, "districts": districts, "limit": limit})
        return [
            {
                "source_type": "canonical_events",
                "source_id": fake_event_id,
                "district_code": "MH-20",
                "score": 0.94,
                "text": "Beed (MH-20) PMFBY crop insurance payout review and taluka verification completed.",
            }
        ]

    test_settings = CopilotSettings(
        COPILOT_ENABLED=True,
        COPILOT_UI_ENGINE="deterministic",
        COPILOT_MEMORY_ENABLED=True,
        COPILOT_EVIDENCE_INDEX_ENABLED=True,
        THESYS_API_KEY=None,
        OPENUI_COPILOT_GEMINI_API_KEY="test-copilot-key",
        COPILOT_TIMEOUT_SECONDS=2.0,
    )

    monkeypatch.setattr(copilot_router, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(retrieval_tool, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(memory_mod, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(retrieval_tool, "search_verified_evidence", fake_search_verified_evidence)
    monkeypatch.setattr(retrieval_tool, "revalidate_evidence_hits", lambda hits, _districts: hits)

    # Avoid Windows 2s/call TCP loopback SYN delay when local Postgres is not running in unit tests
    from contextlib import contextmanager
    from eureka.copilot import subgraph as subgraph_mod, tools as tools_mod
    from eureka.hermes import agent_tools as agent_tools_mod

    @contextmanager
    def _fast_fail_db():
        raise RuntimeError("No local Postgres in unit test")
        yield  # pragma: no cover

    async def _fast_audit(**_kwargs):
        return uuid.uuid4()

    monkeypatch.setattr(tools_mod, "get_source_status", lambda: "demo")
    monkeypatch.setattr(retrieval_tool, "get_source_status", lambda: "demo")
    monkeypatch.setattr(agent_tools_mod, "sync_db_context", _fast_fail_db)
    monkeypatch.setattr(subgraph_mod, "sync_db_context", _fast_fail_db)
    monkeypatch.setattr(copilot_router, "record_agent_run", _fast_audit)

    gemma_client = GemmaClient()
    gemma_client.settings = test_settings
    monkeypatch.setattr(copilot_router, "_gemma_client", gemma_client)

    async def fake_post_503(url, **kwargs):
        return httpx.Response(503, text="Upstream Gemini model temporarily overloaded")

    monkeypatch.setattr(gemma_client._client, "post", fake_post_503)

    user = TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN)
    req = copilot_router.CopilotQueryRequest(query="Beed crop insurance", language="en")

    t0 = time.monotonic()
    resp = await copilot_router.copilot_query(req, current_user=user)
    raw_events = [chunk async for chunk in resp.body_iterator]
    elapsed_503 = time.monotonic() - t0

    assert elapsed_503 < 2.0, f"SSE hung too long on HTTP 503: {elapsed_503:.2f}s"
    chunks, done = _parse_sse_events(raw_events)
    assert len(chunks) >= 1
    combined_text = "\n".join(c.get("text", "") for c in chunks)
    assert "Beed" in combined_text
    assert "MH-20" in combined_text
    assert "[E1]" in combined_text and "[E2]" in combined_text
    assert "crop insurance" in combined_text.lower()

    ev_items = done["evidence_pack"]["items"]
    assert any(
        it.get("source_table") == "canonical_events"
        and str(it.get("source_id")) == fake_event_id
        for it in ev_items
    )
    assert any(it.get("metric") == "composite_index" for it in ev_items)
    assert "district_profile" in done.get("tools_called", [])
    assert "search_media_and_text" in done.get("tools_called", [])

    # Now test upstream ReadTimeout on a non-fast-path topical query
    async def fake_post_timeout(url, **kwargs):
        raise httpx.ReadTimeout("Simulated upstream read timeout")

    gemma_client._consecutive_failures = 0
    gemma_client._circuit_open_until = 0.0
    monkeypatch.setattr(gemma_client._client, "post", fake_post_timeout)

    req_non_fp = copilot_router.CopilotQueryRequest(query="Statewide crop insurance status", language="en")
    t1 = time.monotonic()
    resp2 = await copilot_router.copilot_query(req_non_fp, current_user=user)
    raw_events2 = [chunk async for chunk in resp2.body_iterator]
    elapsed_to = time.monotonic() - t1

    assert elapsed_to < 2.0, f"Non-fast-path SSE hung too long on ReadTimeout: {elapsed_to:.2f}s"
    chunks2, done2 = _parse_sse_events(raw_events2)
    assert len(chunks2) >= 1
    assert done2["fallback"] is True
    assert len(done2["evidence_pack"]["items"]) >= 1
