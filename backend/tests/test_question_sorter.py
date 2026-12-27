"""The trained sorter only picks a tool for questions the keyword rules missed, and never decides access."""

import json
from pathlib import Path

import pytest

from eureka.copilot import intent_router, question_sorter
from eureka.copilot.records import args_for_question
from eureka.copilot.tools import CopilotPrincipal
from eureka.models.enums import UserRole

STATE = CopilotPrincipal(username="dg", role=UserRole.DG_STATE_ADMIN)
PALGHAR = CopilotPrincipal(username="dio", role=UserRole.DIO_DESK, district_code="MH-03")


@pytest.fixture
def sorter(monkeypatch):
    asked = []

    def answer(kind):
        monkeypatch.setattr(intent_router, "sort_question", lambda query: asked.append(query) or kind)
        return asked

    return answer


@pytest.mark.parametrize("kind,question,tool", [
    ("rumours", "is this whatsapp forward real", "active_rumors"),
    ("neighbours", "what surrounds Nashik", "neighbors"),
    ("trend", "is Beed slipping", "trend"),
    ("forecast", "is trouble coming in Beed", "forecast"),
    ("ranking", "who came last", "league_table"),
])
def test_sorter_picks_the_tool_when_no_rule_matches(sorter, kind, question, tool):
    sorter(kind)
    assert intent_router.match_fast_path(question, STATE)[0] == tool


def test_an_unrelated_question_about_a_district_gets_no_district_profile(sorter):
    sorter("other")
    assert intent_router.match_fast_path("best hotel in Satara", STATE) is None


def test_a_district_score_is_answered_even_when_the_sorter_says_other(sorter):
    sorter("other")
    assert intent_router.match_fast_path("Sangli score how many", STATE)[0] == "district_profile"


def test_the_sorter_tells_a_verified_share_from_a_news_count(sorter, monkeypatch):
    from eureka.copilot import news, records

    monkeypatch.setattr(news, "verified_share_for_question", lambda *a: (news.VerifiedShareArgs(), {"data": {}}))
    monkeypatch.setattr(records, "records_for_question", lambda *a, **k: (records.RecordsOverviewArgs(), {"data": {}}))
    sorter("verified")
    assert intent_router.match_fast_path("how many news stories turned out true in Pune", STATE)[0] == "verified_share"
    sorter("releases")
    assert intent_router.match_fast_path("how many news stories in Pune", STATE)[0] == "records_overview"


def test_keyword_rules_come_first(sorter):
    asked = sorter("ranking")
    assert intent_router.match_fast_path("active rumors in Pune", STATE)[0] == "active_rumors"
    assert asked == []


def test_an_unsure_or_missing_sorter_changes_nothing(sorter):
    sorter(None)
    assert intent_router.match_fast_path("Beed", STATE)[0] == "district_profile"
    assert intent_router.match_fast_path("who came", STATE) is None


@pytest.mark.parametrize("question", ["पुणे जिल्ह्याचा स्कोर", "नागपुर जिले का हाल", "how is Nashik district"])
def test_a_named_district_is_never_answered_for_its_division(sorter, question):
    sorter("division")
    assert intent_router.match_fast_path(question, STATE)[0] == "district_profile"


def test_the_sorter_cannot_open_another_district(sorter):
    sorter("neighbours")
    result = intent_router.match_fast_path("what surrounds Pune", PALGHAR)[2]
    assert result["error"] == "PERMISSION_DENIED"


def test_free_wording_keeps_only_real_subjects():
    assert args_for_question("why are people upset over water in Beed", STATE, free_wording=True).query == "water"
    assert args_for_question("catch me up on Beed", STATE, free_wording=True).query == ""


def test_classify_returns_the_strongest_label():
    label, sure = question_sorter.classify([1.0, 0.0], {"labels": ["a", "b"], "weights": [[2, 0], [0, 2]], "bias": [0, 0]})
    assert label == "a" and 0.88 < sure < 0.89


def test_low_confidence_and_outages_are_ignored(monkeypatch):
    from eureka.processor import onnx_reranker

    for reply, expected in ((["mood", 0.59], None), (["mood", 0.61], "mood"), (None, None)):
        monkeypatch.setattr(onnx_reranker, "dispatch_ml_task", lambda *args, reply=reply, **kwargs: reply)
        assert question_sorter.sort_question("x") == expected

    def down(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(onnx_reranker, "dispatch_ml_task", down)
    assert question_sorter.sort_question("x") is None


def test_sorter_is_off_without_a_matching_embedding_model(monkeypatch, tmp_path):
    (tmp_path / "sorter.json").write_text(json.dumps({"embedding_model": "old", "labels": [], "weights": [], "bias": []}))
    (tmp_path / "manifest.json").write_text(json.dumps({"sha256": {"model.onnx": "new"}}))
    monkeypatch.setenv("QUESTION_SORTER_DIR", str(tmp_path))
    monkeypatch.setenv("EMBEDDINGS_MODEL_DIR", str(tmp_path))
    question_sorter._weights.cache_clear()
    assert question_sorter._weights() is None
    question_sorter._weights.cache_clear()


def test_evaluation_questions_are_never_practice_questions():
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("trainer", root / "scripts" / "train_question_sorter.py")
    trainer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trainer)
    practice = {text.lower() for text, _, _ in trainer.practice_questions(700, seed=7)}
    for name in ("question_sorter_test", "question_normalizer_test", "question_normalizer_final", "question_normalizer_gate", "nirdeshak_questionnaire_100", "nirdeshak_heldout_45", "nirdeshak_boundary_24"):
        data = json.loads((root / "evals" / f"{name}.json").read_text(encoding="utf-8"))
        cases = data if isinstance(data, list) else data.get("cases") or data["questions"]
        assert practice.isdisjoint(case["query"].lower() for case in cases)
