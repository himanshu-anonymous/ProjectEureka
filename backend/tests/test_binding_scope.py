"""Binding must respect reviewer decisions and district boundaries."""

import pytest

from eureka.irf_binding.engine import SemIfOpenJevBindingEngine
from eureka.models.enums import BindingDecisionType
from pipeline_db import PipelineDb, canonical_event, normalized_record, raw_event

SUMMARY = "flood relief camp opened in the district today for families"
SIMILAR = "today flood relief camp opened in the district for families"


def _bind(event_values, text=SIMILAR, **metadata):
    db = PipelineDb()
    event = db.add(canonical_event(summary=SUMMARY, **event_values))
    raw = db.add(raw_event(text, **metadata))
    with db.context() as session:
        record = normalized_record(raw)
        session.add(record)
        session.flush()
        bound, decision = SemIfOpenJevBindingEngine.bind_record(session, record)
        return event, bound, decision


@pytest.mark.parametrize("status", ["approved", "overridden"])
def test_similar_article_keeps_a_reviewed_status(status):
    event, bound, decision = _bind({"status": status, "verification_status": "VERIFIED"}, district_code="MH-01")

    assert bound.id == event.id
    assert decision.decision_type == BindingDecisionType.NEEDS_HUMAN_REVIEW
    assert (bound.status, bound.verification_status) == (status, "VERIFIED")


def test_similar_article_still_reopens_an_unreviewed_event():
    _, bound, _ = _bind({"status": "draft"}, district_code="MH-01")
    assert bound.status == "pending_review"


@pytest.mark.parametrize("metadata", [{"district_code": "MH-05"}, {}])
@pytest.mark.parametrize("text", [SUMMARY, SIMILAR])
def test_article_never_joins_another_districts_event(metadata, text):
    event, bound, _ = _bind({"district_code": "MH-01"}, text, **metadata)
    assert bound.id != event.id
    assert bound.district_code == metadata.get("district_code")


def test_event_without_a_district_can_still_gain_one():
    event, bound, _ = _bind({"district_code": None}, SUMMARY, district_code="MH-05")
    assert (bound.id, bound.district_code) == (event.id, "MH-05")
