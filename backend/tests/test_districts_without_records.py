"""A district with no media records has no score, no rank and no place in an average."""

from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eureka.copilot import tools
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.core.reference_data import DISTRICTS
from eureka.db.models import MediaEvent
from eureka.hermes import agent_tools
from eureka.models.orm import District, Division

STATE = tools.CopilotPrincipal(username="test", role="DG State Admin")


@pytest.fixture
def records(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    for model in (Division, District, MediaEvent):
        model.__table__.create(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        for order, (code, division, name_en, name_mr, _former) in enumerate(DISTRICTS):
            session.add(District(district_code=code, division_code=division, name_en=name_en,
                                 name_mr=name_mr, display_order=order, is_active=True))

    @contextmanager
    def context():
        with sessions() as session:
            yield session

    monkeypatch.setattr(agent_tools, "sync_db_context", context)

    def add(*districts):
        with sessions.begin() as session:
            for name in districts:
                session.add(MediaEvent(record_id=name, district=name, event_type="Press Release",
                                       turnaround_time_mins=30, sentiment_score=0.5))

    yield add
    engine.dispose()


def _view(name, result):
    pack = build_evidence_pack_from_tool_data(name, result, scope="DG State Admin")
    return pack, ViewSpecBuilder.build_from_tool_result(name, result).model_dump_json()


def test_no_records_anywhere_gives_no_scores(records):
    result = tools.tool_league_table(STATE, tools.LeagueTableArgs())
    districts = result["data"]["districts"]
    assert len(districts) == 36
    assert {d["composite_index"] for d in districts} == {d["rank"] for d in districts} == {None}
    pack, view = _view("league_table", result)
    assert not [i for i in pack.items if i.metric in ("composite_index", "rank")]
    assert "No data" in view and "0 of 36" in view and "15.0" not in view


def test_partial_district_names_never_create_rankings(records):
    records("Mumbai", "Pune Rural", "Nagar", "Thane West", "Aurangabad")

    result = agent_tools.tool_query_all_36_districts()

    assert result["source_status"] == "live"
    assert len(result["districts"]) == 36
    for row in result["districts"]:
        assert row["composite_index"] is None
        assert row["rank"] is None
        assert row["raw_metrics"]["total_releases"] == 0
    overview = result["statewide_overview"]
    assert overview["scored_districts"] == overview["total_releases_logged"] == 0
    assert overview["statewide_avg_composite_index"] is None
    assert overview["top_performing_district"] is overview["lowest_performing_district"] is None


@pytest.mark.parametrize("name, code", [("MUMBAI CITY", "MH-01"), ("Mumbai Suburban", "MH-02")])
def test_only_exact_mumbai_district_contributes_to_rank_and_average(records, name, code):
    records("Mumbai", name, "Greater Mumbai", "Mumbai City South")

    result = agent_tools.tool_query_all_36_districts()

    assert result["source_status"] == "live"
    first, *others = result["districts"]
    assert first["district_code"] == code
    assert first["rank"] == 1
    assert first["raw_metrics"]["total_releases"] == 1
    assert all(row["rank"] is None and row["composite_index"] is None for row in others)
    overview = result["statewide_overview"]
    assert overview["scored_districts"] == overview["total_releases_logged"] == 1
    assert overview["statewide_avg_composite_index"] == first["composite_index"]


def test_district_name_must_belong_to_its_canonical_code(records):
    records("Mumbai City", "Mumbai")
    with agent_tools.sync_db_context() as session:
        session.get(District, "MH-02").name_en = "Mumbai"
        session.commit()

    result = agent_tools.tool_query_all_36_districts()

    assert result["source_status"] == "live"
    assert [row["district_code"] for row in result["districts"] if row["rank"]] == ["MH-01"]
    assert result["statewide_overview"]["total_releases_logged"] == 1


def test_unscored_districts_are_left_out_of_ranks_and_averages(records):
    records("Nashik", "Dhule")
    rollup = tools.tool_division_rollup(STATE, tools.DivisionRollupArgs(division="Nashik"))["data"]
    scores = [d["composite_index"] for d in rollup["districts"]]
    assert scores[2:] == [None] * 3
    assert rollup["average_composite_index"] == scores[0] == scores[1]
    assert rollup["scored_district_count"] == 2 and rollup["district_count"] == 5
    assert [d["rank"] for d in rollup["districts"]] == [1, 2, None, None, None]
    assert "Based on 2 of 5 districts" in _view("division_rollup", {"data": rollup})[1]


@pytest.mark.parametrize("sort_by", ["composite_index", "name_en", "response_velocity_sla", "crisis_sla"])
def test_every_sort_puts_unscored_districts_last(records, sort_by):
    records("Yavatmal")
    rows = tools.district_scorecards(sort_by=sort_by)["districts"]
    assert rows[0]["name_en"] == "Yavatmal"
    assert all(row["composite_index"] is None for row in rows[1:])


@pytest.mark.parametrize("name", ["district_profile", "pillar_breakdown", "compare_districts", "dossier_summary", "by_division"])
def test_every_view_says_no_data(records, name):
    records("Pune")
    if name == "compare_districts":
        result = tools.tool_compare_districts(STATE, tools.CompareDistrictsArgs(district_codes=["MH-07", "MH-04"]))
    elif name == "by_division":
        name, result = "league_table", {**tools.tool_league_table(STATE, tools.LeagueTableArgs()), "group_by": "division"}
    elif name == "pillar_breakdown":
        result = tools.tool_pillar_breakdown(STATE, tools.PillarBreakdownArgs(district_code="MH-04"))
    else:
        result = tools.tool_district_profile(STATE, tools.DistrictProfileArgs(district_code="MH-04"))
        if name == "dossier_summary":
            result = {"data": {"district_code": "MH-04", "profile": result["data"]}}
    view = _view(name, result)[1]
    assert "No data" in view or "no performance score yet" in view
    assert "None" not in view and "No data/100" not in view
