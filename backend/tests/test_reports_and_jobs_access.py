"""Access control and data bounds for the report and ingestion-trigger endpoints."""

from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from eureka.api import jobs_router, reports_router
from eureka.api.auth import create_access_token
from eureka.api.main import app
from eureka.db.models import Base, MediaEvent
from eureka.models.enums import UserRole

REPORT = "/api/v1/reports/district-performance"
TRIGGER = "/api/v1/jobs/trigger-ingestion"


def bearer(role, **claims):
    return {"Authorization": f"Bearer {create_access_token(username='test', role=role, **claims)}"}


def media_event(key, district, event_type="Press Release", sentiment=0.0, resolved=None):
    return MediaEvent(
        record_id=key,
        district=district,
        event_type=event_type,
        event_timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        turnaround_time_mins=10.0,
        sentiment_score=sentiment,
        crisis_resolved=resolved,
    )


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def statements(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                media_event("1", "Pune", sentiment=0.5),
                media_event("2", "Pune", "Fact-Check Ticket", 0.5, True),
                media_event("3", "Pune", "Fact-Check Ticket", 0.5, False),
                media_event("4", "Ahmednagar", sentiment=-1.0),
                media_event("5", "Nagpur", sentiment=None),
            ]
        )
        session.commit()

    @contextmanager
    def context():
        with Session(engine) as session:
            yield session

    executed = []
    event.listen(engine, "before_cursor_execute", lambda c, cur, sql, *rest: executed.append(sql))
    monkeypatch.setattr(reports_router, "sync_db_context", context)
    return executed


def districts(response):
    assert response.status_code == 200, response.text
    return [row["district"] for row in response.json()["leaderboard"]]


@pytest.mark.parametrize("method,path", [("get", REPORT), ("post", TRIGGER)])
def test_anonymous_requests_are_rejected(client, statements, monkeypatch, method, path):
    delay = MagicMock()
    monkeypatch.setattr(jobs_router.process_ingestion_chunk, "delay", delay)
    assert getattr(client, method)(path).status_code in (401, 403)
    assert statements == []
    delay.assert_not_called()


def test_report_is_limited_to_the_callers_scope(client, statements):
    assert set(districts(client.get(REPORT, headers=bearer(UserRole.DG_STATE_ADMIN)))) == {
        "Pune", "Ahmednagar", "Nagpur",
    }
    for role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        assert districts(client.get(REPORT, headers=bearer(role, district_code="MH-25"))) == ["Ahmednagar"]
    assert districts(client.get(REPORT, headers=bearer(UserRole.DIVISION_HEAD, division="Pune"))) == ["Pune"]
    assert "district IN" in statements[-1]


@pytest.mark.parametrize("role", [UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK])
def test_report_rejects_scoped_roles_without_a_district(client, statements, role):
    assert client.get(REPORT, headers=bearer(role)).status_code == 403
    assert statements == []


def test_report_rejects_an_unknown_division(client, statements):
    assert client.get(REPORT, headers=bearer(UserRole.DIVISION_HEAD, division="Atlantis")).status_code == 403
    assert statements == []


def test_report_scores_and_missing_sentiment(client, statements):
    body = client.get(REPORT, headers=bearer(UserRole.DG_STATE_ADMIN)).json()
    rows = {row["district"]: row for row in body["leaderboard"]}
    assert body["evaluated_rows"] == 5
    assert rows["Pune"]["raw_metrics"] == {
        "total_releases": 1, "net_sentiment": 0.5, "crisis_resolution_rate": "50.0%",
    }
    assert rows["Pune"]["pillar_scores"] == {"volume": 0.12, "sentiment": 26.25, "crisis_sla": 15.0}
    assert rows["Pune"]["total_index"] == 41.37
    assert rows["Nagpur"]["pillar_scores"]["sentiment"] is None
    assert rows["Nagpur"]["total_index"] is None
    assert rows["Nagpur"]["raw_metrics"]["crisis_resolution_rate"] is None
    assert body["leaderboard"][-1]["district"] == "Nagpur"


def test_report_failure_hides_database_details(client, monkeypatch):
    @contextmanager
    def broken():
        raise OperationalError("SELECT secret_column", {}, Exception("host=10.0.0.1"))
        yield

    monkeypatch.setattr(reports_router, "sync_db_context", broken)
    response = client.get(REPORT, headers=bearer(UserRole.DG_STATE_ADMIN))
    assert response.status_code == 503
    assert "secret_column" not in response.text and "10.0.0.1" not in response.text


@pytest.mark.parametrize("role", [UserRole.DIVISION_HEAD, UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK])
def test_only_state_admin_can_load_synthetic_rows(client, monkeypatch, role):
    delay = MagicMock()
    monkeypatch.setattr(jobs_router.process_ingestion_chunk, "delay", delay)
    assert client.post(TRIGGER, headers=bearer(role, district_code="MH-25")).status_code == 403
    delay.assert_not_called()


@pytest.mark.parametrize("environment", ["production", "Prod", "staging"])
def test_synthetic_rows_are_never_loaded_in_production(client, monkeypatch, environment):
    delay = MagicMock()
    monkeypatch.setattr(jobs_router.process_ingestion_chunk, "delay", delay)
    monkeypatch.setattr(jobs_router, "get_settings", lambda: MagicMock(ENVIRONMENT=environment))
    response = client.post(TRIGGER, headers=bearer(UserRole.DG_STATE_ADMIN))
    assert response.status_code == 403
    delay.assert_not_called()
