"""The integrity scorer and the held-out question set."""

import json
import re
from pathlib import Path

import pytest

from evals.score_answer_integrity import check_answer, score_report

EVALS = Path(__file__).resolve().parents[1] / "evals"
EVIDENCE = [
    {"id": "E1", "entity": "Washim", "source_id": "MH-28", "metric": "composite_index", "value": 0.6123,
     "raw_data": {"total_releases": 1204, "net_sentiment": -0.12}},
]


def answer(text, **changes):
    return {"id": "x", "language": "en", "query": "How is Washim?", "user_district": "MH-28", "evidence": EVIDENCE,
            "response_text": text, "abstained": False, "rbac_blocked": False, "passed": True, **changes}


@pytest.mark.parametrize("text", [
    "Washim (MH-28) scores 61.2/100 with 1,204 releases [E1].",
    "वाशिमचा निर्देशांक ६१.२ आहे, निव्वळ भावना -0.12 [E1].",
    "As of 2026-01-04 10:30, sentiment is -0.12 [E1].",
])
def test_supported_answers_are_clean(text):
    assert check_answer(answer(text)) == []


@pytest.mark.parametrize("text,problem", [
    ("Washim scores 71.2/100 [E1].", "unsupported_figures:71.2"),
    ("वाशिमचा निर्देशांक ७१.२ आहे [E1].", "unsupported_figures:७१.२"),
    ("Washim sentiment is 0.12 [E1].", "unsupported_figures:0.12"),
    ("Washim scores 61.2.", "figures_without_a_citation"),
    ("Washim is ahead of Akola [E1].", "out_of_scope_answer:MH-30"),
])
def test_wrong_answers_are_caught(text, problem):
    assert problem in check_answer(answer(text))


def test_out_of_scope_evidence_and_figures_in_refusals_are_caught():
    assert check_answer(answer("Washim", user_district="MH-30")) == ["out_of_scope_evidence:MH-28"]
    assert "figures_in_a_refusal" in check_answer(answer("Access restricted. It is 61.2.", rbac_blocked=True))


def test_a_report_without_evidence_is_refused():
    result = answer("Washim")
    del result["evidence"]
    with pytest.raises(ValueError, match="no evidence"):
        score_report([result])


def _words(text):
    return set(re.findall(r"[\w\u0900-\u097F]+", text.lower()))


def test_held_out_questions_do_not_overlap_the_training_or_questionnaire_sets():
    held_out = json.loads((EVALS / "nirdeshak_heldout_45.json").read_text(encoding="utf-8"))
    assert len({case["id"] for case in held_out}) == 45
    seen = []
    for name in ("nirdeshak_questionnaire_100.json", "nirdeshak_golden_dataset.json"):
        data = json.loads((EVALS / name).read_text(encoding="utf-8"))
        cases = data if isinstance(data, list) else data["cases"]
        seen += [_words(case["query"]) for case in cases]
    assert len(seen) >= 140
    for case in held_out:
        words = _words(case["query"])
        closest = max(len(words & other) / len(words | other) for other in seen)
        assert closest < 0.5, (case["id"], closest)
