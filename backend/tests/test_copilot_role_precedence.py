"""District metadata and division labels cannot grant a role additional access."""

import pytest

from eureka.copilot import tools
from eureka.copilot.hybrid_retriever import resolve_allowed_districts


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected_read(*args, **kwargs):
        pytest.fail("Unauthorized request reached the data layer")

    monkeypatch.setattr(tools, "sync_db_context", unexpected_read)
    monkeypatch.setattr(tools, "get_source_status", lambda: "unavailable")
    monkeypatch.setattr(tools, "district_scorecards", unexpected_read)
    monkeypatch.setattr(tools, "tool_query_all_36_districts", unexpected_read)


def rollup(officer, division):
    return tools.tool_division_rollup(officer, tools.DivisionRollupArgs(division=division))


@pytest.mark.parametrize("role", [
    "District Collector", "DIO Desk", "ROLE_DISTRICT_COLLECTOR", "ROLE_DIO_DESK", "operator_konkan",
])
def test_district_role_wins_over_division_metadata(role, monkeypatch):
    officer = tools.CopilotPrincipal(username="test", role=role, district_code="MH-04", division="Konkan")
    for division in ("Konkan", "Mumbai", "DIV-KON"):
        assert rollup(officer, division)["error"] == "PERMISSION_DENIED"
    assert resolve_allowed_districts(officer) == (["MH-04"], None)
    assert tools.verify_district_authorization(officer, "MH-04") is None
    assert tools.verify_district_authorization(officer, "MH-03")
    assert tools.tool_active_rumors(officer, tools.ActiveRumorsArgs(district_code="MH-03"))["error"] == "PERMISSION_DENIED"

    monkeypatch.setattr(tools, "district_scorecards", lambda **kw: {
        "source_status": "demo",
        "districts": [{"district_code": "MH-03"}, {"district_code": "MH-04"}],
        "statewide_overview": {"scored_districts": 2},
    })
    data = tools.tool_league_table(officer, tools.LeagueTableArgs())["data"]
    assert [row["district_code"] for row in data["districts"]] == ["MH-04"]
    assert "statewide_overview" not in data


@pytest.mark.parametrize(("role", "district", "division"), [
    ("District Collector", None, "Konkan"),
    ("DIO Desk", "MH-99", "Konkan"),
    ("Division Head", "MH-04", None),
    ("Division Head", "MH-04", "unknown"),
    ("", "MH-04", "Konkan"),
    ("  ", None, None),
    ("unassigned", "MH-04", "Konkan"),
    ("unassigned", None, None),
    ("not_admin", None, None),
    ("division trainee", "MH-04", "Konkan"),
    ("former collector", "MH-04", "Konkan"),
    ("observer trainee", None, None),
])
def test_invalid_clearance_cannot_read_any_scope(role, district, division):
    officer = tools.CopilotPrincipal(username="test", role=role, district_code=district, division=division)
    assert rollup(officer, "Konkan")["error"] == "PERMISSION_DENIED"
    assert tools.tool_league_table(officer, tools.LeagueTableArgs())["error"] == "PERMISSION_DENIED"
    assert tools.tool_active_rumors(officer, tools.ActiveRumorsArgs())["error"] == "PERMISSION_DENIED"
    assert tools.verify_district_authorization(officer, "MH-04")
    assert resolve_allowed_districts(officer)[0] == []


@pytest.mark.parametrize(("role", "claim", "requested"), [
    ("DG State Admin", None, "Pune"),
    ("ROLE_CABINET_OBSERVER", None, "Konkan"),
    ("Division Head", "Konkan", "Mumbai"),
    ("ROLE_DIVISION_HEAD", "DIV-PUN", "DIV-PUN"),
    ("director_konkan", None, "DIV-KON"),
])
def test_authorized_roles_keep_rollups_with_district_metadata(monkeypatch, role, claim, requested):
    officer = tools.CopilotPrincipal(username="test", role=role, district_code="MH-01", division=claim)
    codes = tools._resolve_division_district_list(requested)
    monkeypatch.setattr(tools, "district_scorecards", lambda division, **kw: {
        "source_status": "demo",
        "districts": [
            {"district_code": code, "composite_index": None}
            for code in tools._resolve_division_district_list(division)
        ],
    })
    rows = rollup(officer, requested)["data"]["districts"]
    assert [row["district_code"] for row in rows] == codes


@pytest.mark.parametrize("role", ["DIO Desk", "Division Head"])
def test_neighbor_graph_never_crosses_officer_scope(monkeypatch, role):
    officer = tools.CopilotPrincipal(username="test", role=role, district_code="MH-04", division="Konkan")
    monkeypatch.setattr(tools, "tool_query_all_36_districts", lambda **kw: {"districts": []})
    monkeypatch.setattr(tools, "_NEIGHBOR_ADJACENCY", {
        "MH-04": ["MH-03", "MH-07"], "MH-03": ["MH-05", "MH-08"], "MH-07": ["MH-06"],
    })
    graph = tools.tool_neighbors(officer, tools.NeighborsArgs(district_code="MH-04", max_hops=2))["data"]
    expected = {"MH-04"} if role == "DIO Desk" else {"MH-03", "MH-04", "MH-05"}
    assert {node["id"] for node in graph["nodes"]} == expected
    assert all({edge["from"], edge["to"]} <= expected for edge in graph["edges"])
