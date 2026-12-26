"""Recovery queries on PostgreSQL. Needs a disposable database in EUREKA_TEST_POSTGRES_URL."""

import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from eureka.conclusion import outbox_worker
from eureka.copilot import evidence_index
from eureka.models.enums import AggregateType, OutboxEventStatus, SourceLane
from eureka.models.orm import (
    Base,
    ExtractionCheckpoint,
    IngestionRun,
    NormalizedRecord,
    OutboxEvent,
    RawEvent,
    SourceRegistry,
)
from eureka.tasks import irf_tasks

URL = os.getenv("EUREKA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="EUREKA_TEST_POSTGRES_URL is not set")


@pytest.fixture
def engine(monkeypatch):
    schema = f"pipeline_test_{uuid.uuid4().hex[:8]}"
    admin = create_engine(URL)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(URL, connect_args={"options": f"-csearch_path={schema},public"})
    # The search path also shows any tables in public, which would otherwise be used instead of new ones.
    Base.metadata.create_all(engine, checkfirst=False)

    @contextmanager
    def session_context():
        with Session(engine) as session:
            yield session

    for module in (irf_tasks, outbox_worker, evidence_index):
        monkeypatch.setattr(module, "sync_db_context", session_context)
    monkeypatch.setattr(outbox_worker, "_resume_at", 0.0)
    monkeypatch.setattr(outbox_worker, "_outage_delay", 0.0)
    yield engine
    engine.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    admin.dispose()


def _outbox(session, count):
    start = datetime.now(timezone.utc)
    for index in range(count):
        session.add(OutboxEvent(
            id=uuid.uuid4(), aggregate_type=AggregateType.DISTRICT, aggregate_id=f"MH-{index:02d}",
            event_type="CREATED", payload={}, status=OutboxEventStatus.PENDING,
            created_at=start + timedelta(seconds=index),
        ))
    session.commit()


def _raw_event(run, age):
    return RawEvent(
        id=uuid.uuid4(), ingestion_run_id=run.id, source_id=run.source_id, lane=SourceLane.LANE_1_API_GOV,
        payload_hash=uuid.uuid4().hex, raw_content="text", raw_metadata={},
        ingested_at=datetime.now(timezone.utc) - age,
    )


def test_an_outage_keeps_finished_rows_and_leaves_the_rest_pending(engine, monkeypatch):
    with Session(engine) as session:
        _outbox(session, 3)
    seen = []

    def project(_self, event):
        seen.append(event.aggregate_id)
        if len(seen) == 2:
            raise ConnectionError("neo4j down")

    monkeypatch.setattr(outbox_worker.Neo4jOutboxProjector, "project_event", project)
    monkeypatch.setattr(outbox_worker, "_is_outage", lambda exc: isinstance(exc, ConnectionError))
    assert outbox_worker.process_pending_outbox_batch() == 1
    with Session(engine) as session:
        rows = session.execute(select(OutboxEvent.status, OutboxEvent.retry_count).order_by(OutboxEvent.created_at)).all()
    assert [row[0] for row in rows] == [OutboxEventStatus.PROCESSED] + [OutboxEventStatus.PENDING] * 2
    assert all(row[1] == 0 for row in rows)


def test_two_workers_never_project_the_same_row(engine, monkeypatch):
    with Session(engine) as session:
        _outbox(session, 6)
    seen, both_hold_rows = [], threading.Barrier(2, timeout=10)
    first_call = threading.local()

    def project(_self, event):
        if not getattr(first_call, "done", False):
            first_call.done = True
            both_hold_rows.wait()
        seen.append(event.aggregate_id)

    monkeypatch.setattr(outbox_worker.Neo4jOutboxProjector, "project_event", project)
    workers = [threading.Thread(target=outbox_worker.process_pending_outbox_batch, args=(3,)) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)
    assert sorted(seen) == [f"MH-{index:02d}" for index in range(6)]


def test_the_sweeper_picks_only_unbound_events_in_its_window(engine, monkeypatch):
    with Session(engine) as session:
        source = SourceRegistry(id=uuid.uuid4(), name="s", lane=SourceLane.LANE_1_API_GOV, base_url="x", config_json={})
        session.add(source)
        session.flush()
        run = IngestionRun(id=uuid.uuid4(), source_id=source.id)
        session.add(run)
        session.flush()
        lost, fresh, old, bound = (_raw_event(run, age) for age in (
            timedelta(hours=1), timedelta(minutes=1), timedelta(days=30), timedelta(hours=1)))
        session.add_all([lost, fresh, old, bound])
        session.flush()
        session.add(NormalizedRecord(
            id=uuid.uuid4(), raw_event_id=bound.id, title="t", cleaned_text="t", detected_language="en",
            script="Latin", normalized_timestamp=datetime.now(timezone.utc), entities={}, claims=[],
        ))
        session.commit()
        expected = str(lost.id)
    sent = []
    monkeypatch.setattr(irf_tasks.normalize_and_bind_task, "apply_async", lambda args, **_k: sent.append(args[0]))
    assert irf_tasks.redispatch_unbound_events_task()["redispatched"] == 1
    assert sent == [expected]


def test_the_evidence_cursor_survives_a_round_trip(engine):
    cursor = {"updated_at": "2026-01-02T03:04:05.678901+00:00", "source_type": "fact_check_tickets",
              "source_id": str(uuid.uuid4())}
    evidence_index._save_cursor(cursor, 3)
    evidence_index._save_cursor(cursor, 2)
    loaded = evidence_index._load_cursor()
    assert datetime.fromisoformat(loaded["updated_at"]) == datetime.fromisoformat(cursor["updated_at"])
    assert (loaded["source_type"], loaded["source_id"]) == (cursor["source_type"], cursor["source_id"])
    with Session(engine) as session:
        assert session.execute(select(func.sum(ExtractionCheckpoint.records_processed))).scalar() == 5
    assert evidence_index.index_approved_evidence_batch(limit=5, cursor=loaded)["indexed"] == 0
