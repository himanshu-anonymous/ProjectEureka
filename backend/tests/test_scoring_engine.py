"""Comprehensive unit tests for Project EUREKA Three-Pillar Scoring Engine and 36-District Baseline.

Authoritative scoring formula:
    S = 0.35 * P1 + 0.35 * P2 + 0.30 * P3
where P1, P2, P3 are strictly validated and normalized to [0.0, 1.0]:
    - P1: Response Velocity & SLA Compliance (Weight: 0.35)
    - P2: Evidence Grounding & Provenance (Weight: 0.35)
    - P3: Public Sentiment & Risk Mitigation (Weight: 0.30)
"""

import math
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eureka.core.exceptions import DataValidationError
from eureka.core.reference_data import (
    DISTRICTS,
    EXPECTED_DISTRICT_COUNT,
    SCORING_CONFIG_V1,
    VALID_DISTRICT_CODES,
    validate_district_code,
    validate_district_collection,
    validate_district_id,
    validate_district_payload,
)
from eureka.scoring.scoring_engine import (
    CompositeScoringEngine,
    PillarScores,
    WEIGHT_P1_RESPONSE_VELOCITY_SLA,
    WEIGHT_P2_EVIDENCE_GROUNDING,
    WEIGHT_P3_PUBLIC_SENTIMENT_RISK,
)


# ---------------------------------------------------------------------------
# 1. Weights, Configuration & Legacy TAT Removal
# ---------------------------------------------------------------------------

def test_scoring_weights_sum_to_one_and_no_tat_remains():
    """Weights must sum to 1.0 (0.35, 0.35, 0.30) and all legacy TAT paths must be purged."""
    weights = SCORING_CONFIG_V1["weights"]
    assert pytest.approx(sum(weights.values()), abs=1e-9) == 1.0
    assert weights["response_velocity_sla"] == pytest.approx(0.35)
    assert weights["evidence_grounding_provenance"] == pytest.approx(0.35)
    assert weights["public_sentiment_risk"] == pytest.approx(0.30)
    assert "tat" not in weights
    assert "speed" not in weights
    assert "speed_tat" not in weights

    assert WEIGHT_P1_RESPONSE_VELOCITY_SLA == 0.35
    assert WEIGHT_P2_EVIDENCE_GROUNDING == 0.35
    assert WEIGHT_P3_PUBLIC_SENTIMENT_RISK == 0.30

    assert not hasattr(CompositeScoringEngine, "calculate_tat")
    assert "tat_score" not in PillarScores.__dataclass_fields__


# ---------------------------------------------------------------------------
# 2. Boundary Values (0.0 and 1.0) and Known Test Vectors
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "p1, p2, p3, expected",
    [
        (0.0, 0.0, 0.0, 0.0),
        (1.0, 1.0, 1.0, 1.0),
        (1.0, 0.0, 0.0, 0.35),
        (0.0, 1.0, 0.0, 0.35),
        (0.0, 0.0, 1.0, 0.30),
        (0.5, 0.5, 0.5, 0.5),
        (0.8, 0.6, 0.5, 0.64),      # 0.35*0.8 + 0.35*0.6 + 0.30*0.5 = 0.28 + 0.21 + 0.15 = 0.64
        (0.92, 0.85, 0.74, 0.8415), # 0.322 + 0.2975 + 0.222 = 0.8415
        (0.25, 0.40, 0.90, 0.4975), # 0.0875 + 0.14 + 0.27 = 0.4975
    ],
)
def test_weighted_composite_formula_vectors(p1, p2, p3, expected):
    """Verify exact S = 0.35*P1 + 0.35*P2 + 0.30*P3 across boundaries and vectors."""
    res = CompositeScoringEngine.compute_composite_score(p1, p2, p3, district_code="MH-04")
    assert res.p1_response_velocity_sla == p1
    assert res.p2_evidence_grounding == p2
    assert res.p3_sentiment_risk == p3
    assert res.total_composite_score == pytest.approx(expected, abs=1e-6)
    assert res.metadata["district_code"] == "MH-04"


# ---------------------------------------------------------------------------
# 3. Raw Input Normalization to [0.0, 1.0] Before Weight Application
# ---------------------------------------------------------------------------

def test_raw_input_normalization():
    """Raw SLA, grounding, and sentiment counts normalize cleanly to [0.0, 1.0]."""
    p1 = CompositeScoringEngine.calculate_response_velocity_sla(18, 20)
    assert p1 == 0.9

    p2 = CompositeScoringEngine.calculate_evidence_grounding(45, 50)
    assert p2 == 0.9

    p3_pos, nsi_pos = CompositeScoringEngine.calculate_sentiment_risk(10, 0, 10)
    assert nsi_pos == 1.0
    assert p3_pos == 1.0

    p3_neg, nsi_neg = CompositeScoringEngine.calculate_sentiment_risk(0, 10, 10)
    assert nsi_neg == -1.0
    assert p3_neg == 0.0

    p3_neu, nsi_neu = CompositeScoringEngine.calculate_sentiment_risk(5, 5, 10)
    assert nsi_neu == 0.0
    assert p3_neu == 0.5

    assert CompositeScoringEngine.calculate_sentiment_risk_from_nsi(-1.0) == 0.0
    assert CompositeScoringEngine.calculate_sentiment_risk_from_nsi(0.0) == 0.5
    assert CompositeScoringEngine.calculate_sentiment_risk_from_nsi(1.0) == 1.0

    raw_payload = {
        "district_code": "MH-04",
        "within_sla_count": 8,
        "total_events": 10,
        "grounded_count": 3,
        "total_claims": 5,
        "net_sentiment": 0.0,  # normalizes to 0.5
    }
    res = CompositeScoringEngine.compute_from_raw_metrics(raw_payload)
    # 0.35*0.8 + 0.35*0.6 + 0.30*0.5 = 0.64
    assert res.total_composite_score == pytest.approx(0.64, abs=1e-6)


# ---------------------------------------------------------------------------
# 4. No Silent Failures: DataValidationError on Missing/Null/Invalid Inputs
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "p1, p2, p3",
    [
        (None, 0.5, 0.5),
        (0.5, None, 0.5),
        (0.5, 0.5, None),
        (True, 0.5, 0.5),
        ("invalid", 0.5, 0.5),
        (float("nan"), 0.5, 0.5),
        (0.5, float("inf"), 0.5),
        (-0.01, 0.5, 0.5),
        (0.5, 1.01, 0.5),
        (0.5, 0.5, 1.5),
    ],
)
def test_missing_null_or_out_of_range_pillar_raises_validation_error(p1, p2, p3):
    """Any missing, null, non-finite, or out-of-range pillar must raise DataValidationError."""
    with pytest.raises(DataValidationError):
        CompositeScoringEngine.compute_composite_score(p1, p2, p3)


def test_zero_denominator_never_substitutes_default_passing_grade():
    """Zero-event/zero-rumor inputs must fail closed with DataValidationError."""
    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_response_velocity_sla(0, 0)

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_evidence_grounding(0, 0)

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_sentiment_risk(0, 0, 0)

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_response_velocity_sla(5, 4)

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_evidence_grounding(6, 5)

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_sentiment_risk(7, 5, 10)

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.calculate_sentiment_risk_from_nsi(1.2)


def test_compute_from_raw_metrics_rejects_missing_pillars():
    """Incomplete raw payloads raise DataValidationError instead of defaulting."""
    with pytest.raises(DataValidationError):
        CompositeScoringEngine.compute_from_raw_metrics({"p1": 0.9, "p2": 0.8})

    with pytest.raises(DataValidationError):
        CompositeScoringEngine.compute_from_raw_metrics(
            {"p1": 0.9, "p2": 0.8, "p3": None}
        )


def test_compute_window_scores_rejects_unauthorized_sqlite_fallback():
    """Window scoring refuses unauthorized SQLite sessions rather than silent fallback."""
    sqlite_engine = create_engine("sqlite:///:memory:")
    SessionLocal = sessionmaker(bind=sqlite_engine)
    with SessionLocal() as session:
        with pytest.raises(DataValidationError, match="SQLite fallback is prohibited"):
            CompositeScoringEngine.compute_window_scores(session)


# ---------------------------------------------------------------------------
# 5. Strict 36-District Baseline & Rejection of 37th District
# ---------------------------------------------------------------------------

def test_reference_data_locked_to_36_districts():
    """Reference registry contains strictly 36 Maharashtra districts MH-01..MH-36."""
    assert EXPECTED_DISTRICT_COUNT == 36
    assert len(DISTRICTS) == 36
    assert len(VALID_DISTRICT_CODES) == 36
    for i in range(1, 37):
        assert f"MH-{i:02d}" in VALID_DISTRICT_CODES
    assert "MH-37" not in VALID_DISTRICT_CODES


def test_37th_district_and_out_of_range_rejected():
    """Any query, code, ID, or payload referencing a 37th district must raise DataValidationError."""
    assert validate_district_code("mh-4") == "MH-04"
    assert validate_district_id(36) == 36

    for bad_code in ("MH-37", "mh-37", "MH-00", "MH-38", "MH-99", "UNKNOWN", "", None):
        with pytest.raises(DataValidationError):
            validate_district_code(bad_code)

    for bad_id in (0, -1, 37, 38, 999, None, True):
        with pytest.raises(DataValidationError):
            validate_district_id(bad_id)

    with pytest.raises(DataValidationError):
        validate_district_payload({"district_code": "MH-37"})

    with pytest.raises(DataValidationError):
        validate_district_payload({"district_id": 37})

    with pytest.raises(DataValidationError):
        validate_district_payload({"total_districts": 37})


# ---------------------------------------------------------------------------
# 6. District Rollups (36 Complete vs Rejecting 37 / Incomplete / Duplicates)
# ---------------------------------------------------------------------------

def _build_valid_36_district_payloads():
    records = []
    for idx, (code, _div, name_en, _name_mr, _former) in enumerate(DISTRICTS, start=1):
        # Deterministic normalized inputs in [0.0, 1.0]
        p1 = round(1.0 - (idx - 1) * 0.01, 4)
        p2 = round(0.95 - (idx - 1) * 0.01, 4)
        p3 = round(0.90 - (idx - 1) * 0.01, 4)
        records.append({
            "district_code": code,
            "district_id": idx,
            "district": name_en,
            "p1": p1,
            "p2": p2,
            "p3": p3,
        })
    return records


def test_valid_36_district_rollup_and_aggregation():
    """Complete 36-district rollup ranks 1..36 and computes exact statewide mean."""
    records = _build_valid_36_district_payloads()
    rollup = CompositeScoringEngine.compute_district_rollup(records, require_complete_state=True)

    assert rollup["expected_districts"] == 36
    assert rollup["total_districts"] == 36
    assert len(rollup["districts"]) == 36
    assert rollup["districts"][0]["rank"] == 1
    assert rollup["districts"][0]["district_code"] == "MH-01"
    assert rollup["districts"][0]["total_composite_score"] == pytest.approx(
        0.35 * 1.0 + 0.35 * 0.95 + 0.30 * 0.90, abs=1e-6
    )
    assert rollup["districts"][-1]["rank"] == 36
    assert rollup["districts"][-1]["district_code"] == "MH-36"

    expected_avg = sum(d["total_composite_score"] for d in rollup["districts"]) / 36.0
    assert rollup["statewide_composite_score"] == pytest.approx(expected_avg, abs=1e-6)


def test_district_rollup_rejects_37th_district_or_incomplete_state():
    """Rollup raises DataValidationError for 37 districts, incomplete lists, or duplicates."""
    records_36 = _build_valid_36_district_payloads()

    # 37th district added
    records_37 = list(records_36) + [{
        "district_code": "MH-37",
        "district_id": 37,
        "district": "Phantom 37th",
        "p1": 0.9,
        "p2": 0.9,
        "p3": 0.9,
    }]
    with pytest.raises(DataValidationError):
        CompositeScoringEngine.compute_district_rollup(records_37, require_complete_state=True)

    # Only 35 districts when complete state required
    with pytest.raises(DataValidationError):
        CompositeScoringEngine.compute_district_rollup(records_36[:35], require_complete_state=True)

    # Duplicate district
    dup_records = list(records_36[:35]) + [dict(records_36[0])]
    with pytest.raises(DataValidationError):
        validate_district_collection(dup_records, require_complete_state=True)


def test_csv_scoring_enforces_36_districts_and_unit_bounds():
    """Authoritative CSV dataset produces exactly 36 normalized district scores in [0.0, 1.0]."""
    scores = CompositeScoringEngine.compute_district_scores_from_csv()
    assert len(scores) == 36
    for idx, row in enumerate(scores, start=1):
        assert row["rank"] == idx
        assert 1 <= row["district_id"] <= 36
        assert 0.0 <= row["p1_response_velocity_sla"] <= 1.0
        assert 0.0 <= row["p2_evidence_grounding"] <= 1.0
        assert 0.0 <= row["p3_sentiment_risk"] <= 1.0
        expected = round(
            0.35 * row["p1_response_velocity_sla"]
            + 0.35 * row["p2_evidence_grounding"]
            + 0.30 * row["p3_sentiment_risk"],
            6,
        )
        assert row["total_score"] == pytest.approx(expected, abs=1e-6)
