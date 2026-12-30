"""Comprehensive offline tests for Nirdeshak v2 3-Way Hybrid RAG, 5 Extreme Analytical Tools, SSE Synthesis, and RSI Trajectory Logging."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = BACKEND_ROOT / "src"
for entry in (str(BACKEND_ROOT), str(SRC_ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from eureka.api.auth import TokenData
from eureka.copilot import (
    analytical_tools,
    hybrid_retriever,
    memory as memory_mod,
    retrieval_tool,
    router as copilot_router,
    subgraph as subgraph_mod,
    tools as tools_mod,
    trajectory_logger,
)
from eureka.copilot.c1_client import C1Client
from eureka.copilot.config import CopilotSettings
from eureka.copilot.gemma_client import GemmaClient
from eureka.copilot.intent_router import detect_analytical_plan, match_fast_path
from eureka.copilot.tools import CopilotPrincipal, extract_districts_from_query
from eureka.core.neo4j_driver import Neo4jGraphService
from eureka.hermes import agent_tools as agent_tools_mod
from eureka.models.base import Base
from eureka.models.enums import (
    CanonicalEventStatus,
    DetectedLanguage,
    FactCheckTicketStatus,
    UserRole,
    VerificationStatus,
)
from eureka.models.orm import CanonicalEvent, FactCheckTicket


def _make_sqlite_session():
    folder = Path(tempfile.mkdtemp())
    engine = create_engine(
        f"sqlite:///{folder / 'test.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,  # the router reads from several threads, which must not share a connection
    )
    event.listen(engine, "engine_disposed", lambda _engine: shutil.rmtree(folder, ignore_errors=True))
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, SessionLocal


def _seed_hybrid_and_analytical_db(session, now: datetime) -> Dict[str, Any]:
    """Seed canonical events and fact-check tickets across Palghar, Thane, Raigad, Pune, Beed, Latur."""
    ev_palghar_water = CanonicalEvent(
        id=uuid.uuid4(),
        title="Palghar coastal drinking water supply review",
        summary="Palghar district administration reviewed Jal Jeevan water supply across coastal talukas.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-03",
        district_name="Palghar",
        department_name="Water Supply",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.45,
        first_detected_at=now - timedelta(days=1),
        last_updated_at=now - timedelta(days=1),
    )
    ev_palghar_neg = CanonicalEvent(
        id=uuid.uuid4(),
        title="Palghar tanker delay grievance",
        summary="Drinking water tanker schedule delay reported in Jawhar taluka of Palghar.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-03",
        district_name="Palghar",
        department_name="Water Supply",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="negative",
        sentiment_score=-0.55,
        first_detected_at=now - timedelta(hours=18),
        last_updated_at=now - timedelta(hours=18),
    )
    ev_raigad_water = CanonicalEvent(
        id=uuid.uuid4(),
        title="Raigad Alibag water pipeline augmentation",
        summary="Raigad administration commissioned rural water pipeline upgrade in Alibag and Pen.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-05",
        district_name="Raigad",
        department_name="Water Supply",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.60,
        first_detected_at=now - timedelta(days=2),
        last_updated_at=now - timedelta(days=2),
    )
    ev_thane_alert = CanonicalEvent(
        id=uuid.uuid4(),
        title="Thane municipal water shutdown rumor",
        summary="Unverified Thane water shutdown forward circulating online.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-04",
        district_name="Thane",
        department_name="Urban Development",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="negative",
        sentiment_score=-0.70,
        first_detected_at=now - timedelta(hours=4),
        last_updated_at=now - timedelta(hours=4),
    )
    ev_pune_crop = CanonicalEvent(
        id=uuid.uuid4(),
        title="Pune canal irrigation and water scheduling",
        summary="Pune district irrigation committee published Khadakwasla canal release schedule.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-07",
        district_name="Pune",
        department_name="Irrigation",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.50,
        first_detected_at=now - timedelta(days=1),
        last_updated_at=now - timedelta(days=1),
    )

    # Beed (MH-20): temporal spike + crop insurance grievance
    beed_pre = CanonicalEvent(
        id=uuid.uuid4(),
        title="Beed crop insurance portal normal updates",
        summary="Routine crop insurance enrollment bulletin in Beed.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-20",
        district_name="Beed",
        department_name="Agriculture",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.35,
        first_detected_at=now - timedelta(days=5),
        last_updated_at=now - timedelta(days=5),
    )
    beed_spike_1 = CanonicalEvent(
        id=uuid.uuid4(),
        title="Beed Kharif crop insurance claim delay protest",
        summary="Farmers reported crop insurance payout delay in Georai taluka.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-20",
        district_name="Beed",
        department_name="Agriculture",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="negative",
        sentiment_score=-0.82,
        first_detected_at=now - timedelta(days=1, hours=3),
        last_updated_at=now - timedelta(days=1, hours=3),
    )
    beed_spike_2 = CanonicalEvent(
        id=uuid.uuid4(),
        title="Beed crop insurance portal outage grievance",
        summary="Crop insurance verification portal slowdown triggered negative sentiment.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-20",
        district_name="Beed",
        department_name="Agriculture",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="negative",
        sentiment_score=-0.76,
        first_detected_at=now - timedelta(days=1, hours=1),
        last_updated_at=now - timedelta(days=1, hours=1),
    )
    ev_latur_crop = CanonicalEvent(
        id=uuid.uuid4(),
        title="Latur crop insurance desk verification",
        summary="Latur district crop insurance settlement camp completed.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-13",
        district_name="Latur",
        department_name="Agriculture",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.40,
        first_detected_at=now - timedelta(days=1),
        last_updated_at=now - timedelta(days=1),
    )

    # Palghar pre/post rebuttal events for rebuttal_impact_audit
    anchor = now - timedelta(hours=36)
    palghar_reb_pre = CanonicalEvent(
        id=uuid.uuid4(),
        title="Palghar bridge closure rumor pre-rebuttal",
        summary="False rumor claiming bridge closure in Palghar.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-03",
        district_name="Palghar",
        department_name="PWD",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="negative",
        sentiment_score=-0.62,
        first_detected_at=anchor - timedelta(hours=6),
        last_updated_at=anchor - timedelta(hours=6),
    )
    palghar_reb_post = CanonicalEvent(
        id=uuid.uuid4(),
        title="Palghar PWD verified bridge safety rebuttal",
        summary="Palghar Collector and PWD refuted bridge closure rumor with inspection report.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-03",
        district_name="Palghar",
        department_name="PWD",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.58,
        first_detected_at=anchor + timedelta(hours=6),
        last_updated_at=anchor + timedelta(hours=6),
    )
    # Pending (unapproved) event that MUST NEVER appear in Hybrid RAG lexical channel
    ev_palghar_pending = CanonicalEvent(
        id=uuid.uuid4(),
        title="Palghar unapproved pending draft water note",
        summary="Draft unverified note that must stay hidden from RAG.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-03",
        district_name="Palghar",
        department_name="Water Supply",
        status=CanonicalEventStatus.PENDING_REVIEW,
        verification_status=VerificationStatus.UNVERIFIED,
        sentiment_label="neutral",
        sentiment_score=0.0,
        first_detected_at=now - timedelta(hours=2),
        last_updated_at=now - timedelta(hours=2),
    )

    all_events = [
        ev_palghar_water,
        ev_palghar_neg,
        ev_raigad_water,
        ev_thane_alert,
        ev_pune_crop,
        beed_pre,
        beed_spike_1,
        beed_spike_2,
        ev_latur_crop,
        palghar_reb_pre,
        palghar_reb_post,
        ev_palghar_pending,
    ]
    session.add_all(all_events)
    session.flush()

    tkt_palghar_refuted = FactCheckTicket(
        id=uuid.uuid4(),
        canonical_event_id=palghar_reb_pre.id,
        claim_text="Palghar Vaitarna bridge closed due to cracks",
        resolution_notes="Refuted within 45 minutes by PWD safety certificate.",
        is_rumor=True,
        event_timestamp=anchor - timedelta(minutes=45),
        refuted_at=anchor,
        refuted_within_sla_90m=True,
        status=FactCheckTicketStatus.REFUTED,
        updated_at=anchor,
    )
    tkt_raigad_open = FactCheckTicket(
        id=uuid.uuid4(),
        canonical_event_id=ev_raigad_water.id,
        claim_text="Unverified pipeline disruption claim in Raigad",
        is_rumor=True,
        event_timestamp=now - timedelta(minutes=120),
        refuted_at=None,
        refuted_within_sla_90m=False,
        status=FactCheckTicketStatus.OPEN,
        updated_at=now - timedelta(minutes=100),
    )
    tkt_beed_open = FactCheckTicket(
        id=uuid.uuid4(),
        canonical_event_id=beed_spike_1.id,
        claim_text="Crop insurance scheme discontinued rumor in Beed",
        is_rumor=True,
        event_timestamp=now - timedelta(minutes=130),
        refuted_at=None,
        refuted_within_sla_90m=False,
        status=FactCheckTicketStatus.OPEN,
        updated_at=now - timedelta(minutes=120),
    )
    session.add_all([tkt_palghar_refuted, tkt_raigad_open, tkt_beed_open])
    session.commit()

    return {
        "ev_palghar_water": str(ev_palghar_water.id),
        "ev_raigad_water": str(ev_raigad_water.id),
        "ev_thane_alert": str(ev_thane_alert.id),
        "ev_pune_crop": str(ev_pune_crop.id),
        "ev_palghar_pending": str(ev_palghar_pending.id),
        "tkt_palghar_refuted": str(tkt_palghar_refuted.id),
    }


def _parse_sse_events(raw_events: List[str]) -> tuple[List[dict], dict]:
    full = "".join(raw_events)
    chunks = [json.loads(m.group(1)) for m in re.finditer(r"event: chunk\ndata: (\{.*\})", full)]
    done_matches = re.findall(r"event: done\ndata: (\{.*\})", full)
    assert done_matches, f"Expected event: done in SSE stream, got:\n{full}"
    return chunks, json.loads(done_matches[-1])


# ---------------------------------------------------------------------------
# 1. Multi-District Extraction & Analytical Intent Detection
# ---------------------------------------------------------------------------


def test_multidistrict_extraction_and_analytical_planning():
    admin = CopilotPrincipal(username="dg_admin", role="DG State Admin")

    assert extract_districts_from_query("Palghar vs Raigad analysis", admin) == ["MH-03", "MH-05"]
    assert extract_districts_from_query("compare Pune and Nagpur water supply", admin) == ["MH-07", "MH-31"]
    assert set(hybrid_retriever.extract_referenced_districts("Palghar vs Raigad analysis")) == {"MH-03", "MH-05"}
    assert set(hybrid_retriever.extract_referenced_districts("compare Pune and Nagpur water supply")) == {"MH-07", "MH-31"}

    plan = detect_analytical_plan("Palghar vs Raigad analysis", admin)
    assert plan is not None
    assert plan["intent"] == "comparative_multi_district"
    assert plan["districts"] == ["MH-03", "MH-05"]
    assert plan["primary_tool"] == "extreme_compare_districts"


# ---------------------------------------------------------------------------
# 2. 3-Way Hybrid RAG RRF Fusion, Graceful Reranker Fallback & Strict RBAC
# ---------------------------------------------------------------------------


def test_hybrid_rag_rrf_dedup_graceful_reranker_fallback_and_rbac(monkeypatch, tmp_path):
    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    try:
        with SessionLocal() as session:
            ids = _seed_hybrid_and_analytical_db(session, now)

        @contextmanager
        def _fake_db_ctx():
            with SessionLocal() as sess:
                yield sess

        monkeypatch.setattr(hybrid_retriever, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(
            hybrid_retriever,
            "get_copilot_settings",
            lambda: CopilotSettings(COPILOT_EVIDENCE_INDEX_ENABLED=True, THESYS_API_KEY=None),
        )

        # Direct weighted RRF unit check: deduplicates by (source_type, source_id)
        shared_id = ids["ev_palghar_water"]
        fused_direct = hybrid_retriever.fuse_rrf_candidates(
            {
                "dense": [
                    {
                        "source_type": "canonical_events",
                        "source_id": shared_id,
                        "district_code": "MH-03",
                        "title": "Palghar water",
                        "text": "Palghar coastal drinking water supply review.",
                        "channel_score": 0.91,
                    },
                    {
                        "source_type": "canonical_events",
                        "source_id": "dense-only-1",
                        "district_code": "MH-05",
                        "title": "Raigad water",
                        "text": "Raigad water pipeline.",
                        "channel_score": 0.85,
                    },
                ],
                "lexical": [
                    {
                        "source_type": "canonical_events",
                        "source_id": shared_id,
                        "district_code": "MH-03",
                        "title": "Palghar water",
                        "text": "Palghar coastal drinking water supply review across coastal talukas.",
                        "channel_score": 1.8,
                    },
                ],
                "graph": [
                    {
                        "source_type": "canonical_events",
                        "source_id": shared_id,
                        "district_code": "MH-03",
                        "title": "Palghar water",
                        "text": "Palghar coastal drinking water supply review.",
                        "channel_score": 1.2,
                    },
                ],
            }
        )
        assert len(fused_direct) == 2
        assert fused_direct[0]["source_id"] == shared_id
        assert fused_direct[0]["channels"] == ["dense", "lexical", "graph"]
        expected_rrf = (1.0 / 61.0) + (1.0 / 61.0) + (0.75 / 61.0)
        assert fused_direct[0]["rrf_score"] == pytest.approx(expected_rrf, abs=1e-5)

        # Mock Dense Qdrant + Graph Neo4j channels (with an out-of-scope MH-07 row injected to test filtering)
        def fake_dense(query: str, districts: List[str], limit: int):
            return [
                {
                    "source_type": "canonical_events",
                    "source_id": shared_id,
                    "district_code": "MH-03",
                    "score": 0.93,
                    "text": "Palghar (MH-03) drinking water review.",
                },
                {
                    "source_type": "canonical_events",
                    "source_id": ids["ev_pune_crop"],
                    "district_code": "MH-07",
                    "score": 0.88,
                    "text": "Pune (MH-07) out-of-scope hit.",
                },
            ]

        neo4j_calls: List[Dict[str, Any]] = []

        def fake_neo4j(cypher: str, params: Dict[str, Any] | None = None):
            params = params or {}
            neo4j_calls.append({"cypher": cypher, "params": params})
            allowed = set(params.get("allowed_districts") or [])
            if "RETURN DISTINCT\n        e.id AS event_id" in cypher or "e.id AS event_id" in cypher:
                rows = [
                    {
                        "event_id": shared_id,
                        "title": "Palghar coastal drinking water supply review",
                        "summary": "Palghar district administration reviewed Jal Jeevan water supply.",
                        "district_code": "MH-03",
                        "district_name": "Palghar",
                        "last_updated_at": now.isoformat(),
                        "is_seed_district": True,
                    },
                    {
                        "event_id": ids["ev_thane_alert"],
                        "title": "Thane municipal water shutdown rumor",
                        "summary": "BORDERS neighbor Thane alert.",
                        "district_code": "MH-04",
                        "district_name": "Thane",
                        "last_updated_at": now.isoformat(),
                        "is_seed_district": False,
                    },
                    # Attempted out-of-scope leak that post-filter MUST also reject
                    {
                        "event_id": ids["ev_pune_crop"],
                        "title": "Pune out of scope",
                        "summary": "Must never leak to Palghar Collector.",
                        "district_code": "MH-07",
                        "district_name": "Pune",
                        "last_updated_at": now.isoformat(),
                        "is_seed_district": False,
                    },
                ]
                return [r for r in rows if r["district_code"] in allowed or r["district_code"] == "MH-07"]
            return [
                {"seed_code": "MH-03", "neighbor_code": "MH-04", "neighbor_name": "Thane"},
            ]

        monkeypatch.setattr(hybrid_retriever, "search_verified_evidence", fake_dense)
        monkeypatch.setattr(
            hybrid_retriever,
            "revalidate_evidence_hits",
            lambda hits, allowed: [h for h in hits if h["district_code"] in set(allowed)],
        )
        monkeypatch.setattr(Neo4jGraphService, "run_query", staticmethod(fake_neo4j))

        # Test A: Admin gets 3-way fused results + graceful RRF fallback when reranker model dir absent
        admin = CopilotPrincipal(username="dg_admin", role="DG State Admin")
        missing_model_dir = str(tmp_path / "nonexistent_reranker")
        res_admin = hybrid_retriever.hybrid_retrieve(
            admin,
            "Palghar drinking water",
            limit=10,
            use_reranker=True,
            reranker_model_dir=missing_model_dir,
            use_celery_reranker=False,
        )
        assert res_admin["reranker_used"] is False
        assert res_admin["provenance"] == "rrf_fallback"
        assert res_admin["channel_counts"]["dense"] >= 1
        assert res_admin["channel_counts"]["lexical"] >= 1
        assert res_admin["channel_counts"]["graph"] >= 1
        returned_ids = {h["source_id"] for h in res_admin["hits"]}
        assert shared_id in returned_ids
        assert ids["ev_palghar_pending"] not in returned_ids  # PENDING_REVIEW excluded
        assert res_admin["hits"][0]["channels"] == ["dense", "lexical", "graph"]

        # Test B: Collector MH-03 strict RBAC pre-filtering (no out-of-scope Neo4j neighbor leak!)
        neo4j_calls.clear()
        collector_mh03 = CopilotPrincipal(
            username="collector_palghar", role="District Collector", district_code="MH-03"
        )
        res_col = hybrid_retriever.hybrid_retrieve(
            collector_mh03,
            "Palghar water",
            limit=10,
            use_reranker=True,
            reranker_model_dir=missing_model_dir,
            use_celery_reranker=False,
        )
        assert res_col["district_filter"] == ["MH-03"]
        assert all(h["district_code"] == "MH-03" for h in res_col["hits"])
        assert all(c["params"]["allowed_districts"] == ["MH-03"] for c in neo4j_calls)
        assert res_col["graph_neighbors"] == []  # MH-04 Thane neighbor excluded for MH-03 Collector

        # Out-of-scope explicit request fails closed
        denied = hybrid_retriever.hybrid_retrieve(collector_mh03, "Raigad water", district_code="MH-05")
        assert denied["error"] == "PERMISSION_DENIED"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 3. All 5 Extreme Analytical Tools + RBAC Denials
# ---------------------------------------------------------------------------


def test_all_five_extreme_analytical_tools_and_rbac(monkeypatch, scored_districts):
    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    try:
        with SessionLocal() as session:
            _seed_hybrid_and_analytical_db(session, now)

        @contextmanager
        def _fake_db_ctx():
            with SessionLocal() as sess:
                yield sess

        monkeypatch.setattr(analytical_tools, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(hybrid_retriever, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(tools_mod, "get_source_status", lambda: "demo")
        monkeypatch.setattr(
            analytical_tools,
            "_fetch_live_stgnn_risk_map",
            lambda _sess: (
                {
                    "MH-03": {"risk_score": 0.42, "risk_level": "MEDIUM", "provenance": "local_onnx", "model": "stgnn"},
                    "MH-05": {"risk_score": 0.31, "risk_level": "MEDIUM", "provenance": "local_onnx", "model": "stgnn"},
                },
                "local_onnx",
            ),
        )
        monkeypatch.setattr(
            Neo4jGraphService,
            "run_query",
            staticmethod(
                lambda _cypher, params=None: [
                    {"neighbor_code": c}
                    for c in ("MH-03", "MH-05", "MH-07", "MH-21")
                    if c in set((params or {}).get("allowed_districts") or [])
                ]
            ),
        )
        monkeypatch.setattr(
            hybrid_retriever,
            "get_copilot_settings",
            lambda: CopilotSettings(COPILOT_EVIDENCE_INDEX_ENABLED=False, THESYS_API_KEY=None),
        )

        admin = CopilotPrincipal(username="dg_admin", role="DG State Admin")
        col_mh03 = CopilotPrincipal(username="collector_palghar", role="District Collector", district_code="MH-03")
        col_mh20 = CopilotPrincipal(username="collector_beed", role="District Collector", district_code="MH-20")
        div_konkan = CopilotPrincipal(username="div_konkan", role="Division Head", division="Konkan")

        # 1. compare_districts (Admin passes; Collector MH-03 denied on MH-05)
        cmp_ok = analytical_tools.compare_districts(["MH-03", "MH-05"], window_days=30, user_claims=admin)
        assert "error" not in cmp_ok
        cmp_data = cmp_ok["data"]
        assert cmp_data["comparison_count"] == 2
        codes_returned = [d["district_code"] for d in cmp_data["districts"]]
        assert codes_returned == ["MH-03", "MH-05"]
        assert cmp_data["districts"][0]["stgnn_provenance"] == "local_onnx"
        assert cmp_data["comparison_summary"]["composite_index_spread"] >= 0.0

        cmp_denied = analytical_tools.compare_districts(["MH-03", "MH-05"], window_days=30, user_claims=col_mh03)
        assert cmp_denied["error"] == "PERMISSION_DENIED"
        assert cmp_denied["status"] == "restricted"

        # 2. graph_spillover_analysis (Division Head Konkan keeps MH-03/MH-05, excludes MH-07/MH-21; Collector MH-03 denied on MH-04)
        sp_div = analytical_tools.graph_spillover_analysis("MH-04", user_claims=div_konkan)
        assert "error" not in sp_div
        sp_nbrs = {n["district_code"] for n in sp_div["data"]["neighbors"]}
        assert sp_nbrs == {"MH-03", "MH-05"}
        assert "MH-07" not in sp_nbrs and "MH-21" not in sp_nbrs

        sp_denied = analytical_tools.graph_spillover_analysis("MH-04", user_claims=col_mh03)
        assert sp_denied["error"] == "PERMISSION_DENIED"

        # 3. temporal_anomaly_drilldown (Collector MH-20 sees Beed spike; Collector MH-03 denied)
        ta_ok = analytical_tools.temporal_anomaly_drilldown("MH-20", window_days=14, user_claims=col_mh20)
        assert "error" not in ta_ok
        ta_data = ta_ok["data"]
        assert ta_data["district_code"] == "MH-20"
        assert ta_data["total_events"] >= 3
        assert len(ta_data["peak_inflection_days"]) >= 1
        assert any("crop insurance" in h["title"].lower() for h in ta_data["driving_headlines"])

        ta_denied = analytical_tools.temporal_anomaly_drilldown("MH-20", window_days=14, user_claims=col_mh03)
        assert ta_denied["error"] == "PERMISSION_DENIED"

        # 4. rebuttal_impact_audit (Collector MH-03 gets 100% SLA adherence; denied on MH-05)
        ra_ok = analytical_tools.rebuttal_impact_audit("MH-03", user_claims=col_mh03)
        assert "error" not in ra_ok
        ra_data = ra_ok["data"]
        assert ra_data["sla_adherence"]["refuted_tickets"] >= 1
        assert ra_data["sla_adherence"]["sla_adherence_pct"] >= 50.0
        assert ra_data["avg_delta_24h"] is not None and ra_data["avg_delta_24h"] > 0.0

        ra_denied = analytical_tools.rebuttal_impact_audit("MH-05", user_claims=col_mh03)
        assert ra_denied["error"] == "PERMISSION_DENIED"

        # 5. scheme_grievance_matrix (Admin gets Beed + Latur crop insurance matrix; Collector MH-20 denied on Latur)
        gm_ok = analytical_tools.scheme_grievance_matrix(
            "crop insurance", district_codes=["MH-20", "MH-13"], user_claims=admin
        )
        assert "error" not in gm_ok
        gm_data = gm_ok["data"]
        assert gm_data["district_count"] == 2
        assert gm_data["total_matching_events"] >= 4
        assert {r["district_code"] for r in gm_data["matrix"]} == {"MH-20", "MH-13"}

        gm_denied = analytical_tools.scheme_grievance_matrix(
            "crop insurance", district_codes=["MH-20", "MH-13"], user_claims=col_mh20
        )
        assert gm_denied["error"] == "PERMISSION_DENIED"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 4. Upstream 503 Comparative SSE Synthesis ("Palghar vs Raigad analysis")
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_palghar_vs_raigad_sse_upstream_503_admin_vs_collector_mh03(monkeypatch):
    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    try:
        with SessionLocal() as session:
            ids = _seed_hybrid_and_analytical_db(session, now)

        @contextmanager
        def _fake_db_ctx():
            with SessionLocal() as sess:
                yield sess

        async def _fast_audit(**_kwargs):
            return uuid.uuid4()

        test_settings = CopilotSettings(
            COPILOT_ENABLED=True,
            COPILOT_UI_ENGINE="c1",
            COPILOT_MEMORY_ENABLED=False,
            COPILOT_EVIDENCE_INDEX_ENABLED=True,
            THESYS_API_KEY="test-c1-key",
            OPENUI_COPILOT_GEMINI_API_KEY="test-gemini-key",
            COPILOT_TIMEOUT_SECONDS=2.0,
        )

        monkeypatch.setattr(copilot_router, "get_copilot_settings", lambda: test_settings)
        monkeypatch.setattr(hybrid_retriever, "get_copilot_settings", lambda: test_settings)
        monkeypatch.setattr(retrieval_tool, "get_copilot_settings", lambda: test_settings)
        monkeypatch.setattr(memory_mod, "get_copilot_settings", lambda: test_settings)

        monkeypatch.setattr(analytical_tools, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(hybrid_retriever, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(agent_tools_mod, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(subgraph_mod, "sync_db_context", _fake_db_ctx)
        monkeypatch.setattr(tools_mod, "get_source_status", lambda: "demo")
        monkeypatch.setattr(copilot_router, "record_agent_run", _fast_audit)
        monkeypatch.setattr(
            analytical_tools,
            "_fetch_live_stgnn_risk_map",
            lambda _sess: (
                {
                    "MH-03": {"risk_score": 0.41, "risk_level": "MEDIUM", "provenance": "local_onnx", "model": "stgnn"},
                    "MH-05": {"risk_score": 0.29, "risk_level": "MEDIUM", "provenance": "local_onnx", "model": "stgnn"},
                },
                "local_onnx",
            ),
        )
        monkeypatch.setattr(
            hybrid_retriever,
            "search_verified_evidence",
            lambda query, districts, limit: [
                {
                    "source_type": "canonical_events",
                    "source_id": ids["ev_palghar_water"],
                    "district_code": "MH-03",
                    "score": 0.91,
                    "text": "Palghar (MH-03) coastal drinking water supply review.",
                },
                {
                    "source_type": "canonical_events",
                    "source_id": ids["ev_raigad_water"],
                    "district_code": "MH-05",
                    "score": 0.89,
                    "text": "Raigad (MH-05) Alibag water pipeline augmentation.",
                },
            ],
        )
        monkeypatch.setattr(hybrid_retriever, "revalidate_evidence_hits", lambda hits, _d: hits)
        monkeypatch.setattr(Neo4jGraphService, "run_query", staticmethod(lambda _c, _p=None: []))

        # Simulate upstream HTTP 503 on BOTH Gemma and C1
        gemma_client = GemmaClient()
        gemma_client.settings = test_settings
        monkeypatch.setattr(copilot_router, "_gemma_client", gemma_client)

        async def fake_gemma_503(url, **kwargs):
            return httpx.Response(503, text="Upstream Gemma overloaded")

        monkeypatch.setattr(gemma_client._client, "post", fake_gemma_503)

        async def fake_c1_503(*_args, **_kwargs):
            req = httpx.Request("POST", "https://api.thesys.dev/v1/embed/chat/completions")
            resp = httpx.Response(503, request=req, text="C1 Upstream 503")
            raise httpx.HTTPStatusError("503 Service Unavailable", request=req, response=resp)

        monkeypatch.setattr(C1Client, "generate_ui", fake_c1_503)

        # Case A: Admin gets rich comparative synthesis + Card/DataTable/BarChart + [E#] citations + done (zero generic fallback)
        admin_user = TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN)
        req_admin = copilot_router.CopilotQueryRequest(query="Palghar vs Raigad analysis", language="en")
        resp_admin = await copilot_router.copilot_query(req_admin, current_user=admin_user)
        raw_admin = [chunk async for chunk in resp_admin.body_iterator]
        chunks_admin, done_admin = _parse_sse_events(raw_admin)

        assert len(chunks_admin) >= 1
        combined_admin = "\n".join(c.get("text", "") for c in chunks_admin)
        assert "Palghar" in combined_admin and "MH-03" in combined_admin
        assert "Raigad" in combined_admin and "MH-05" in combined_admin
        assert "<Card " in combined_admin
        assert "<DataTable " in combined_admin
        assert "<BarChart " in combined_admin
        assert "[E1]" in combined_admin
        assert "Data Summary:" not in combined_admin
        assert done_admin["fallback"] is False
        assert done_admin["abstained"] is False
        assert done_admin["validation_status"] == "verified"
        assert "compare_districts" in done_admin["tools_called"]
        assert "hybrid_retriever" in done_admin["tools_called"]
        ev_ids = {it["source_id"] for it in done_admin["evidence_pack"]["items"]}
        assert "MH-03" in ev_ids and "MH-05" in ev_ids

        # Case B: Collector Palghar (MH-03) gets RBAC refusal with ZERO MH-05 data leakage
        col_user = TokenData(
            username="collector_palghar",
            role=UserRole.DISTRICT_COLLECTOR,
            district_code="MH-03",
        )
        req_col = copilot_router.CopilotQueryRequest(query="Palghar vs Raigad analysis", language="en")
        resp_col = await copilot_router.copilot_query(req_col, current_user=col_user)
        raw_col = [chunk async for chunk in resp_col.body_iterator]
        chunks_col, done_col = _parse_sse_events(raw_col)

        combined_col = "\n".join(c.get("text", "") for c in chunks_col)
        assert "access denied" in combined_col.lower() or "access restricted" in combined_col.lower()
        assert "Raigad" not in combined_col
        assert "87.03" not in combined_col
        assert done_col["abstained"] is True
        assert done_col["validation_status"] == "abstained"
        assert done_col["tools_called"] == []
        assert done_col["evidence_pack"]["items"] == []
        assert done_col["view_spec"]["title"] == "Access Restricted"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 5. PII-Scrubbed RSI Trajectory Logging
# ---------------------------------------------------------------------------


def test_pii_scrubbed_rsi_trajectory_logging(monkeypatch, tmp_path):
    log_file = tmp_path / "trajectories" / "rsi.jsonl"

    # Disabled by default
    monkeypatch.delenv("COPILOT_TRAJECTORY_LOG_ENABLED", raising=False)
    monkeypatch.delenv("COPILOT_TRAJECTORY_LOG_PATH", raising=False)
    monkeypatch.setattr(
        trajectory_logger,
        "get_copilot_settings",
        lambda: CopilotSettings(COPILOT_TRAJECTORY_LOG_ENABLED=False, COPILOT_TRAJECTORY_LOG_PATH=str(log_file)),
    )
    disabled_res = trajectory_logger.log_trajectory(
        query="Test query",
        role="DG State Admin",
        scope="Statewide",
        plan={"mode": "fast_path"},
        tools_called=["compare_districts"],
        hybrid_citations=[],
        response="OK",
        latency_ms=12.5,
        validation_status="verified",
    )
    assert disabled_res is None
    assert not log_file.exists()

    # Enabled -> writes JSONL to tmp_path with email, phone, and Aadhaar redacted
    monkeypatch.setenv("COPILOT_TRAJECTORY_LOG_ENABLED", "true")
    monkeypatch.setenv("COPILOT_TRAJECTORY_LOG_PATH", str(log_file))
    written_path = trajectory_logger.log_trajectory(
        query="Contact officer@maharashtra.gov.in or +91 98765 43210, Aadhaar 1234 5678 9012 for MH-03.",
        role="District Collector",
        scope="MH-03",
        plan={"mode": "analytical_fast_path", "intent": "rebuttal_audit"},
        tools_called=["rebuttal_impact_audit", "hybrid_retriever"],
        hybrid_citations=[{"evidence_id": "E1", "source_table": "canonical_events", "source_id": "evt-1"}],
        response="Replied to citizen.help@gov.in and 9876543210; ref 9999-8888-7777.",
        latency_ms=84.321,
        validation_status="verified",
    )
    assert written_path == log_file
    assert log_file.is_file()

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert set(rec.keys()) == {
        "timestamp",
        "query",
        "role",
        "scope",
        "plan",
        "tools_called",
        "hybrid_citations",
        "response",
        "latency_ms",
        "validation_status",
    }
    assert "officer@maharashtra.gov.in" not in rec["query"]
    assert "98765" not in rec["query"]
    assert "1234 5678 9012" not in rec["query"]
    assert "[REDACTED_EMAIL]" in rec["query"]
    assert "[REDACTED_PHONE]" in rec["query"]
    assert "[REDACTED_AADHAAR]" in rec["query"]
    assert "citizen.help@gov.in" not in rec["response"]
    assert "9876543210" not in rec["response"]
    assert "9999-8888-7777" not in rec["response"]
    assert "[REDACTED_EMAIL]" in rec["response"]
    assert "[REDACTED_PHONE]" in rec["response"]
    assert "[REDACTED_AADHAAR]" in rec["response"]
    assert rec["role"] == "District Collector"
    assert rec["scope"] == "MH-03"
    assert rec["tools_called"] == ["rebuttal_impact_audit", "hybrid_retriever"]
    assert rec["validation_status"] == "verified"


# ---------------------------------------------------------------------------
# 6. Router -> hybrid_retrieve Celery Reranker Flag & Metadata Stamping
# ---------------------------------------------------------------------------


def _setup_router_reranker_test(
    monkeypatch,
    SessionLocal,
    ids: Dict[str, str],
    *,
    use_celery_reranker: bool,
    traj_file: Path,
):
    @contextmanager
    def _fake_db_ctx():
        with SessionLocal() as sess:
            yield sess

    async def _fast_audit(**_kwargs):
        return uuid.uuid4()

    test_settings = CopilotSettings(
        COPILOT_ENABLED=True,
        COPILOT_UI_ENGINE="deterministic",
        COPILOT_MEMORY_ENABLED=False,
        COPILOT_EVIDENCE_INDEX_ENABLED=True,
        COPILOT_USE_CELERY_RERANKER=use_celery_reranker,
        COPILOT_TRAJECTORY_LOG_ENABLED=True,
        COPILOT_TRAJECTORY_LOG_PATH=str(traj_file),
        COPILOT_TIMEOUT_SECONDS=2.0,
    )

    monkeypatch.setattr(copilot_router, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(hybrid_retriever, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(retrieval_tool, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(memory_mod, "get_copilot_settings", lambda: test_settings)
    monkeypatch.setattr(trajectory_logger, "get_copilot_settings", lambda: test_settings)
    monkeypatch.delenv("COPILOT_TRAJECTORY_LOG_ENABLED", raising=False)
    monkeypatch.delenv("COPILOT_TRAJECTORY_LOG_PATH", raising=False)

    monkeypatch.setattr(analytical_tools, "sync_db_context", _fake_db_ctx)
    monkeypatch.setattr(hybrid_retriever, "sync_db_context", _fake_db_ctx)
    monkeypatch.setattr(agent_tools_mod, "sync_db_context", _fake_db_ctx)
    monkeypatch.setattr(subgraph_mod, "sync_db_context", _fake_db_ctx)
    monkeypatch.setattr(tools_mod, "get_source_status", lambda: "demo")
    monkeypatch.setattr(copilot_router, "record_agent_run", _fast_audit)
    monkeypatch.setattr(
        analytical_tools,
        "_fetch_live_stgnn_risk_map",
        lambda _sess: (
            {
                "MH-03": {"risk_score": 0.41, "risk_level": "MEDIUM", "provenance": "local_onnx", "model": "stgnn"},
                "MH-05": {"risk_score": 0.29, "risk_level": "MEDIUM", "provenance": "local_onnx", "model": "stgnn"},
            },
            "local_onnx",
        ),
    )
    monkeypatch.setattr(
        hybrid_retriever,
        "search_verified_evidence",
        lambda query, districts, limit: [
            {
                "source_type": "canonical_events",
                "source_id": ids["ev_palghar_water"],
                "district_code": "MH-03",
                "score": 0.91,
                "text": "Palghar (MH-03) coastal drinking water supply review.",
            },
            {
                "source_type": "canonical_events",
                "source_id": ids["ev_raigad_water"],
                "district_code": "MH-05",
                "score": 0.89,
                "text": "Raigad (MH-05) Alibag water pipeline augmentation.",
            },
        ],
    )
    monkeypatch.setattr(hybrid_retriever, "revalidate_evidence_hits", lambda hits, _d: hits)
    monkeypatch.setattr(Neo4jGraphService, "run_query", staticmethod(lambda _c, _p=None: []))


@pytest.mark.asyncio
async def test_router_celery_reranker_enabled_forwards_flag_and_stamps_metadata(monkeypatch, tmp_path):
    from eureka.processor import onnx_reranker

    assert CopilotSettings().COPILOT_USE_CELERY_RERANKER is True

    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    traj_file = tmp_path / "traj_reranker_on.jsonl"
    try:
        with SessionLocal() as session:
            ids = _seed_hybrid_and_analytical_db(session, now)

        _setup_router_reranker_test(
            monkeypatch,
            SessionLocal,
            ids,
            use_celery_reranker=True,
            traj_file=traj_file,
        )

        forwarded_flags: List[bool] = []
        celery_queues: List[str] = []
        orig_hybrid_retrieve = hybrid_retriever.hybrid_retrieve

        def _spy_hybrid_retrieve(*args, **kwargs):
            forwarded_flags.append(bool(kwargs.get("use_celery_reranker")))
            return orig_hybrid_retrieve(*args, **kwargs)

        monkeypatch.setattr(copilot_router, "hybrid_retrieve", _spy_hybrid_retrieve)
        monkeypatch.setattr(onnx_reranker, "has_local_onnx_reranker_runtime", lambda *_a, **_kw: False)
        monkeypatch.setenv("RERANKER_ENABLED", "true")
        monkeypatch.setenv("RERANKER_CELERY_ENABLED", "true")

        def _fake_apply_async(*, args, kwargs=None, queue=None, **_extra):
            celery_queues.append(str(queue))
            docs = args[1]

            class _FakeAsyncResult:
                def get(self, timeout=None):
                    return {
                        "scores": [0.95 - (0.01 * idx) for idx in range(len(docs))],
                        "reranker_used": True,
                        "provenance": "local_onnx",
                        "model": "bge-reranker-v2-m3-onnx",
                    }

            return _FakeAsyncResult()

        monkeypatch.setattr(onnx_reranker.rerank_candidates_local_onnx_task, "apply_async", _fake_apply_async)

        admin_user = TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN)
        for query in ("Palghar vs Raigad analysis", "Palghar rebuttal impact audit"):
            req = copilot_router.CopilotQueryRequest(query=query, language="en")
            resp = await copilot_router.copilot_query(req, current_user=admin_user)
            raw_events = [chunk async for chunk in resp.body_iterator]
            _chunks, done = _parse_sse_events(raw_events)
            assert done["reranker_used"] is True
            assert done["reranker_model"] == "bge-reranker-v2-m3-onnx"

        assert forwarded_flags == [True, True]
        assert celery_queues == ["ml_inference", "ml_inference"]

        traj_rows = [json.loads(line) for line in traj_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(traj_rows) == 2
        for row in traj_rows:
            assert row["reranker_used"] is True
            assert row["reranker_model"] == "bge-reranker-v2-m3-onnx"
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_router_celery_reranker_disabled_uses_rrf_fallback(monkeypatch, tmp_path):
    from eureka.processor import onnx_reranker

    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    traj_file = tmp_path / "traj_reranker_off.jsonl"
    try:
        with SessionLocal() as session:
            ids = _seed_hybrid_and_analytical_db(session, now)

        _setup_router_reranker_test(
            monkeypatch,
            SessionLocal,
            ids,
            use_celery_reranker=False,
            traj_file=traj_file,
        )

        forwarded_flags: List[bool] = []
        orig_hybrid_retrieve = hybrid_retriever.hybrid_retrieve

        def _spy_hybrid_retrieve(*args, **kwargs):
            forwarded_flags.append(bool(kwargs.get("use_celery_reranker")))
            return orig_hybrid_retrieve(*args, **kwargs)

        monkeypatch.setattr(copilot_router, "hybrid_retrieve", _spy_hybrid_retrieve)
        monkeypatch.setattr(onnx_reranker, "has_local_onnx_reranker_runtime", lambda *_a, **_kw: False)
        monkeypatch.setenv("RERANKER_ENABLED", "true")
        monkeypatch.setenv("RERANKER_CELERY_ENABLED", "true")

        def _fail_apply_async(*_args, **_kwargs):
            raise AssertionError("Celery ml_inference reranker must not be dispatched when COPILOT_USE_CELERY_RERANKER=False")

        monkeypatch.setattr(onnx_reranker.rerank_candidates_local_onnx_task, "apply_async", _fail_apply_async)

        admin_user = TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN)
        for query in ("Palghar vs Raigad analysis", "Palghar rebuttal impact audit"):
            req = copilot_router.CopilotQueryRequest(query=query, language="en")
            resp = await copilot_router.copilot_query(req, current_user=admin_user)
            raw_events = [chunk async for chunk in resp.body_iterator]
            _chunks, done = _parse_sse_events(raw_events)
            assert done["reranker_used"] is False
            assert done["reranker_model"] is None

        assert forwarded_flags == [False, False]

        traj_rows = [json.loads(line) for line in traj_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(traj_rows) == 2
        for row in traj_rows:
            assert row["reranker_used"] is False
            assert "reranker_model" not in row
    finally:
        engine.dispose()


@pytest.mark.parametrize("case_id,title", [
    ("Q100-SR-02", "Kharif crop insurance grievance"),
    ("Q100-SR-04", "PM‑KISAN payment grievance"),
    ("Q100-SR-08", "Jal Jeevan Mission water complaint"),
])
@pytest.mark.parametrize("available", [True, False])
@pytest.mark.asyncio
async def test_named_scheme_matrix_sse_contract(monkeypatch, tmp_path, case_id, title, available):
    monkeypatch.syspath_prepend(str(BACKEND_ROOT / "evals"))
    from run_live_questionnaire_eval import (
        load_questionnaire_dataset, assemble_sse_response, parse_sse_lines, score_case_result,
    )
    case = next(c for c in load_questionnaire_dataset() if c["id"] == case_id)
    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)

    @contextmanager
    def db():
        with SessionLocal() as session:
            yield session

    try:
        with SessionLocal() as session:
            for headline in ([title] if available else []) + ["Development scheme grievance across Maharashtra जल वार"]:
                session.add(CanonicalEvent(
                    id=uuid.uuid4(), title=headline, summary=headline,
                    primary_language=DetectedLanguage.ENGLISH, district_code="MH-03",
                    district_name="Palghar", department_name="Department",
                    status=CanonicalEventStatus.APPROVED, verification_status=VerificationStatus.VERIFIED,
                    first_detected_at=now, last_updated_at=now, sentiment_score=-0.5,
                ))
            session.commit()
        monkeypatch.setattr(analytical_tools, "sync_db_context", db)
        decoy = {"district_code": "MH-03", "title": "Development scheme grievance across Maharashtra जल वार", "snippet": "Unrelated"}
        other_district = {**decoy, "district_code": "MH-07", "title": title}
        def retrieve(*args, **kwargs):
            return {"hits": [decoy, other_district], "provenance": "rrf_fallback"}
        monkeypatch.setattr(hybrid_retriever, "hybrid_retrieve", retrieve)
        monkeypatch.setattr(copilot_router, "hybrid_retrieve", retrieve)
        officer = CopilotPrincipal(username="collector", role="District Collector", district_code="MH-03")
        result = analytical_tools.scheme_grievance_matrix(case["query"], user_claims=officer)
        assert result["data"]["total_matching_events"] == int(available)
        assert result["data"]["hits"] == []
        assert {row["district_code"] for row in result["data"]["matrix"]} == ({"MH-03"} if available else set())
        settings = CopilotSettings(COPILOT_ENABLED=True, COPILOT_UI_ENGINE="deterministic",
            COPILOT_MEMORY_ENABLED=False, COPILOT_MEMORY_SQLITE_PATH=str(tmp_path / "mem.sqlite"))
        monkeypatch.setattr(copilot_router, "get_copilot_settings", lambda: settings)
        monkeypatch.setattr(memory_mod, "get_copilot_settings", lambda: settings)
        monkeypatch.setattr(memory_mod, "_memory_manager", None)
        async def audit(**kwargs):
            return uuid.uuid4()
        monkeypatch.setattr(copilot_router, "record_agent_run", audit)
        # Statewide request sees the authentic event and may see the matching hit in MH-07.
        # Use only unrelated hits for this stream to test the router's separate retrieval.
        monkeypatch.setattr(hybrid_retriever, "hybrid_retrieve", lambda *a, **kw: {"hits": [decoy]})
        monkeypatch.setattr(copilot_router, "hybrid_retrieve", lambda *a, **kw: {"hits": [decoy]})
        response = await copilot_router.copilot_query(
            copilot_router.CopilotQueryRequest(query=case["query"], language=case["language"]),
            current_user=TokenData(username="admin", role=UserRole.DG_STATE_ADMIN),
        )
        raw = "".join([chunk async for chunk in response.body_iterator])
        assembled = assemble_sse_response(parse_sse_lines(raw.splitlines()))
        scored = score_case_result(case, response_text=assembled["response_text"],
            done_meta=assembled["done"], status_code=response.status_code, saw_done=assembled["saw_done"])
        assert scored["passed"] is available, scored["failure_reasons"]
        assert scored["rbac_passed"]
        if not available:
            assert not assembled["done"]["evidence_pack"]["items"]
        assert "Unrelated" not in json.dumps(assembled["done"]["evidence_pack"])
    finally:
        engine.dispose()
