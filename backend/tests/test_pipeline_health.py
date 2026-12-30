"""Pipeline freshness endpoint."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from eureka.api.auth import create_access_token
from eureka.api.main import app
from eureka.api.routers import pipeline_health
from eureka.models.enums import AggregateType, OutboxEventStatus, UserRole
from eureka.models.orm import Base, OutboxEvent, PillarScoreSnapshot

PATH = "/api/v1/ops/pipelines"
TABLES = ("raw_events", "canonical_events", "pillar_score_snapshots", "outbox_events", "extraction_checkpoints", "source_registry", "ingestion_runs")


def ask(role=UserRole.DG_STATE_ADMIN, **claims):
    token = create_access_token(username="officer", role=role, **claims)
    return TestClient(app).get(PATH, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[Base.metadata.tables[name] for name in TABLES])

    @contextmanager
    def context():
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(pipeline_health, "sync_db_context", context)
    with Session(engine) as session:
        yield session


def outbox(status, age):
    return OutboxEvent(
        id=uuid.uuid4(), aggregate_type=AggregateType.RELEASE, aggregate_id="x", event_type="CREATED", payload={},
        status=status, created_at=datetime.now(timezone.utc) - age,
    )


def test_only_state_admins_may_read_it(db):
    assert TestClient(app).get(PATH).status_code in (401, 403)
    assert ask(UserRole.DISTRICT_COLLECTOR, district_code="MH-07").status_code == 403


def test_an_empty_database_is_not_reported_as_healthy(db):
    body = ask().json()
    assert body["status"] == "attention"
    assert body["steps"]["ingestion"] == {"last": None, "status": "no_data"}


def test_stale_scores_and_stuck_graph_rows_are_visible(db):
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    db.add(PillarScoreSnapshot(
        id=uuid.uuid4(), window_start=old, window_end=old, volume_score=0, tat_score=0, sentiment_score=0,
        crisis_sla_score=0, total_composite_score=0, calculation_metadata={}, created_at=old,
    ))
    db.add(outbox(OutboxEventStatus.PENDING, timedelta(hours=1)))
    db.commit()
    steps = ask().json()["steps"]
    assert steps["scores"]["status"] == "stale"
    assert (steps["graph"]["status"], steps["graph"]["pending"]) == ("stale", 1)
    db.add(outbox(OutboxEventStatus.FAILED, timedelta(hours=1)))
    db.commit()
    assert ask().json()["steps"]["graph"]["status"] == "failed_rows"


def test_a_database_error_hides_its_details(monkeypatch):
    @contextmanager
    def broken():
        raise OperationalError("SELECT 1", {}, Exception("host=10.0.0.1"))
        yield

    monkeypatch.setattr(pipeline_health, "sync_db_context", broken)
    response = ask()
    assert response.status_code == 503
    assert "10.0.0.1" not in response.text
