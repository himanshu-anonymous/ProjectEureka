"""Window scoring must recognise the values the pipeline actually stores."""

import uuid
from datetime import datetime, timezone

import pytest

from eureka.core.exceptions import DataValidationError
from eureka.models.orm import EventSourceLink, FactCheckTicket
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


def test_no_rumours_still_refuses_to_score():
    db = PipelineDb()
    db.add(canonical_event(sentiment_label="neutral"))
    with db.session() as session, pytest.raises(DataValidationError, match="total_events > 0"):
        CompositeScoringEngine.compute_window_scores(session)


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
