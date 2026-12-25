"""Outbox projection must not erase graph data or give up during a Neo4j outage."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from neo4j.exceptions import AuthError, ServiceUnavailable, SessionExpired
from sqlalchemy import select

from eureka.conclusion import outbox_worker
from eureka.models.orm import OutboxEvent
from pipeline_db import PipelineDb


def _event(payload, minute=0):
    return OutboxEvent(
        id=uuid.uuid4(), aggregate_type="CanonicalEvent", aggregate_id="event-1", event_type="UPDATED",
        payload=payload, status="PENDING", retry_count=0,
        created_at=datetime.now(timezone.utc) + timedelta(minutes=minute),
    )


class Graph:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def run_query(self, query, parameters=None):
        self.calls.append((query, parameters))
        if self.error:
            raise self.error
        return []


def _written_properties(payload):
    graph = Graph()
    outbox_worker.Neo4jOutboxProjector(graph).project_event(_event(payload))
    query, parameters = graph.calls[0]
    before_create, _, after = query.partition("ON CREATE SET")
    assert "SET" not in before_create
    assert after.strip().splitlines()[1:] and "SET e += $properties" in after
    return parameters["properties"]


def test_signoff_payload_does_not_touch_event_text_or_status():
    assert _written_properties({"ticket_id": "t", "district_code": "MH-01", "action": "authorize"}) == {}


def test_sentiment_update_keeps_verification_and_writes_sentiment():
    payload = {"title": "T", "status": "approved", "sentiment_label": "negative", "sentiment_score": -0.8}
    assert _written_properties(payload) == payload


@pytest.fixture
def worker(monkeypatch):
    db = PipelineDb()
    clock = [1000.0]
    graph = Graph()
    monkeypatch.setattr(outbox_worker, "sync_db_context", db.context)
    monkeypatch.setattr(outbox_worker.Neo4jOutboxProjector.__init__, "__defaults__", (graph,))
    monkeypatch.setattr(outbox_worker, "time", SimpleNamespace(monotonic=lambda: clock[0]), raising=False)
    monkeypatch.setattr(outbox_worker, "_outage_delay", 0.0, raising=False)
    monkeypatch.setattr(outbox_worker, "_resume_at", 0.0, raising=False)
    return db, graph, clock


@pytest.mark.parametrize("error", [ServiceUnavailable("down"), SessionExpired("down"), AuthError("rotated")])
def test_outage_does_not_use_up_attempts(worker, error):
    db, graph, clock = worker
    db.add(_event({"title": "a"}), _event({"title": "b"}, minute=1))
    graph.error = error

    for _ in range(20):
        assert outbox_worker.process_pending_outbox_batch() == 0
        clock[0] += 600

    rows = db.all(select(OutboxEvent))
    assert {(row.status, row.retry_count) for row in rows} == {("PENDING", 0)}
    assert len(graph.calls) == 20

    graph.error = None
    assert outbox_worker.process_pending_outbox_batch() == 2


def test_outage_backs_off_up_to_the_cap(worker):
    db, graph, clock = worker
    db.add(_event({"title": "a"}))
    graph.error = ServiceUnavailable("down")

    for _ in range(600):
        outbox_worker.process_pending_outbox_batch()
        clock[0] += 1

    cap = outbox_worker.settings.OUTBOX_OUTAGE_MAX_BACKOFF_SECONDS
    assert 600 / cap <= len(graph.calls) <= 600 / cap + 5


def test_a_bad_row_still_fails_after_its_attempts(worker):
    db, graph, _ = worker
    db.add(_event({"title": "a"}))
    graph.error = ValueError("bad row")

    for _ in range(outbox_worker.settings.OUTBOX_MAX_RETRIES):
        outbox_worker.process_pending_outbox_batch()

    assert db.all(select(OutboxEvent))[0].status == "FAILED"
