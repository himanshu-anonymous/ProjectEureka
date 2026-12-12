"""Benchmark test validating Three-Pillar Composite Index calculations against official DGIPR seed datasets.

Verifies:
1. Authoritative three-pillar formula S = 0.35*P1 + 0.35*P2 + 0.30*P3 across all 36 Maharashtra districts.
2. Strict [0.0, 1.0] normalization bounds on all pillar inputs and composite scores.
3. CSVAdapter validation rejecting invalid temporal sequence (published < event).
4. API endpoints for /api/v1/scoring/leaderboard, /api/v1/scoring/district/{id}, and /api/v1/quad/import/csv,
   including explicit rejection of a 37th / out-of-range district.
"""

import csv
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from eureka.api.auth import create_access_token
from eureka.api.main import app
from eureka.models.enums import UserRole
from eureka.quad_ingestion.csv_adapter import CSVAdapter
from eureka.scoring.scoring_engine import CompositeScoringEngine


@pytest.fixture
def api_client():
    return TestClient(app)


@pytest.fixture
def dg_admin_token():
    return create_access_token(
        username="dg-admin-bench",
        role=UserRole.DG_STATE_ADMIN,
        district_code="MH-HQ",
    )


def test_all_36_districts_match_expected_scores():
    """Verify that all 36 districts computed match S = 0.35*P1 + 0.35*P2 + 0.30*P3 on [0.0, 1.0]."""
    seed_dir = CompositeScoringEngine.resolve_seed_dir()
    expected_path = seed_dir / "expected_scores.csv"
    assert expected_path.exists(), f"expected_scores.csv not found at {expected_path}"

    with open(expected_path, mode="r", encoding="utf-8-sig") as f:
        expected_rows = list(csv.DictReader(f))

    assert len(expected_rows) == 36, f"Expected 36 districts, found {len(expected_rows)}"

    computed_districts = CompositeScoringEngine.compute_district_scores_from_csv(seed_dir=str(seed_dir))
    assert len(computed_districts) == 36

    computed_by_id = {d["district_id"]: d for d in computed_districts}

    for exp in expected_rows:
        did = int(exp["district_id"])
        comp = computed_by_id.get(did)
        assert comp is not None, f"Missing district {did} in computed scores"

        name = exp["district"]
        assert comp["releases"] == int(exp["releases"]), f"{name}: releases mismatch"
        assert abs(comp["net_sentiment"] - float(exp["net_sentiment"])) <= 0.02, f"{name}: net_sentiment mismatch"
        assert comp["crisis_ok"] == int(exp["crisis_ok"]), f"{name}: crisis_ok mismatch"
        assert comp["crisis_total"] == int(exp["crisis_total"]), f"{name}: crisis_total mismatch"

        assert 0.0 <= comp["p1_response_velocity_sla"] <= 1.0
        assert 0.0 <= comp["p2_evidence_grounding"] <= 1.0
        assert 0.0 <= comp["p3_sentiment_risk"] <= 1.0
        expected_total = round(
            0.35 * comp["p1_response_velocity_sla"]
            + 0.35 * comp["p2_evidence_grounding"]
            + 0.30 * comp["p3_sentiment_risk"],
            6,
        )
        assert comp["total_score"] == pytest.approx(expected_total, abs=1e-6)


def test_edge_cases_planted_in_benchmark_data():
    """Verify benchmark district edge cases (zero-rumor districts, 90m boundary) without legacy TAT."""
    seed_dir = CompositeScoringEngine.resolve_seed_dir()
    scores = CompositeScoringEngine.compute_district_scores_from_csv(seed_dir=str(seed_dir))
    scores_by_name = {d["district"]: d for d in scores}

    # 1. Rank ordering descending across all 36 districts
    for idx in range(len(scores) - 1):
        assert scores[idx]["total_score"] >= scores[idx + 1]["total_score"]
        assert scores[idx]["rank"] == idx + 1

    # 2. Pune release count preserved
    pune = scores_by_name["Pune"]
    assert pune["releases"] == 541

    # Seed CSV IDs are not canonical MH district codes; match named districts directly.
    # Hingoli and Gadchiroli have 0 rumors (P1 uses press-release velocity rather than silent 1.0 default).
    hingoli = scores_by_name["Hingoli"]
    assert hingoli["crisis_total"] == 0
    assert 0.0 <= hingoli["p1_response_velocity_sla"] < 1.0

    gadchiroli = scores_by_name["Gadchiroli"]
    assert gadchiroli["crisis_total"] == 0
    assert 0.0 <= gadchiroli["p1_response_velocity_sla"] < 1.0

    # 4. Nagpur: rumor resolved at exactly 90.0m is a breach!
    nagpur = scores_by_name["Nagpur"]
    assert nagpur["crisis_total"] == 14
    assert nagpur["crisis_ok"] == 12


def test_csv_adapter_temporal_sequence_rejection():
    """Verify that CSVAdapter correctly rejects invalid_press_releases.csv records where published < event."""
    adapter = CSVAdapter()
    invalid_csv_path = adapter.resolve_file_path("invalid_press_releases.csv")
    assert invalid_csv_path.exists()

    with open(invalid_csv_path, mode="r", encoding="utf-8-sig") as f:
        reader = list(csv.DictReader(f))

    assert len(reader) == 3
    for row in reader:
        is_valid, reason = adapter.validate_press_release(row)
        assert not is_valid
        assert "Invalid temporal sequence" in reason or "before event" in reason


def test_scoring_api_leaderboard_endpoint(api_client, dg_admin_token):
    """Test GET /api/v1/scoring/leaderboard returns all 36 ranked districts."""
    headers = {"Authorization": f"Bearer {dg_admin_token}"}
    response = api_client.get("/api/v1/scoring/leaderboard", headers=headers)
    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "success"
    assert data["total_districts"] == 36
    leaderboard = data["leaderboard"]
    assert len(leaderboard) == 36
    assert leaderboard[0]["rank"] == 1
    assert 0.0 <= leaderboard[0]["total_score"] <= 1.0


def test_scoring_api_single_district_endpoint(api_client, dg_admin_token):
    """Test GET /api/v1/scoring/district/{id} returns details for 1..36 and rejects 37th/invalid IDs."""
    headers = {"Authorization": f"Bearer {dg_admin_token}"}
    response = api_client.get("/api/v1/scoring/district/3", headers=headers)
    assert response.status_code == 200

    dist = response.json()
    assert dist["district"] == "Thane"
    assert dist["district_code"] == "MH-04"
    expected_total = round(
        0.35 * dist["p1_response_velocity_sla"]
        + 0.35 * dist["p2_evidence_grounding"]
        + 0.30 * dist["p3_sentiment_risk"],
        6,
    )
    assert dist["total_score"] == pytest.approx(expected_total, abs=1e-6)

    # Reject 37th district and out-of-range district IDs with 422 validation error
    rejected_37 = api_client.get("/api/v1/scoring/district/37", headers=headers)
    assert rejected_37.status_code == 422

    non_existent = api_client.get("/api/v1/scoring/district/999", headers=headers)
    assert non_existent.status_code == 422


def test_quad_import_csv_endpoint(api_client, dg_admin_token):
    """Test POST /api/v1/quad/import/csv dispatches Celery task."""
    headers = {"Authorization": f"Bearer {dg_admin_token}"}
    payload = {
        "csv_file": "press_releases.csv",
        "lane": "LANE_1_API_GOV",
    }
    with patch("eureka.api.routers.quad.ingest_csv_task.delay") as mock_delay:
        mock_task = MagicMock()
        mock_task.id = "mock-celery-task-id-1234"
        mock_delay.return_value = mock_task

        response = api_client.post("/api/v1/quad/import/csv", json=payload, headers=headers)
        assert response.status_code == 200

        data = response.json()
        assert data["status"] == "dispatched"
        assert data["task_id"] == "mock-celery-task-id-1234"
        assert data["csv_file"] == "press_releases.csv"
        assert data["adapter"] == "CSVAdapter"
        mock_delay.assert_called_once_with(csv_filename="press_releases.csv", lane="LANE_1_API_GOV")
