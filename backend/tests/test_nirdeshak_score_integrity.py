"""Scores and trends shown to officers must match the records behind them."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from eureka.copilot import analytical_tools, tools
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.tools import CopilotPrincipal, TrendArgs, tool_district_profile, tool_trend
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.hermes import agent_tools
from eureka.scoring import media_totals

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


def test_failed_aggregation_is_not_scored_and_open_tickets_are_counted(monkeypatch):
    district = SimpleNamespace(
        district_code="MH-04", name_en="Thane", name_mr="ठाणे", division_code="DIV-KOK",
        display_order=1, centroid_lat=19.2, centroid_lon=72.9,
    )

    class Query:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *criteria):
            if len(self.rows) == 0 and "'OPEN'" in str(criteria[0].compile(compile_kwargs={"literal_binds": True})):
                self.rows = [("MH-04", 1)]
            return self

        def order_by(self, *_):
            return self

        join = order_by

        def all(self):
            return self.rows

    class Session:
        def query(self, *columns):
            return Query([district] if len(columns) == 1 else [])

    def timed_out(*_, **__):
        raise RuntimeError("statement timeout")

    @contextmanager
    def session():
        yield Session()

    monkeypatch.setattr(agent_tools, "sync_db_context", session)
    monkeypatch.setattr(agent_tools, "_query_36_districts_from_csv", lambda **_: {"source_status": "demo"})

    monkeypatch.setattr(media_totals, "district_media_totals", timed_out)
    assert agent_tools.tool_query_all_36_districts() == {"source_status": "demo"}
    monkeypatch.setattr(media_totals, "district_media_totals", lambda *_, **__: {})
    result = agent_tools.tool_query_all_36_districts()
    assert result["source_status"] == "live"
    assert result["districts"][0]["raw_metrics"]["active_crisis_tickets"] == 1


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
    assert "No events were recorded" in view.to_openui_lang()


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

    assert {i.metric: i.value for i in pack.items} == {"composite_index": 90.5, "recorded_events_last_7_days": 1}
    assert {i.entity for i in pack.items} == {"Thane (MH-04)"}


def test_days_follow_indian_time(scores, events):
    today = datetime.now(tools.IST).replace(hour=1, minute=0, second=0, microsecond=0)
    for zone in (timezone.utc, tools.IST):
        event = _event(0, 0.5)
        event.first_detected_at = (today - timedelta(days=1)).astimezone(zone)
        events.append(event)

    assert [p["value"] for p in _trend("volume")["data"]["points"]] == [0, 0, 0, 0, 0, 2, 0]


def test_state_average_uses_the_same_scale(monkeypatch):
    monkeypatch.setattr(
        tools,
        "tool_query_all_36_districts",
        lambda **_: {"source_status": "live", "districts": [], "statewide_overview": {"statewide_avg_composite_index": 0.8079}},
    )

    assert tools.district_scorecards()["statewide_overview"]["statewide_avg_composite_index"] == 80.79


def test_own_district_is_not_presented_as_first_in_the_state(scores):
    data = tools.district_scorecards()
    data["districts"][0]["rank"] = 2

    markup = ViewSpecBuilder.build_from_tool_result("league_table", {"data": data}).to_openui_lang()

    assert "Rank #2" in markup
    assert "Rank #1" not in markup and "Top Ranked" not in markup


@pytest.fixture
def empty_window(scores, monkeypatch):
    """A live database holding no events or tickets."""

    class Session:
        def execute(self, _):
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))

    @contextmanager
    def session():
        yield Session()

    monkeypatch.setattr(analytical_tools, "_db_available_fast", lambda: True)
    monkeypatch.setattr(analytical_tools, "sync_db_context", session)
    monkeypatch.setattr(analytical_tools, "_safe_eval_alerts", lambda *_: {})
    monkeypatch.setattr(analytical_tools, "_fetch_live_stgnn_risk_map", lambda *_: ({}, "OFFLINE"))
    monkeypatch.setattr(
        analytical_tools, "compute_rebuttal_feedback_loop", lambda *_a, **_k: {"total": 0, "summary": {}, "items": []}
    )


def test_empty_window_is_not_filled_with_all_time_figures(empty_window):
    result = analytical_tools.compare_districts(["MH-04", "MH-05"], window_days=7, user_claims=ADMIN)
    row = result["data"]["districts"][0]

    assert row["canonical_events_volume"] == 0
    assert row["mean_sentiment_polarity"] is None and row["negative_ratio"] is None
    assert row["open_rumor_tickets"] == 0


COLLECTOR = CopilotPrincipal(username="collector", role="District Collector", district_code="MH-04")


def test_spillover_without_authorised_neighbours_is_not_low_risk(empty_window):
    result = analytical_tools.graph_spillover_analysis("MH-04", user_claims=COLLECTOR)

    assert result["data"]["spillover_risk_index"] is None
    assert build_evidence_pack_from_tool_data("graph_spillover_analysis", result).items == []
    markup = ViewSpecBuilder.build_from_tool_result("graph_spillover_analysis", result).to_openui_lang()
    assert "cannot be assessed" in markup and "LOW" not in markup


def test_silent_neighbours_are_not_low_risk(empty_window):
    result = analytical_tools.graph_spillover_analysis("MH-04", user_claims=ADMIN)

    assert result["data"]["authorized_neighbor_count"] > 0
    assert result["data"]["spillover_risk_index"] is None
    assert result["data"]["risk_tier"] == "NOT_AVAILABLE"
    assert build_evidence_pack_from_tool_data("graph_spillover_analysis", result).items == []
    assert "LOW" not in ViewSpecBuilder.build_from_tool_result("graph_spillover_analysis", result).to_openui_lang()


def test_rebuttal_audit_without_tickets_claims_no_sla(empty_window):
    result = analytical_tools.rebuttal_impact_audit(user_claims=COLLECTOR)

    assert result["data"]["scope"] == "MH-04"
    assert result["data"]["sla_adherence"]["sla_adherence_pct"] is None
    assert "100" not in ViewSpecBuilder.build_from_tool_result("rebuttal_impact_audit", result).to_openui_lang()
