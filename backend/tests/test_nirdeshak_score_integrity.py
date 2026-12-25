"""Scores and trends shown to officers must match the records behind them."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from eureka.copilot import tools
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.tools import CopilotPrincipal, TrendArgs, tool_district_profile, tool_trend
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.hermes import agent_tools

ADMIN = CopilotPrincipal(username="dg", role="DG State Admin")
PILLARS = {
    "response_velocity_sla": 0.9,
    "evidence_grounding_provenance": 1.0,
    "public_sentiment_risk": 0.8,
}


@pytest.fixture
def scores(monkeypatch):
    def query(**_):
        return {
            "source_status": "live",
            "districts": [{
                "district_code": "MH-04",
                "name_en": "Thane",
                "name_mr": "ठाणे",
                "rank": 1,
                "composite_index": 0.905,
                "pillars": dict(PILLARS),
                "raw_metrics": {"total_releases": 12, "net_sentiment": 0.6, "active_crisis_tickets": 2},
            }],
        }

    monkeypatch.setattr(tools, "tool_query_all_36_districts", query)
    return query


@pytest.fixture
def events(monkeypatch):
    rows = []

    @contextmanager
    def session():
        yield SimpleNamespace(scalars=lambda _: rows, execute=lambda _: None)

    monkeypatch.setattr(tools, "sync_db_context", session)
    return rows


def _event(days_ago, sentiment):
    return SimpleNamespace(
        first_detected_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        sentiment_score=sentiment,
        sentiment_label=None,
    )


def _trend(metric, days=7):
    return tool_trend(ADMIN, TrendArgs(district_code="MH-04", metric=metric, days=days))


def test_index_is_out_of_100_and_equals_its_pillars(scores):
    data = tool_district_profile(ADMIN, tools.DistrictProfileArgs(district_code="MH-04"))["data"]

    assert data["composite_index"] == 90.5
    assert data["pillars"] == {
        "response_velocity_sla": 31.5,
        "evidence_grounding_provenance": 35.0,
        "public_sentiment_risk": 24.0,
    }
    assert sum(data["pillars"].values()) == data["composite_index"]


@pytest.mark.parametrize("tool", ["district_profile", "league_table", "compare_districts", "division_rollup"])
def test_views_show_the_real_pillar_scores(scores, tool):
    data = tools.district_scorecards()
    if tool == "district_profile":
        data = data["districts"][0]
    elif tool == "division_rollup":
        data = {**data, "division": "Konkan", "average_composite_index": 90.5}

    markup = ViewSpecBuilder.build_from_tool_result(tool, {"data": data}).to_openui_lang()

    assert all(points in markup for points in ("31.5", "35.0", "24.0", "90.5"))


def test_seed_scores_are_never_labelled_live(monkeypatch):
    @contextmanager
    def unavailable():
        raise RuntimeError("scoring query timed out")
        yield

    monkeypatch.setattr(agent_tools, "sync_db_context", unavailable)
    monkeypatch.setattr(tools, "get_source_status", lambda: "live")

    result = tool_district_profile(ADMIN, tools.DistrictProfileArgs(district_code="MH-04"))

    assert result["source_status"] == "demo"
    assert result["data"]["source_status"] == "demo"


def test_failed_aggregation_does_not_become_a_zero_score(monkeypatch):
    district = SimpleNamespace(name_en="Thane", division_code="DIV-KOK")

    class Session:
        def query(self, *_):
            return SimpleNamespace(
                filter=lambda *_: SimpleNamespace(order_by=lambda *_: SimpleNamespace(all=lambda: [district]))
            )

        def execute(self, _):
            raise RuntimeError("statement timeout")

    @contextmanager
    def session():
        yield Session()

    monkeypatch.setattr(agent_tools, "sync_db_context", session)
    monkeypatch.setattr(agent_tools, "_query_36_districts_from_csv", lambda **_: {"source_status": "demo"})

    assert agent_tools.tool_query_all_36_districts() == {"source_status": "demo"}


def test_volume_trend_counts_recorded_events(scores, events):
    events += [_event(1, 0.5), _event(1, -0.1), _event(3, 0.2)]

    data = _trend("volume")["data"]

    assert [p["value"] for p in data["points"]] == [0, 0, 0, 1, 0, 2, 0]
    assert data["event_count"] == 3
    assert data["gaps"] == []


def test_sentiment_trend_leaves_out_days_without_events(scores, events):
    events += [_event(1, 0.5), _event(1, -0.1)]

    data = _trend("sentiment")["data"]

    assert [p["value"] for p in data["points"]] == [0.2]


def test_index_trend_says_history_is_not_recorded(scores, events):
    events.append(_event(1, 0.5))

    data = _trend("composite_index")["data"]

    assert data["metric"] == "volume"
    assert any("not recorded for the index" in gap for gap in data["gaps"])


def test_empty_window_shows_the_gap_and_no_chart(scores, events):
    result = _trend("sentiment")

    view = ViewSpecBuilder.build_from_tool_result("trend", result)

    assert result["data"]["points"] == []
    assert "LineChart" not in {c.component for c in view.components}
    assert "No verified events" in view.to_openui_lang()


def test_trend_reports_an_outage(scores, monkeypatch):
    @contextmanager
    def unavailable():
        raise RuntimeError("down")
        yield

    monkeypatch.setattr(tools, "sync_db_context", unavailable)

    assert _trend("volume")["error"] == "DATA_UNAVAILABLE"


def test_trend_evidence_matches_the_records(scores, events):
    events.append(_event(1, 0.5))

    pack = build_evidence_pack_from_tool_data("trend", _trend("volume"))

    assert {i.metric: i.value for i in pack.items} == {"composite_index": 90.5, "verified_events_last_7_days": 1}
    assert {i.entity for i in pack.items} == {"Thane (MH-04)"}
