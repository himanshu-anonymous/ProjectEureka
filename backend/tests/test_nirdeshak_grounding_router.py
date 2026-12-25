"""Router-level grounding: citations, confidence, evidence payload, scope and event-loop safety."""

import json
import re
import threading
import uuid

import httpx
import pytest

from eureka.api.auth import TokenData
from eureka.copilot import local_llm_client as llc
from eureka.copilot import router as copilot_router
from eureka.copilot.config import CopilotSettings
from eureka.copilot.evidence import EvidencePack
from eureka.models.enums import UserRole

ADMIN = TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN)
COLLECTOR = TokenData(username="collector", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-03")
RAG_QUERY = "What is the status of rural water pipeline augmentation?"
ANOMALY_QUERY = "Show the sentiment drop anomaly in Palghar"


@pytest.fixture(autouse=True)
def offline_router(monkeypatch):
    settings = CopilotSettings(
        COPILOT_ENABLED=True,
        COPILOT_UI_ENGINE="deterministic",
        COPILOT_MEMORY_ENABLED=False,
        COPILOT_LOCAL_LLM_URL="http://llm/v1",
        OPENUI_COPILOT_GEMINI_API_KEY=None,
    )

    async def no_audit(**_kwargs):
        return uuid.uuid4()

    monkeypatch.setattr(copilot_router, "get_copilot_settings", lambda: settings)
    monkeypatch.setattr(llc, "get_copilot_settings", lambda: settings)
    monkeypatch.setattr(copilot_router, "record_agent_run", no_audit)
    monkeypatch.setattr(copilot_router, "get_subgraph_context", lambda *_a, **_k: None)


def _hit(source_id, district="MH-03", title="Water supply", snippet="Palghar water supply review.", **extra):
    return {
        "source_type": "hybrid_text_retrieval",
        "source_id": source_id,
        "district_code": district,
        "title": title,
        "snippet": snippet,
        "text": snippet,
        **extra,
    }


def _use_hits(monkeypatch, *hits):
    monkeypatch.setattr(copilot_router, "hybrid_retrieve", lambda *_a, **_k: {"hits": list(hits)})


def _use_brief(monkeypatch, **brief):
    content = json.dumps({"abstained": False, **brief})
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    )
    real_client = httpx.AsyncClient
    monkeypatch.setattr(llc.httpx, "AsyncClient", lambda **_kwargs: real_client(transport=transport))


async def _ask(query, user):
    request = copilot_router.CopilotQueryRequest(query=query, language="en")
    response = await copilot_router.copilot_query(request, current_user=user)
    stream = "".join([event async for event in response.body_iterator])
    return stream, json.loads(re.findall(r"event: done\ndata: (\{.*\})", stream)[-1])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "cited_ids", "accepted"),
    [
        ("Palghar is stable [E1].", ["E1"], True),
        ("Palghar is stable.", ["E1"], True),
        ("Palghar is stable [E1, E2].", ["E1", "E2"], True),
        ("Palghar is stable [E1].", ["E1", "E99"], False),
        ("Palghar is stable [E2].", ["E1"], False),
        ("Palghar is stable [E1].", ["E1", "E2"], False),
        ("Palghar is stable [E1].", [], False),
    ],
)
async def test_brief_citations_must_exist_and_agree(monkeypatch, answer, cited_ids, accepted):
    pack = EvidencePack()
    pack.add_item(entity="Palghar (MH-03)", metric="status", value="stable")
    pack.add_item(entity="Palghar (MH-03)", metric="level", value="low")
    _use_brief(monkeypatch, answer=answer, cited_ids=cited_ids)

    brief = await llc.LocalLLMClient().synthesize_brief(query="status", evidence_pack=pack)
    assert (brief is not None) is accepted


@pytest.mark.asyncio
async def test_brief_without_evidence_is_rejected(monkeypatch):
    _use_brief(monkeypatch, answer="Palghar is stable.", cited_ids=[])
    assert await llc.LocalLLMClient().synthesize_brief(query="status", evidence_pack=EvidencePack()) is None


def test_extending_a_pack_keeps_ids_unique():
    pack, other = EvidencePack(), EvidencePack()
    pack.add_item(entity="Palghar (MH-03)")
    other.add_item(entity="Thane (MH-04)")
    pack.extend(other.items)
    assert [(it.id, it.entity) for it in pack.items] == [("E1", "Palghar (MH-03)"), ("E2", "Thane (MH-04)")]
    assert other.items[0].id == "E1"


@pytest.mark.asyncio
async def test_abstained_brief_text_never_reaches_the_officer(monkeypatch):
    _use_hits(monkeypatch, _hit("a"))
    _use_brief(monkeypatch, answer="Palghar scores 95.2 [E9].", cited_ids=[], abstained=True)
    stream, done = await _ask(RAG_QUERY, ADMIN)
    assert done["abstained"] is True
    assert done["what_is_missing"]
    assert "95.2" not in stream


@pytest.mark.asyncio
async def test_rag_brief_reports_checked_numbers_and_source_confidence(monkeypatch):
    _use_hits(monkeypatch, _hit("a", snippet="Palghar laid 5 km of pipeline."))
    _use_brief(monkeypatch, answer="Palghar laid 5 km of pipeline [E1].", cited_ids=["E1"])
    _, done = await _ask(RAG_QUERY, ADMIN)
    assert done["claims"][0]["numbers"] == [{"value": 5.0, "evidence": "E1"}]
    assert done["confidence"] == "Medium"


@pytest.mark.asyncio
async def test_fast_path_brief_reports_checked_numbers_and_source_confidence(monkeypatch):
    forecast = {"source_status": "live", "data": {"district_code": "MH-03", "diffusion_risk_index": 0.4}}
    monkeypatch.setattr(copilot_router, "match_fast_path", lambda *_: ("forecast", {}, forecast))
    _use_brief(monkeypatch, answer="Palghar diffusion risk index is 0.4 [E1].", cited_ids=["E1"])
    _, done = await _ask("Forecast for Palghar", ADMIN)
    assert done["claims"][0]["numbers"] == [{"value": 0.4, "evidence": "E1"}]
    assert done["confidence"] == "Medium"


@pytest.mark.asyncio
async def test_done_evidence_is_scrubbed_and_scoped(monkeypatch):
    _use_hits(
        monkeypatch,
        _hit(
            "a",
            reporter="officer@example.com",
            related=[{"title": "Thane review"}, {"title": "Palghar review"}],
            origin="Thane desk",
        ),
    )
    _use_brief(monkeypatch, answer="Palghar water supply was reviewed [E1].", cited_ids=["E1"])

    stream, done = await _ask(RAG_QUERY, COLLECTOR)
    item = done["evidence_pack"]["items"][0]
    assert item["id"] == "E1" and item["source_id"] == "a"
    assert item["raw_data"]["reporter"] == "[REDACTED_EMAIL]"
    assert item["raw_data"]["related"] == [{"title": "Palghar review"}]
    assert "Thane" not in stream

    _, done = await _ask(RAG_QUERY, ADMIN)
    raw = done["evidence_pack"]["items"][0]["raw_data"]
    assert raw["reporter"] == "[REDACTED_EMAIL]"
    assert raw["origin"] == "Thane desk" and len(raw["related"]) == 2


FOREIGN_HITS = (
    _hit("title", title="Thane project"),
    _hit("body", snippet="The project also covers Thane (MH-04)."),
    _hit("metadata", district="MH-04", snippet="Water supply review."),
)
ANOMALY = {
    "source_status": "live",
    "data": {
        "district_code": "MH-03",
        "district_name": "Palghar",
        "baseline_negative_ratio": 0.2,
        "peak_inflection_days": [{"date": "2026-07-01", "negative_ratio": 0.6, "top_headline": "Thane flood spreads"}],
        "driving_headlines": [
            {"event_id": "h1", "title": "Thane flood spreads"},
            {"event_id": "h2", "title": "Palghar water shortage"},
        ],
    },
}


@pytest.mark.asyncio
async def test_analytical_answer_drops_foreign_excerpts_only(monkeypatch):
    monkeypatch.setattr(copilot_router, "temporal_anomaly_drilldown", lambda *_: ANOMALY)
    _use_hits(monkeypatch, *FOREIGN_HITS, _hit("clean"))

    stream, done = await _ask(ANOMALY_QUERY, COLLECTOR)
    assert done["abstained"] is False
    assert "Thane" not in stream and "MH-04" not in stream
    sources = {item["source_id"] for item in done["evidence_pack"]["items"]}
    assert {"clean", "h2", "MH-03:2026-07-01"} <= sources
    assert not sources & {"title", "body", "metadata", "h1"}

    _, done = await _ask(ANOMALY_QUERY, ADMIN)
    sources = {item["source_id"] for item in done["evidence_pack"]["items"]}
    assert {"title", "body", "metadata", "clean", "h1", "h2"} <= sources


@pytest.mark.asyncio
async def test_analytical_answer_abstains_when_nothing_in_scope_remains(monkeypatch):
    monkeypatch.setattr(copilot_router, "temporal_anomaly_drilldown", lambda *_: {"error": "EXECUTION_ERROR"})
    _use_hits(monkeypatch, *FOREIGN_HITS)
    stream, done = await _ask(ANOMALY_QUERY, COLLECTOR)
    assert done["abstained"] is True
    assert done["evidence_pack"]["items"] == []
    assert "Thane" not in stream


@pytest.mark.asyncio
async def test_rag_answer_drops_foreign_excerpts_and_abstains_when_none_remain(monkeypatch):
    _use_brief(monkeypatch, answer="Palghar water supply was reviewed [E1].", cited_ids=["E1"])
    _use_hits(monkeypatch, *FOREIGN_HITS, _hit("clean"))
    stream, done = await _ask(RAG_QUERY, COLLECTOR)
    assert done["abstained"] is False
    assert [item["source_id"] for item in done["evidence_pack"]["items"]] == ["clean"]
    assert "Thane" not in stream

    _use_hits(monkeypatch, *FOREIGN_HITS)
    stream, done = await _ask(RAG_QUERY, COLLECTOR)
    assert done["abstained"] is True
    assert done["evidence_pack"]["items"] == []
    assert "Thane" not in stream


@pytest.mark.asyncio
async def test_scoped_abstention_is_not_reported_as_a_leak(monkeypatch):
    monkeypatch.setattr(copilot_router, "hybrid_retrieve", lambda *_a, **_k: {"hits": [], "reranker_used": True})
    stream, done = await _ask(RAG_QUERY, COLLECTOR)
    assert done["abstained"] is True
    assert "rbac_scope_leak_blocked" not in done["guardrail_interventions"]
    assert "Access Restricted" not in stream


@pytest.mark.asyncio
async def test_marathi_brief_naming_a_foreign_district_is_blocked(monkeypatch):
    profile = {"source_status": "live", "data": {"district_code": "MH-03", "composite_index": 80.0}}
    monkeypatch.setattr(copilot_router, "match_fast_path", lambda *_: ("district_profile", {}, profile))
    monkeypatch.setattr(llc, "_ungrounded_numbers", lambda *_: [])
    _use_brief(monkeypatch, answer="ठाण्यातही हीच परिस्थिती आहे [E1].", cited_ids=["E1"])
    stream, done = await _ask("Palghar profile", COLLECTOR)
    assert "rbac_scope_leak_blocked" in done["guardrail_interventions"]
    assert "ठाण्यातही" not in stream and json.dumps("ठाण्यातही")[1:-1] not in stream


@pytest.mark.asyncio
async def test_comparison_table_cites_real_evidence_ids(monkeypatch):
    comparison = {
        "source_status": "live",
        "data": {
            "districts": [
                {"district_code": code, "name_en": name, "rank": 1, "composite_index": 80.0}
                for code, name in (("MH-03", "Palghar"), ("MH-04", "Thane"))
            ]
        },
    }
    monkeypatch.setattr(copilot_router, "extreme_compare_districts", lambda *_: comparison)
    monkeypatch.setattr(copilot_router, "graph_spillover_analysis", lambda *_: {"error": "UNAVAILABLE"})
    _use_hits(monkeypatch, _hit("a", evidence_id="E1"), _hit("b"))
    _, done = await _ask("Compare Palghar and Thane", ADMIN)
    ids = {item["source_id"]: item["id"] for item in done["evidence_pack"]["items"]}
    table = next(c for c in done["view_spec"]["components"] if "Hybrid RAG" in str(c.get("caption")))
    assert [row["Citation"] for row in table["rows"]] == [f"[{ids['a']}]", f"[{ids['b']}]"]


@pytest.mark.asyncio
async def test_explicit_foreign_request_is_denied_before_retrieval(monkeypatch):
    def must_not_run(*_args, **_kwargs):
        raise AssertionError("retrieval ran for a denied request")

    monkeypatch.setattr(copilot_router, "temporal_anomaly_drilldown", must_not_run)
    monkeypatch.setattr(copilot_router, "hybrid_retrieve", must_not_run)
    _, done = await _ask("Show the sentiment drop anomaly in Thane", COLLECTOR)
    assert done["abstained"] is True
    assert done["evidence_pack"]["items"] == []
    assert done["tools_called"] == []


@pytest.mark.asyncio
async def test_blocking_work_leaves_the_event_loop(monkeypatch):
    threads = {}

    def record(name, result):
        def run(*_args, **_kwargs):
            threads[name] = threading.get_ident()
            return result

        return run

    profile = {"source_status": "live", "data": {"district_code": "MH-03", "composite_index": 80.0}}
    calls = iter([[{"functionCall": {"name": "league_table", "args": {}}}], []])

    async def fake_generate(**_kwargs):
        return {"candidates": [{"content": {"parts": next(calls, [])}}]}

    monkeypatch.setattr(copilot_router._gemma_client, "generate", fake_generate)
    monkeypatch.setattr(copilot_router._local_llm_client, "is_configured", lambda: False)
    monkeypatch.setattr(copilot_router, "match_fast_path", record("fast_path", None))
    monkeypatch.setattr(copilot_router, "get_subgraph_context", record("subgraph", None))
    monkeypatch.setitem(
        copilot_router.COPILOT_TOOLS_MAP, "league_table", (copilot_router.LeagueTableArgs, record("tool", profile))
    )
    monkeypatch.setattr(
        copilot_router, "_resolve_fallback_tool_and_data", record("fallback", ("district_profile", profile))
    )
    _use_hits(monkeypatch)

    await _ask(RAG_QUERY, ADMIN)
    await _ask(RAG_QUERY, ADMIN)
    assert threads.keys() == {"fast_path", "subgraph", "tool", "fallback"}
    assert threading.get_ident() not in threads.values()


@pytest.mark.asyncio
@pytest.mark.parametrize("user", [ADMIN, COLLECTOR])
@pytest.mark.parametrize("query", ["सोन्याचा भाव किती", "How do I learn to play the guitar?"])
async def test_unrelated_question_is_not_answered_with_scores(monkeypatch, query, user):
    _use_hits(monkeypatch)
    monkeypatch.setattr(copilot_router._gemma_client, "generate", _no_candidates)

    _stream, done = await _ask(query, user)

    assert done["abstained"]
    assert done["evidence_pack"]["items"] == []


async def _no_candidates(**_kwargs):
    return {"candidates": []}


def test_score_question_still_falls_back_to_scores(monkeypatch):
    monkeypatch.setattr(copilot_router, "tool_league_table", lambda *_: {"data": {}})
    admin = copilot_router.CopilotPrincipal(username="dg", role="DG State Admin")

    assert copilot_router._resolve_fallback_tool_and_data("overall performance index", admin)[0] == "league_table"
