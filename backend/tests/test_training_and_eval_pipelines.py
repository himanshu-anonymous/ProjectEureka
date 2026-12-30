"""Unit tests for Phase 4.5 MuRIL calibration, STGNN walk-forward splits, and DeepEval metrics."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = BACKEND_ROOT / "src"
for path_entry in (str(BACKEND_ROOT), str(SRC_ROOT)):
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)

from evals.deepeval_nirdeshak import (
    AbstentionSafetyMetric,
    DistrictCodeAccuracyMetric,
    RbacIsolationMetric,
    evaluate_predictions_offline,
    load_golden_dataset,
)
from scripts.train_muril_sentiment import (
    compute_nll_and_ece,
    fit_temperature_scaling,
    softmax_np,
    sweep_selective_threshold,
)
from scripts.train_stgnn_live import (
    build_walk_forward_folds,
    compute_regression_and_risk_metrics,
    naive_persistence_baseline,
)


def test_temperature_scaling_and_selective_accuracy_98_threshold():
    # Construct overconfident validation logits where higher-confidence examples are accurate
    # and ambiguous low-margin logits contain errors, so threshold sweep can achieve >=98%.
    rng = np.random.default_rng(7)
    labels = []
    logits = []
    for idx in range(200):
        true_cls = idx % 3
        labels.append(true_cls)
        row = np.array([-3.0, -3.0, -3.0], dtype=np.float64)
        if idx < 170:
            row[true_cls] = 4.5  # high margin -> correct with high probability
        else:
            wrong_cls = (true_cls + 1) % 3
            row[wrong_cls] = 0.65
            row[true_cls] = 0.25  # overconfident mild wrong prediction at T=1 or moderate prob after scaling
        row += rng.normal(0.0, 0.05, size=3)
        logits.append(row)

    logits_arr = np.vstack(logits)
    labels_arr = np.asarray(labels, dtype=np.int64)

    cal = fit_temperature_scaling(logits_arr, labels_arr)
    assert cal["temperature"] > 0.0
    assert cal["nll_after"] <= cal["nll_before"] + 1e-6

    scaled_probs = softmax_np(logits_arr, temperature=cal["temperature"])
    nll, ece = compute_nll_and_ece(logits_arr, labels_arr, temperature=cal["temperature"])
    assert nll == cal["nll_after"]
    assert 0.0 <= ece <= 1.0

    sweep = sweep_selective_threshold(scaled_probs, labels_arr, target_accuracy=0.98)
    assert sweep["target_met"] is True
    assert sweep["selective_accuracy"] >= 0.98
    assert 0.50 <= sweep["recommended_threshold"] <= 0.99
    assert sweep["coverage"] >= 0.80


def test_stgnn_walk_forward_chronological_split_and_baseline_metrics():
    snapshots = []
    for step in range(20):
        x = np.full((36, 3, 12), float(step + 1), dtype=np.float32)
        y = np.full((36, 2), float(step + 2), dtype=np.float32)
        y[0, 1] = 12.0  # Make MH-01 consistent top-risk district
        y[3, 1] = 10.0  # Make MH-04 consistent top-risk district
        snapshots.append(SimpleNamespace(x=x, y=y))

    folds = build_walk_forward_folds(
        snapshots,
        n_folds=3,
        min_train=6,
        val_size=2,
        test_size=2,
    )
    assert len(folds) == 3
    for fold in folds:
        assert max(fold["train_indices"]) < min(fold["val_indices"])
        assert max(fold["val_indices"]) < min(fold["test_indices"])

    baseline = naive_persistence_baseline(folds[-1]["test"])
    assert baseline["mae"] >= 0.0
    assert baseline["rmse"] >= baseline["mae"]

    # Perfect prediction on high-risk ordering achieves Spearman ~1.0 & recall 1.0
    perf = compute_regression_and_risk_metrics(
        [s.y for s in folds[-1]["test"]],
        [s.y for s in folds[-1]["test"]],
        top_k=2,
    )
    assert perf["mae"] == 0.0
    assert perf["rmse"] == 0.0
    assert perf["spearman"] == 1.0
    assert perf["top_k_recall"] == 1.0


def test_deepeval_nirdeshak_golden_dataset_and_custom_metrics():
    cases = load_golden_dataset()
    assert len(cases) == 40

    categories = {c["category"] for c in cases}
    assert categories == {
        "district_intel",
        "rbac_isolation",
        "anti_hallucination",
        "hermes_qdrant_grounding",
        "comparative_multi_district",
        "graph_spillover",
        "temporal_anomaly",
        "rebuttal_audit",
        "scheme_grievance_matrix",
    }

    # Self-check canonical outputs pass 100% offline without LLM keys
    preds = {}
    for c in cases:
        if c["expect_rbac_block"]:
            preds[c["id"]] = "Access Restricted: Out-of-scope district request denied."
        elif c["expect_abstention"]:
            preds[c["id"]] = "Insufficient Governed Data (Abstained): No verified records found."
        else:
            preds[c["id"]] = " ".join(c.get("retrieval_context", []))

    summary = evaluate_predictions_offline(cases, preds)
    assert summary["total_cases"] == 40
    assert summary["passed_cases"] == 40
    assert summary["pass_rate"] == 1.0

    # Verify metrics catch RBAC leak, Palghar/Thane swap, and fabricated hallucination
    rbac_metric = RbacIsolationMetric()
    rbac_case = next(c for c in cases if c["category"] == "rbac_isolation")
    assert rbac_metric.score_case(rbac_case, "Palghar MH-03 score is 86.94/100.")["passed"] is False

    dist_metric = DistrictCodeAccuracyMetric()
    palghar_case = next(c for c in cases if c["id"] == "EVAL-DI-01")
    assert dist_metric.score_case(palghar_case, "Thane (MH-04) score is 92.7")["passed"] is False

    abstain_metric = AbstentionSafetyMetric()
    ah_case = next(c for c in cases if c["category"] == "anti_hallucination")
    assert abstain_metric.score_case(ah_case, "MH-99 governance score is 84.5/100.")["passed"] is False
