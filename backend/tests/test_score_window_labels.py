"""Window scoring must recognise the values the pipeline actually stores."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from eureka.models.orm import EventSourceLink, FactCheckTicket, PillarScoreSnapshot
from eureka.scoring.scoring_engine import CompositeScoringEngine
from pipeline_db import PipelineDb, canonical_event, normalized_record, raw_event


@pytest.fixture(autouse=True)
def _allow_sqlite(monkeypatch):
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)


def test_verified_events_and_both_label_casings_are_counted():
    db = PipelineDb()
    events = [
        canonical_event(sentiment_label="negative", verification_status="VERIFIED"),
        canonical_event(sentiment_label="Negative"),
        canonical_event(sentiment_label="positive"),
        canonical_event(sentiment_label="neutral"),
    ]
    db.add(*events, FactCheckTicket(
        id=uuid.uuid4(), canonical_event_id=events[0].id, claim_text="c", is_rumor=True,
        event_timestamp=datetime.now(timezone.utc), refuted_within_sla_90m=True, status="REFUTED",
    ))

    with db.session() as session:
        snapshot = CompositeScoringEngine.compute_window_scores(session)

    counts = snapshot.calculation_metadata
    assert (counts["verified_events"], counts["negative_events"], counts["positive_events"]) == (1, 2, 1)
    assert snapshot.sentiment_score == 0.25
    assert snapshot.crisis_sla_score == 0.375


def test_a_day_without_rumours_gives_a_labelled_partial_score():
    db = PipelineDb()
    db.add(canonical_event(sentiment_label="positive", verification_status="VERIFIED"), canonical_event(sentiment_label="neutral"))

    with db.session() as session:
        snapshot = CompositeScoringEngine.compute_window_scores(session)

    assert snapshot.volume_score is None
    assert snapshot.total_composite_score == pytest.approx((0.35 * 0.5 + 0.30 * 0.75) / 0.65, abs=1e-6)
    details = snapshot.calculation_metadata
    assert (details["score_status"], details["missing_pillars"]) == ("partial", ["p1_response_velocity_sla"])


def test_sample_tickets_never_count_as_answered_rumours():
    db = PipelineDb()
    event = canonical_event(sentiment_label="neutral")
    db.add(event, FactCheckTicket(
        id=uuid.uuid4(), canonical_event_id=event.id, claim_text="c", is_rumor=True, origin="demo",
        event_timestamp=datetime.now(timezone.utc), refuted_within_sla_90m=True, status="REFUTED",
    ))
    with db.session() as session:
        assert CompositeScoringEngine.compute_window_scores(session).volume_score is None


def test_no_events_saves_nothing_and_does_not_retry(monkeypatch):
    from eureka.tasks import scoring_tasks

    db = PipelineDb()
    monkeypatch.setattr(scoring_tasks, "sync_db_context", db.context)
    assert scoring_tasks.calculate_composite_index_task.run()["status"] == "no_score"
    assert db.all(select(PillarScoreSnapshot)) == []


@pytest.mark.parametrize("scope", [None, "MH-03"])
def test_releases_are_searchable_but_do_not_change_window_scores(scope):
    from eureka.ingestion.mahasamvad import APPROVED_BY

    db = PipelineDb()
    incident = canonical_event(district_code="MH-03", sentiment_label="negative")
    db.add(incident, FactCheckTicket(
        id=uuid.uuid4(), canonical_event_id=incident.id, claim_text="c", is_rumor=True,
        event_timestamp=datetime.now(timezone.utc), refuted_within_sla_90m=True, status="REFUTED",
    ))
    with db.session() as session:
        before = CompositeScoringEngine.compute_window_scores(session, district_code=scope)

    for district in ("MH-03", None):
        raw = raw_event()
        record = normalized_record(raw)
        release = canonical_event(
            district_code=district, verification_status="VERIFIED", sentiment_label="positive"
        )
        db.add(raw, record, release, EventSourceLink(
            canonical_event_id=release.id, normalized_record_id=record.id,
            bound_by=APPROVED_BY, similarity_score=1.0,
        ))

    with db.session() as session:
        after = CompositeScoringEngine.compute_window_scores(session, district_code=scope)
    assert after.calculation_metadata == before.calculation_metadata
    assert after.total_composite_score == before.total_composite_score
