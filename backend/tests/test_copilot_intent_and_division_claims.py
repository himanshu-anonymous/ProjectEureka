"""Offline regressions for the intent gate, fast paths and division claims."""

import pytest

from eureka.api.auth import normalize_division_claim, resolve_division_district_codes
from eureka.copilot import intent_router, retrieval_tool, tools
from eureka.copilot.hybrid_retriever import resolve_allowed_districts
from eureka.copilot.intent_gate import classify_nirdeshak_intent
from eureka.hermes import agent_tools
from eureka.core.reference_data import DISTRICTS, DIVISIONS, REVENUE_DIVISIONS, VALID_DISTRICT_CODES
from eureka.models.enums import UserRole


@pytest.mark.parametrize("query", [
    "Thanks, show pending tickets",
    "Thank you, help me find overdue cases",
    "Hello, list open tickets Nirdeshak",
    "Hi, show pending items, how are you?",
    "धन्यवाद, प्रलंबित तिकिटे दाखवा",
    "आभार, लंबित टिकट दिखाओ",
    "Thank you so much, show pending tickets",
])
def test_greeting_does_not_hide_a_request(query):
    assert classify_nirdeshak_intent(query).requires_retrieval


@pytest.mark.parametrize("query", [
    "Thanks, that helps!",
    "Thank you very much",
    "Thank you so much",
    "Thanks a lot sir",
    "Thank you, that was helpful",
    "धन्यवाद साहेब, खूप मदत झाली",
    "Hello Nirdeshak, how are you?",
    "Good morning Nirdeshak, ready for today's briefing?",
    "नमस्ते, कैसे हैं?",
])
def test_pure_greeting_remains_conversational(query):
    intent = classify_nirdeshak_intent(query)
    assert intent.intent_type == "chitchat_greeting"
    assert not intent.requires_retrieval


@pytest.mark.parametrize(("query", "expected"), [
    ("Show pending SLA status for Thane", "active_rumors"),
    ("Thane SLA queue status", "active_rumors"),
    ("Thane overdue SLA tickets and performance", "active_rumors"),
    ("ठाणे प्रलंबित SLA स्थिती दाखवा", "active_rumors"),
    ("ठाणे लंबित SLA टिकट की स्थिति", "active_rumors"),
    ("Show overdue SLAs in Thane", "active_rumors"),
    ("ठाणे SLAची प्रलंबित तिकिटे", "active_rumors"),
    ("Thane profile and active rumors", "active_rumors"),
    ("Thane district status and crisis SLA performance", "district_profile"),
    ("ठाणे जिल्ह्याची सद्यस्थिती आणि संकट SLA कामगिरी दाखवा", "district_profile"),
    ("Thane district profile", "district_profile"),
    ("Show Thane island news", "district_profile"),
])
def test_sla_queue_and_profile_routes(monkeypatch, query, expected):
    principal = tools.CopilotPrincipal(username="test", role="Division Head", division="Konkan")
    monkeypatch.setattr(intent_router, "tool_active_rumors", lambda *_: {})
    monkeypatch.setattr(intent_router, "tool_district_profile", lambda *_: {})
    monkeypatch.setattr("eureka.copilot.retrieval_tool.tool_search_media_and_text", lambda *_: {})
    name, args, _ = intent_router.match_fast_path(query, principal)
    assert name == expected
    assert args["district_code"] == "MH-04"


@pytest.mark.parametrize("claim", [
    *(code for code, *_ in DIVISIONS),
    *(name for _, name, *_ in DIVISIONS),
    "director_konkan",
])
def test_division_claim_preserves_exact_scope_through_normalization(claim):
    if claim in {"DIV-KON", "director_konkan"}:
        expected = set(REVENUE_DIVISIONS["Konkan"])
    elif claim in REVENUE_DIVISIONS:
        expected = set(REVENUE_DIVISIONS[claim])
    else:
        code = next(code for code, name, *_ in DIVISIONS if claim in (code, name))
        expected = {district for district, div, *_ in DISTRICTS if div == code}

    raw = f" {claim.swapcase()} "
    normalized = normalize_division_claim(raw, UserRole.DIVISION_HEAD)
    for division in (raw, normalized):
        principal = tools.CopilotPrincipal(username="test", role="Division Head", division=division)
        assert set(resolve_division_district_codes(division)) == expected
        assert resolve_allowed_districts(principal) == (sorted(expected), None)
        assert {
            code for code in VALID_DISTRICT_CODES
            if tools.verify_district_authorization(principal, code) is None
        } == expected


@pytest.mark.parametrize("claim", [None, "", "unknown", "Pune,Konkan", "DIV-PUN|DIV-KOL"])
def test_invalid_division_does_not_grant_a_default_scope(monkeypatch, claim):
    principal = tools.CopilotPrincipal(username="test", role="Division Head", division=claim)
    assert resolve_division_district_codes(claim) == []
    assert resolve_allowed_districts(principal)[0] == []
    assert tools.verify_district_authorization(principal, "MH-04")
    assert tools.verify_district_authorization(principal, "MH-07")
    monkeypatch.setattr(tools, "get_source_status", lambda: "unavailable")
    assert tools.tool_active_rumors(principal, tools.ActiveRumorsArgs())["error"] == "PERMISSION_DENIED"
    assert tools.tool_league_table(principal, tools.LeagueTableArgs())["error"] == "PERMISSION_DENIED"
    args = tools.DivisionRollupArgs(division="Konkan")
    assert tools.tool_division_rollup(principal, args)["error"] == "PERMISSION_DENIED"
    monkeypatch.setattr(retrieval_tool, "get_source_status", lambda: "unavailable")
    search = retrieval_tool.SearchMediaAndTextArgs(query="pending tickets")
    assert retrieval_tool.tool_search_media_and_text(principal, search)["error"] == "PERMISSION_DENIED"


def test_requested_division_can_only_narrow_the_claim():
    head = tools.CopilotPrincipal(username="test", role="Division Head", division="Pune")
    assert resolve_allowed_districts(head, division="DIV-PUN") == (["MH-07", "MH-08", "MH-09"], None)
    assert resolve_allowed_districts(head, division="DIV-PUN", district_code="MH-10")[1]
    assert resolve_allowed_districts(head, division="DIV-KOL")[1]


def test_explicit_director_role_retains_konkan_access():
    director = tools.CopilotPrincipal(username="test", role="director_konkan")
    assert resolve_allowed_districts(director) == (REVENUE_DIVISIONS["Konkan"], None)
    assert tools.verify_district_authorization(director, "MH-12") is None
    assert tools.verify_district_authorization(director, "MH-10")


@pytest.mark.parametrize("query", ["Can you help me?", "Please help me"])
def test_help_request_is_answered_without_retrieval(query):
    assert classify_nirdeshak_intent(query).intent_type == "capability_help"


@pytest.mark.parametrize("claim", [*(c for c, *_ in DIVISIONS), *(n for _, n, *_ in DIVISIONS)])
def test_league_table_covers_the_whole_claimed_division(claim):
    result = agent_tools._query_36_districts_from_csv(division=claim)
    assert {d["district_code"] for d in result["districts"]} == set(resolve_division_district_codes(claim))


def test_unknown_division_filter_matches_nothing():
    assert agent_tools._query_36_districts_from_csv(division="unknown")["districts"] == []
    assert len(agent_tools._query_36_districts_from_csv()["districts"]) == 36


@pytest.mark.parametrize(("claim", "requested", "allowed"), [
    ("DIV-NSK", "Nashik", True),
    ("DIV-KON", "Konkan", True),
    ("Konkan", "Mumbai", True),
    ("DIV-PUN", "Pune", False),
    ("DIV-NSK", "Nagpur", False),
    ("DIV-NSK", "unknown", False),
])
def test_division_rollup_allows_only_districts_inside_the_claim(monkeypatch, claim, requested, allowed):
    monkeypatch.setattr(tools, "tool_query_all_36_districts", lambda **kw: agent_tools._query_36_districts_from_csv(kw["division"]))
    head = tools.CopilotPrincipal(username="test", role="Division Head", division=claim)
    result = tools.tool_division_rollup(head, tools.DivisionRollupArgs(division=requested))
    assert (result.get("error") != "PERMISSION_DENIED") is allowed
    if allowed:
        codes = {d["district_code"] for d in result["data"]["districts"]}
        assert codes == set(resolve_division_district_codes(requested))
