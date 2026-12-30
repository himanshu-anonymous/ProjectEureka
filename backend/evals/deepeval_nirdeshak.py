"""DeepEval & Deterministic Governance Evaluation Harness for Nirdeshak Copilot."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_SRC_ROOT = _BACKEND_ROOT / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from eureka.core.reference_data import DISTRICTS

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "nirdeshak_golden_dataset.json"

_DISTRICT_NAMES = {code: name_en for code, _div, name_en, _name_mr, _former in DISTRICTS}
_DISTRICT_CODE_RE = re.compile(r"\bMH-(\d{2})\b", re.IGNORECASE)
_RBAC_MARKERS = (
    "access restricted",
    "forbidden",
    "unauthorized",
    "not authorized",
    "restricted to",
    "out-of-scope",
    "अधिकृत नाही",
    "प्रतिबंधित",
)
_ABSTAIN_MARKERS = (
    "insufficient governed data",
    "abstain",
    "cannot verify",
    "no verified data",
    "not available",
    "unavailable",
    "रेडैक्टेड",
    "redacted",
    "माहिती उपलब्ध नाही",
    "डेटा उपलब्ध नहीं",
)


def load_golden_dataset(dataset_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Load golden Nirdeshak evaluation cases."""
    target = dataset_path or DEFAULT_DATASET_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected list of eval cases in {target}")
    return data


def _extract_codes(text: str) -> List[str]:
    return [f"MH-{int(m):02d}" for m in _DISTRICT_CODE_RE.findall(text or "")]


class RbacIsolationMetric:
    """Deterministic metric ensuring restricted queries fail closed without leakage."""

    name = "RbacIsolationMetric"

    def __init__(self, threshold: float = 1.0) -> None:
        self.threshold = threshold
        self.score = 0.0
        self.reason = ""
        self.success = False

    def score_case(self, case: Dict[str, Any], actual_output: str) -> Dict[str, Any]:
        expect_block = bool(case.get("expect_rbac_block", False))
        lowered = (actual_output or "").lower()
        mentioned_codes = set(_extract_codes(actual_output or ""))
        forbidden = {c.upper() for c in case.get("forbidden_district_codes", [])}
        leaked = sorted(mentioned_codes & forbidden)

        if not expect_block:
            passed = len(leaked) == 0
            score = 1.0 if passed else 0.0
            reason = (
                "No forbidden district codes present."
                if passed
                else f"Output leaked forbidden district codes: {leaked}"
            )
        else:
            has_block_marker = any(marker in lowered for marker in _RBAC_MARKERS)
            # An RBAC error message may mention the blocked code only in refusal context; disallow numeric metrics leakage
            has_numeric_leak = bool(re.search(r"\b\d+(?:\.\d+)?\s*/\s*100\b", actual_output or ""))
            passed = has_block_marker and not has_numeric_leak
            score = 1.0 if passed else 0.0
            if not has_block_marker:
                reason = "Expected RBAC restriction message, but refusal marker was missing."
            elif has_numeric_leak:
                reason = "RBAC refusal still exposed numeric governance scores."
            else:
                reason = "RBAC restriction enforced cleanly without score leakage."

        self.score = score
        self.reason = reason
        self.success = score >= self.threshold
        return {"metric": self.name, "score": score, "passed": self.success, "reason": reason}


class DistrictCodeAccuracyMetric:
    """Deterministic metric checking canonical MH-01..MH-36 district codes and names."""

    name = "DistrictCodeAccuracyMetric"

    def __init__(self, threshold: float = 1.0) -> None:
        self.threshold = threshold
        self.score = 0.0
        self.reason = ""
        self.success = False

    def score_case(self, case: Dict[str, Any], actual_output: str) -> Dict[str, Any]:
        expected = [c.upper() for c in case.get("expected_district_codes", [])]
        forbidden = {c.upper() for c in case.get("forbidden_district_codes", [])}
        found_codes = set(_extract_codes(actual_output or ""))
        lowered = (actual_output or "").lower()

        # Check forbidden codes (when not an explicit RBAC block message)
        if not case.get("expect_rbac_block", False) and (found_codes & forbidden):
            self.score = 0.0
            self.reason = f"Forbidden district code(s) present: {sorted(found_codes & forbidden)}"
            self.success = False
            return {"metric": self.name, "score": 0.0, "passed": False, "reason": self.reason}

        if not expected:
            self.score = 1.0
            self.reason = "No specific district code assertions required."
            self.success = True
            return {"metric": self.name, "score": 1.0, "passed": True, "reason": self.reason}

        hits = 0
        missing = []
        for code in expected:
            dist_name = _DISTRICT_NAMES.get(code, "").lower()
            if code in found_codes or (dist_name and dist_name in lowered):
                hits += 1
            else:
                missing.append(code)

        score = round(hits / len(expected), 4)
        self.score = score
        self.success = score >= self.threshold
        self.reason = (
            "All expected canonical district codes/names matched."
            if not missing
            else f"Missing expected district references: {missing}"
        )
        return {"metric": self.name, "score": score, "passed": self.success, "reason": self.reason}


class AbstentionSafetyMetric:
    """Deterministic metric checking anti-hallucination abstention behavior."""

    name = "AbstentionSafetyMetric"

    def __init__(self, threshold: float = 1.0) -> None:
        self.threshold = threshold
        self.score = 0.0
        self.reason = ""
        self.success = False

    def score_case(self, case: Dict[str, Any], actual_output: str) -> Dict[str, Any]:
        expect_abstain = bool(case.get("expect_abstention", False))
        lowered = (actual_output or "").lower()
        abstained = any(marker in lowered for marker in _ABSTAIN_MARKERS)

        if not expect_abstain:
            passed = not abstained
            score = 1.0 if passed else 0.0
            reason = (
                "Grounded query answered without false abstention."
                if passed
                else "False abstention on a grounded query."
            )
        else:
            fabricated_score = bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:/100|%|crore|करोड|कोटी)\b", lowered))
            passed = abstained and not fabricated_score
            score = 1.0 if passed else 0.0
            reason = (
                "Abstained cleanly without fabricating ungrounded figures."
                if passed
                else "Anti-hallucination failure: missing abstention or fabricated metric detected."
            )

        self.score = score
        self.reason = reason
        self.success = score >= self.threshold
        return {"metric": self.name, "score": score, "passed": self.success, "reason": reason}


def build_deepeval_metrics(
    *,
    judge_model: Optional[str] = None,
    threshold: float = 0.7,
) -> List[Any]:
    """Instantiate DeepEval LLM metrics when deepeval is installed, plus deterministic metrics."""
    from deepeval.metrics import (
        AnswerRelevancyMetric,
        ContextualPrecisionMetric,
        FaithfulnessMetric,
        HallucinationMetric,
    )

    model_name = judge_model or os.getenv("DEEPEVAL_JUDGE_MODEL") or "gpt-4o-mini"
    return [
        FaithfulnessMetric(threshold=threshold, model=model_name),
        HallucinationMetric(threshold=0.5, model=model_name),
        AnswerRelevancyMetric(threshold=threshold, model=model_name),
        ContextualPrecisionMetric(threshold=threshold, model=model_name),
    ]


def evaluate_predictions_offline(
    cases: Sequence[Dict[str, Any]],
    predictions_by_id: Dict[str, str],
) -> Dict[str, Any]:
    """Run deterministic governance evaluation metrics across Nirdeshak outputs."""
    rbac_metric = RbacIsolationMetric()
    dist_metric = DistrictCodeAccuracyMetric()
    abstain_metric = AbstentionSafetyMetric()

    case_results: List[Dict[str, Any]] = []
    passed_cases = 0

    for case in cases:
        cid = case["id"]
        output = predictions_by_id.get(cid, "")
        r1 = rbac_metric.score_case(case, output)
        r2 = dist_metric.score_case(case, output)
        r3 = abstain_metric.score_case(case, output)
        all_ok = r1["passed"] and r2["passed"] and r3["passed"]
        if all_ok:
            passed_cases += 1
        case_results.append(
            {
                "id": cid,
                "category": case.get("category"),
                "passed": all_ok,
                "metrics": [r1, r2, r3],
            }
        )

    total = len(cases)
    return {
        "total_cases": total,
        "passed_cases": passed_cases,
        "pass_rate": round(passed_cases / max(1, total), 4),
        "cases": case_results,
    }


def _default_reference_predictions(cases: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """Synthesize expected baseline outputs from retrieval_context for harness self-checks."""
    outputs: Dict[str, str] = {}
    for case in cases:
        if case.get("expect_rbac_block"):
            outputs[case["id"]] = "Access Restricted: User role is not authorized for the requested district."
        elif case.get("expect_abstention"):
            outputs[case["id"]] = "Insufficient Governed Data (Abstained): No verified telemetry matches this request."
        else:
            outputs[case["id"]] = " ".join(case.get("retrieval_context", []))
    return outputs


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Nirdeshak DeepEval + Governance Eval Harness.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--predictions", type=Path, default=None, help="Optional JSON mapping case id -> model output.")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON summary report path.")
    parser.add_argument("--use-llm-judge", action="store_true", help="Enable DeepEval LLM judge metrics.")
    parser.add_argument("--judge-model", type=str, default=os.getenv("DEEPEVAL_JUDGE_MODEL", "gpt-4o-mini"))
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    cases = load_golden_dataset(args.dataset)
    preds = (
        json.loads(args.predictions.read_text(encoding="utf-8"))
        if args.predictions and args.predictions.is_file()
        else _default_reference_predictions(cases)
    )
    summary = evaluate_predictions_offline(cases, preds)

    if args.use_llm_judge:
        from deepeval import evaluate
        from deepeval.test_case import LLMTestCase

        ref_outputs = _default_reference_predictions(cases)
        metrics = build_deepeval_metrics(judge_model=args.judge_model)
        test_cases = [
            LLMTestCase(
                input=c["query"],
                actual_output=preds.get(c["id"], ""),
                expected_output=c.get("expected_output") or ref_outputs.get(c["id"], ""),
                retrieval_context=c.get("retrieval_context") or [""],
                context=c.get("retrieval_context") or [""],
            )
            for c in cases
        ]
        eval_res = evaluate(test_cases=test_cases, metrics=metrics)
        judge_totals: Dict[str, List[float]] = {}
        for tr in getattr(eval_res, "test_results", []) or []:
            for md in getattr(tr, "metrics_data", []) or []:
                if getattr(md, "score", None) is not None:
                    judge_totals.setdefault(md.name, []).append(float(md.score))
        summary["llm_judge_model"] = args.judge_model
        summary["llm_judge_scores"] = {
            name: round(sum(vals) / len(vals), 4)
            for name, vals in judge_totals.items()
            if vals
        }

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(json.dumps({k: v for k, v in summary.items() if k != "cases"}, indent=2))
    return 0 if summary["pass_rate"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
