"""Offline regression tests for named schemes and their cited excerpts."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eureka.copilot import analytical_tools as matrix, hybrid_retriever
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.tools import CopilotPrincipal
from eureka.models.orm import CanonicalEvent, FactCheckTicket


@pytest.fixture
def collector():
    return CopilotPrincipal(username="collector", role="District Collector", district_code="MH-03")


@pytest.mark.parametrize("query,source", [
    ("पीक विमा।", "PMFBY"),
    ("PM-KISAN", "।पीएम किसान॥"),
    ("॥जल जीवन मिशन।", "JJM।"),
    ("फसल बीमा॥", "।खरीप पीक विमा।"),
])
def test_danda_separates_scheme_names(query, source):
    pattern = matrix.scheme_topic_pattern(query)
    assert pattern and pattern.search(source)


@pytest.mark.parametrize("word", ["पीक विमासाठी", "पीक विमां", "अपीक विमा", "JJM२", "PM-KISANX"])
def test_partial_words_do_not_select_a_scheme(word):
    assert matrix.scheme_topic_pattern(word) is None


def test_multi_scheme_matrix_counts_union_once_and_cites_source(monkeypatch, collector):
    engine = create_engine("sqlite:///:memory:")
    CanonicalEvent.__table__.create(engine)
    FactCheckTicket.__table__.create(engine)
    sessions = sessionmaker(engine)
    now = datetime.now(timezone.utc)

    def event(title, district="MH-03"):
        return CanonicalEvent(title=title, summary="Grievance", district_code=district,
                              first_detected_at=now, last_updated_at=now)

    with sessions.begin() as session:
        unrelated = event("Unrelated grievance")
        session.add_all([event("PMFBY"), event("पीएम किसान।"), event("PMFBY and PM-KISAN"),
                         event("JJM"), event("PMFBY", "MH-07"), unrelated])
        session.add(FactCheckTicket(canonical_event=unrelated, claim_text="PM-KISAN", event_timestamp=now))
    source = "Background " * 60 + "पीएम किसान। Payment delay " + "more " * 80
    hit = {"source_id": "payment", "district_code": "MH-03", "title": "Update",
           "text": source, "snippet": "Background ..."}
    hits = [hit, {**hit, "district_code": "MH-07"}, {**hit, "text": "JJM", "snippet": "PMFBY"}]
    monkeypatch.setattr(matrix, "sync_db_context", sessions)
    monkeypatch.setattr(hybrid_retriever, "hybrid_retrieve", lambda *a, **kw: {"hits": hits})
    try:
        result = matrix.scheme_grievance_matrix("PM-KISAN and crop insurance", user_claims=collector)
    finally:
        engine.dispose()

    data = result["data"]
    assert data["total_matching_events"] == 3
    row, = data["matrix"]
    assert row["district_code"] == "MH-03"
    assert row["open_rumor_tickets"] == row["hybrid_hit_count"] == 1
    match, = data["hits"]
    assert match["text"] == source
    assert "पीएम किसान" in match["snippet"] == row["top_snippet"]
    assert len(match["snippet"]) <= 286
    assert hit["snippet"] == "Background ..."
    pack = build_evidence_pack_from_tool_data("scheme_grievance_matrix", result, scope=collector.role)
    assert [(i.source_id, i.value) for i in pack.items if i.metric == "text_snippet"] == [
        ("payment", match["snippet"])
    ]


def test_hit_fields_cannot_form_a_scheme_across_boundaries():
    pattern = matrix.scheme_topic_pattern("crop insurance, JJM and PM-KISAN")
    split = {"district_code": "MH-03", "title": "Crop", "snippet": "insurance"}
    legacy = {"district_code": "MH-03", "snippet": "जल जीवन मिशन।"}
    assert matrix.matching_scheme_hits([split, legacy], pattern, ["MH-03"]) == [legacy]


def test_multi_scheme_denies_mixed_scope_before_retrieval(monkeypatch, collector):
    def unexpected(*args, **kwargs):
        pytest.fail("unauthorized request reached a data source")

    monkeypatch.setattr(hybrid_retriever, "hybrid_retrieve", unexpected)
    monkeypatch.setattr(matrix, "sync_db_context", unexpected)
    result = matrix.scheme_grievance_matrix("JJM and PMFBY", ["MH-03", "MH-07"], collector)
    assert result["error"] == "PERMISSION_DENIED"
    assert "data" not in result


def test_failed_ticket_query_discards_events_already_read(monkeypatch, collector):
    engine = create_engine("sqlite:///:memory:")
    CanonicalEvent.__table__.create(engine)
    now = datetime.now(timezone.utc)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(CanonicalEvent(title="PMFBY", summary="Grievance", district_code="MH-03",
                                   first_detected_at=now, last_updated_at=now))
    monkeypatch.setattr(matrix, "sync_db_context", sessions)
    monkeypatch.setattr(hybrid_retriever, "hybrid_retrieve", lambda *a, **kw: {"hits": []})
    try:
        result = matrix.scheme_grievance_matrix("crop insurance", user_claims=collector)
    finally:
        engine.dispose()
    assert result["source_status"] == "unavailable"
    assert result["data"]["total_matching_events"] == 0
