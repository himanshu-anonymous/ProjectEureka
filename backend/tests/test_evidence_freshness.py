"""Dense search must cite the same version that was embedded."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from eureka.copilot import evidence_index as index, hybrid_retriever as hybrid
from eureka.models.orm import FactCheckTicket
from pipeline_db import PipelineDb, canonical_event


PUBLISHED = datetime(2020, 3, 4, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    monkeypatch.setattr(index, "sync_db_context", database.context)
    return database


def payload(row, text, district="MH-01"):
    return index._canonical_point(row.__tablename__, row.id, district, text, PUBLISHED)[1]


def test_dense_search_only_uses_current_statewide_version(db, monkeypatch):
    event = db.add(canonical_event(
        title="Release", summary="New date", district_code=None, last_updated_at=PUBLISHED,
        status="approved", verification_status="VERIFIED",
    ))
    old = payload(event, "Release\nOld date", index.STATEWIDE)
    current = payload(event, "Release\nNew date", index.STATEWIDE)
    response = MagicMock()
    response.json.return_value = {"result": [
        {"payload": old, "score": 0.99},
        {"payload": {**current, "content_hash": old["content_hash"]}, "score": 0.95},
        {"payload": {**current, "text": old["text"]}, "score": 0.90},
        {"payload": current, "score": 0.80},
    ]}
    client = MagicMock()
    client.return_value.__enter__.return_value.post.return_value = response
    monkeypatch.setattr(index.httpx, "Client", client)
    monkeypatch.setattr(index, "_collection_url", lambda: "http://offline.invalid")
    monkeypatch.setattr(index, "_headers", lambda: {})
    monkeypatch.setattr(index, "_embed", lambda query: [0.1])
    monkeypatch.setattr(index, "_ensure_collection", lambda size: None)

    def search(statewide):
        hits, status = hybrid._retrieve_channel_dense(
            "date", {"MH-01"}, ["date"], 10, "today", use_dense=True, include_statewide=statewide,
        )
        assert status == "ok"
        return hits

    assert search(False) == []
    hit, = search(True)
    assert hit["channel_score"] == 0.80
    assert hit["text"] == current["text"]
    assert hit["snippet"] == "Release New date"
    assert hit["as_of"] == PUBLISHED.isoformat()
    assert hit["district_code"] is None


def test_changed_ticket_resolution_cannot_inherit_current_metadata(db):
    event = db.add(canonical_event(status="approved", verification_status="VERIFIED"))
    ticket = db.add(FactCheckTicket(
        canonical_event_id=event.id, claim_text="Claim", resolution_notes="Corrected",
        event_timestamp=PUBLISHED, status="REFUTED",
    ))
    stale = payload(ticket, "Claim\nRetracted")
    fresh = payload(ticket, "Claim\nCorrected")
    result = index.revalidate_evidence_hits([stale, fresh], ["MH-01"])
    assert [hit["text"] for hit in result] == ["Claim\nCorrected"]
    assert "as_of" not in stale
    assert index.revalidate_evidence_hits([fresh], ["MH-02"]) == []


def test_reject_unverifiable_or_moved_points(db):
    event = db.add(canonical_event(status="approved", verification_status="VERIFIED"))
    hit = payload(event, "t\ns")
    no_hash = hit.copy()
    del no_hash["content_hash"]
    moved = {**hit, "district_code": "MH-02"}
    assert index.revalidate_evidence_hits([no_hash, moved], ["MH-01", "MH-02"]) == []
    event.verification_status = "UNVERIFIED"
    db.add(event)
    assert index.revalidate_evidence_hits([hit], ["MH-01"]) == []


def test_fusion_keeps_dense_excerpt_and_metadata_together():
    dense = {"source_type": "canonical_events", "source_id": "1", "channel": "dense",
             "text": "Corrected", "snippet": "Corrected", "as_of": "today", "district_code": None}
    graph = {**dense, "channel": "graph", "text": "Longer stale version", "snippet": "Stale",
             "as_of": "yesterday", "district_code": "MH-01"}
    hit, = hybrid.fuse_rrf_candidates({"dense": [dense], "graph": [graph]})
    assert (hit["text"], hit["snippet"], hit["district_code"]) == ("Corrected", "Corrected", None)
