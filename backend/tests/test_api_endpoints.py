"""Integration tests for FastAPI endpoints, RBAC, and review state machine in Project EUREKA."""

import os
import pytest
from fastapi.testclient import TestClient

from eureka.api.main import app
from eureka.api.auth import create_access_token
from eureka.models.enums import UserRole


@pytest.fixture
def client():
    return TestClient(app)


def _bearer(role, **claims):
    return {"Authorization": f"Bearer {create_access_token(username='test', role=role, **claims)}"}


def test_health_endpoint(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert data["engine"] == "Project EUREKA (DGIPR Maha-Command Center)"


def test_ipcs_endpoint_returns_not_configured(client):
    # Obtain token for DG State Admin
    token = create_access_token(username="admin_test", role=UserRole.DG_STATE_ADMIN)
    response = client.get(
        "/api/v1/ipcs/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    # Must strictly return status: not_configured per DGIPR specification
    assert response.json() == {"status": "not_configured"}


def test_auth_token_generation_and_rbac(client, monkeypatch):
    from eureka.api import main as api_main

    monkeypatch.setattr(api_main.settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(api_main.settings, "ENABLE_DEV_TOKEN_ENDPOINT", True)
    # 1. Generate dev token for DIO Desk when explicit dev-minting is enabled
    resp = client.post(
        "/api/v1/auth/token",
        json={"username": "dio_user", "role": "DIO Desk", "district_code": "MH-12"},
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    assert token is not None

    # 1b. Disabled by default when flags are False
    monkeypatch.setattr(api_main.settings, "ENABLE_DEV_TOKEN_ENDPOINT", False)
    monkeypatch.setattr(api_main.settings, "ALLOW_DEV_TOKEN_MINT", False)
    assert client.post("/api/v1/auth/token", json={"username": "dio_user", "role": "DIO Desk"}).status_code == 404

    # 1c. Enabled explicitly via ALLOW_DEV_TOKEN_MINT in non-prod
    monkeypatch.setattr(api_main.settings, "ALLOW_DEV_TOKEN_MINT", True)
    assert client.post("/api/v1/auth/token", json={"username": "dio_user", "role": "DIO Desk"}).status_code == 200

    # 2. DIO Desk accesses IPCS (allowed for DG_STATE_ADMIN, DIO_DESK)
    allowed_resp = client.get(
        "/api/v1/ipcs/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert allowed_resp.status_code == 200

    # 3. Unauthenticated access rejected with 403/401
    unauth_resp = client.get("/api/v1/ipcs/status")
    assert unauth_resp.status_code in (401, 403)


def test_dev_token_endpoint_disabled_in_production(client, monkeypatch):
    from eureka.api import main as api_main

    monkeypatch.setattr(api_main.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(api_main.settings, "ENABLE_DEV_TOKEN_ENDPOINT", True)
    monkeypatch.setattr(api_main.settings, "ALLOW_DEV_TOKEN_MINT", True)
    response = client.post(
        "/api/v1/auth/token",
        json={"username": "attacker", "role": "DG State Admin"},
    )
    assert response.status_code == 404

    monkeypatch.setattr(api_main.settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(api_main.settings, "APP_ENV", "production")
    assert client.post("/api/v1/auth/token", json={"username": "attacker", "role": "DG State Admin"}).status_code == 404


def test_scoring_routes_enforce_district_scope(client):
    collector = create_access_token(
        username="scoped_collector",
        role=UserRole.DISTRICT_COLLECTOR,
        district_code="MH-04",
    )
    headers = {"Authorization": f"Bearer {collector}"}
    leaderboard = client.get("/api/v1/scoring/leaderboard", headers=headers)
    assert leaderboard.status_code == 200
    assert leaderboard.json()["total_districts"] == 1
    assert leaderboard.json()["leaderboard"][0]["district_code"] == "MH-04"

    # Legacy district ID 4 is Palghar, not Thane (MH-04).
    assert client.get("/api/v1/scoring/district/4", headers=headers).status_code == 403
    assert client.get("/api/v1/scoring/latest", headers=headers).status_code == 403

    unscoped = create_access_token(username="unscoped", role=UserRole.DIO_DESK)
    unscoped_headers = {"Authorization": f"Bearer {unscoped}"}
    assert client.get("/api/v1/scoring/leaderboard", headers=unscoped_headers).status_code == 403


def test_hermes_dm_queue_auth_and_sql_district_scope(client):
    from contextlib import contextmanager
    from unittest.mock import MagicMock, patch

    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = []

    @contextmanager
    def fake_db_context():
        yield session

    collector = create_access_token(
        username="queue_collector",
        role=UserRole.DISTRICT_COLLECTOR,
        district_code="MH-03",
    )
    headers = {"Authorization": f"Bearer {collector}"}
    with patch("eureka.api.routers.hermes_router.sync_db_context", fake_db_context):
        assert client.get("/api/v1/hermes/dm-queue/MH-03").status_code in (401, 403)
        assert client.get("/api/v1/hermes/dm-queue/MH-23", headers=headers).status_code == 403
        assert client.get("/api/v1/hermes/dm-queue/MH-03", headers=headers).status_code == 200

    statement = session.execute.call_args.args[0]
    assert "canonical_events.district_code" in str(statement)
    assert "MH-03" in str(statement.compile().params.values())


def test_stgnn_data_preparation_query_structure():
    """Verify StGNNDataPreparation queries Neo4j with correct relationship types."""
    from eureka.processor.stgnn_prep import StGNNDataPreparation

    class MockDriverService:
        def __init__(self):
            self.queries = []

        def run_query(self, query: str, parameters=None):
            self.queries.append((query.strip(), parameters or {}))
            if "District" in query and "AFFECTS" in query and "d2:District" not in query:
                return [{"code": "MH-12", "name": "Pune", "event_count": 5}]
            if "Department" in query:
                return [{"code": "HEALTH", "name": "Public Health", "event_count": 3}]
            if "d1:District" in query and "d2:District" in query:
                return [{"source_district": "MH-12", "target_district": "MH-20", "weight": 2}]
            return []

    mock_driver = MockDriverService()
    graph_data = StGNNDataPreparation.extract_time_window_graph(window_hours=12, driver_service=mock_driver)

    assert graph_data["window_hours"] == 12
    assert "cutoff_timestamp" in graph_data
    assert len(graph_data["nodes"]["districts"]) == 1
    assert len(graph_data["nodes"]["departments"]) == 1
    assert len(graph_data["edges"]) == 1
    assert graph_data["features_summary"]["total_districts"] == 1
    assert graph_data["features_summary"]["total_departments"] == 1
    assert graph_data["features_summary"]["total_spatio_temporal_edges"] == 1

    # Verify edge types queried in Cypher
    district_q = mock_driver.queries[0][0]
    dept_q = mock_driver.queries[1][0]
    edge_q = mock_driver.queries[2][0]

    assert "-[:AFFECTS]->(d)" in district_q
    assert "-[:RELATES_TO]->(dep)" in dept_q
    assert "(d1:District)<-[:AFFECTS]-(e:CanonicalEvent)-[:AFFECTS]->(d2:District)" in edge_q


def test_spatio_temporal_graph_endpoint_rbac(client, monkeypatch):
    """Verify RBAC and response format for /api/v1/graph/spatio-temporal."""
    from eureka.processor.stgnn_prep import StGNNDataPreparation

    # Monkeypatch extract_time_window_graph to avoid external network/db calls in API test
    monkeypatch.setattr(
        StGNNDataPreparation,
        "extract_time_window_graph",
        lambda window_hours=24: {
            "window_hours": window_hours,
            "cutoff_timestamp": "2026-10-14T00:00:00+00:00",
            "nodes": {"districts": [], "departments": []},
            "edges": [],
            "features_summary": {
                "total_districts": 0,
                "total_departments": 0,
                "total_spatio_temporal_edges": 0,
            },
        },
    )

    # 1. DG_STATE_ADMIN has access
    admin_token = create_access_token(username="state_dg", role=UserRole.DG_STATE_ADMIN)
    resp = client.get(
        "/api/v1/graph/spatio-temporal?window_hours=48",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["window_hours"] == 48

    # 2. DISTRICT_COLLECTOR is restricted from statewide graph
    collector_token = create_access_token(
        username="collector_pune", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-07"
    )
    collector_resp = client.get(
        "/api/v1/graph/spatio-temporal",
        headers={"Authorization": f"Bearer {collector_token}"},
    )
    assert collector_resp.status_code == 403

    unscoped_collector = create_access_token(
        username="collector_without_scope", role=UserRole.DISTRICT_COLLECTOR
    )
    unscoped_resp = client.get(
        "/api/v1/graph/spatio-temporal",
        headers={"Authorization": f"Bearer {unscoped_collector}"},
    )
    assert unscoped_resp.status_code == 403

    # 3. Unauthenticated access rejected
    unauth = client.get("/api/v1/graph/spatio-temporal")
    assert unauth.status_code in (401, 403)


def test_district_performance_report_endpoint(client):
    from eureka.core.database import sync_db_context
    from eureka.db.models import MediaEvent
    from eureka.db.seeder import seed_database

    with sync_db_context() as session:
        if session.query(MediaEvent).count() == 0:
            seed_database(limit_rows=1000, chunk_size=1000)

    response = client.get("/api/v1/reports/district-performance", headers=_bearer(UserRole.DG_STATE_ADMIN))
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert ("PostgreSQL" in data["datastore"] or "SQLite" in data["datastore"])
    assert "evaluated_rows" in data
    assert "leaderboard" in data
    assert len(data["leaderboard"]) > 0

    first_entry = data["leaderboard"][0]
    assert "district" in first_entry
    assert "raw_metrics" in first_entry
    assert "pillar_scores" in first_entry
    assert "total_index" in first_entry


def test_jobs_trigger_ingestion_endpoint(client, monkeypatch):
    from unittest.mock import MagicMock
    from eureka.workers import ingestion_tasks

    mock_delay = MagicMock(return_value=MagicMock(id="mock-celery-task-id"))
    monkeypatch.setattr(ingestion_tasks.process_ingestion_chunk, "delay", mock_delay)

    response = client.post(
        "/api/v1/jobs/trigger-ingestion?chunk_size=10000&max_chunks=1",
        headers=_bearer(UserRole.DG_STATE_ADMIN),
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "accepted"
    assert "chunks_queued" in data
    assert data["chunks_queued"] >= 1
    assert data["queue_broker"] == "Redis"
    assert mock_delay.called


