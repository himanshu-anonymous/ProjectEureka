"""Before and after comparisons: the wording is cautious and every officer sees only their own area."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from eureka.api.auth import create_access_token
from eureka.api.routers import tracking_router
from eureka.copilot.news import recent_news
from eureka.copilot.tools import CopilotPrincipal
from eureka.insights.tracking import compare, fisher_p, track
from eureka.models.enums import UserRole
from eureka.models.orm import EventSourceLink, HumanReviewAction, TrackedAnnouncement
from pipeline_db import PipelineDb, canonical_event, normalized_record, raw_event

URL = "/api/v1/tracking"
DAY, TODAY = date(2026, 6, 15), date(2026, 7, 30)


def login(name, role, district=None, division=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district, division=division)}"}


ADMIN = login("dg", UserRole.DG_STATE_ADMIN)
DEMO = login("Dev.Mankshu", UserRole.DG_STATE_ADMIN)
PUNE_DESK = login("dio.pune", UserRole.DIO_DESK, "MH-07")
PUNE_COLLECTOR = login("collector.pune", UserRole.DISTRICT_COLLECTOR, "MH-07")
THANE_COLLECTOR = login("collector.thane", UserRole.DISTRICT_COLLECTOR, "MH-04")
KONKAN = login("konkan", UserRole.DIVISION_HEAD, division="Konkan")


def stories(day, offset, negative, other, district="MH-07"):
    date_ = (day + timedelta(days=offset)).isoformat()
    return [
        {"source_id": str(uuid.uuid4()), "title": uuid.uuid4().hex, "date": date_, "district_code": district, "tone": tone}
        for tone in ["negative"] * negative + ["neutral"] * other
    ]


def both(before, after, day=DAY):
    return stories(day, -1, *before) + stories(day, 1, *after)


@pytest.mark.parametrize("before,after,status,change", [
    ((2, 18), (12, 8), "worse", 50.0),
    ((12, 8), (2, 18), "better", -50.0),
    ((2, 3), (3, 2), "no_clear_change", 20.0),
    ((100, 900), (150, 850), "no_clear_change", 5.0),
    ((4, 0), (0, 20), "not_enough_data", None),
    ((0, 6), (0, 6), "no_clear_change", 0.0),
    ((0, 5), (3, 2), "no_clear_change", 60.0),
])
def test_a_verdict_needs_both_ten_points_and_the_test(before, after, status, change):
    result = compare(both(before, after), DAY, 7, TODAY)
    assert (result["status"], result["change_points"]) == (status, change)


def test_the_announcement_day_and_days_outside_the_window_are_left_out():
    items = stories(DAY, 0, 9, 0) + stories(DAY, -4, 9, 0) + stories(DAY, 4, 9, 0) + stories(DAY, -3, 1, 0) + stories(DAY, 3, 0, 1)
    result = compare(items, DAY, 3, TODAY)
    assert (result["before"]["total"], result["after"]["total"]) == (1, 1)
    assert (result["before"]["start"], result["before"]["end"]) == ("2026-06-12", "2026-06-14")
    assert (result["after"]["start"], result["after"]["end"]) == ("2026-06-16", "2026-06-18")
    assert result["before"]["shares"] is None


def test_an_unfinished_period_says_how_many_days_are_left():
    result = compare(both((0, 9), (9, 0)), DAY, 7, DAY + timedelta(days=7))
    assert (result["status"], result["days_left"], result["change_points"]) == ("running", 1, None)
    assert compare([], DAY, 7, DAY + timedelta(days=8))["status"] == "not_enough_data"


def test_the_fisher_test():
    assert fisher_p(0, 5, 3, 5) == pytest.approx(1 / 6)
    assert fisher_p(1, 10, 11, 14) == pytest.approx(0.002759, abs=0.000001)
    assert fisher_p(0, 10, 0, 10) == 1.0
    assert fisher_p(1500, 5000, 1700, 5000) < 0.001 < fisher_p(1500, 5000, 1510, 5000)


def test_the_untagged_limit_applies_to_each_side():
    before, after, unknown = stories(DAY, -1, 0, 30), stories(DAY, 1, 6, 0), stories(DAY, 1, 0, 3)
    tags = {item["source_id"]: ["DEPT-HOME"] for item in before + after}
    result = track(before + after + unknown, tags, DAY, 7, None, "DEPT-HOME", TODAY)
    assert (result["status"], result["reason"]) == ("not_enough_data", "untagged")


def test_department_district_background_and_untagged_stories():
    mine, rest, elsewhere = both((0, 6), (6, 0)), both((3, 3), (3, 3)), both((9, 0), (0, 9))
    for item in elsewhere:
        item["district_code"] = "MH-04"
    tags = {item["source_id"]: ["DEPT-HOME"] for item in mine + elsewhere} | {item["source_id"]: [] for item in rest}
    result = track(mine + rest + elsewhere, tags, DAY, 7, "MH-07", "DEPT-HOME", TODAY)
    assert (result["status"], result["before"]["total"], result["after"]["total"]) == ("worse", 6, 6)
    assert (result["background"]["status"], result["background"]["change_points"]) == ("no_clear_change", 0.0)
    assert track(mine + rest, tags, DAY, 7, None, None, TODAY)["background"] is None

    untagged = stories(DAY, 1, 0, 7)
    result = track(mine + rest + untagged, tags, DAY, 7, "MH-07", "DEPT-HOME", TODAY)
    assert (result["status"], result["reason"], result["change_points"]) == ("not_enough_data", "untagged", None)
    assert (result["before"]["shares"], result["background"]) == (None, None)
    assert track(mine + rest + untagged[:3], tags, DAY, 7, "MH-07", "DEPT-HOME", TODAY)["status"] == "worse"


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    monkeypatch.setattr(tracking_router, "sync_db_context", database.context)
    return database


@pytest.fixture
def reads(monkeypatch):
    calls = []
    monkeypatch.setattr("eureka.copilot.news.recent_news", lambda principal, start, end, **_: calls.append((principal, start, end)) or [])
    return calls


@pytest.fixture
def client(db, reads):
    app = FastAPI()
    app.include_router(tracking_router.router)
    return TestClient(app)


def body(district="MH-07", days_ago=20, **change):
    announced = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return {"title": "New water scheme", "announced_at": announced.isoformat(), "window_days": 7, "district_code": district, **change}


def listed(client, who):
    return [item["district_code"] for item in client.get(URL, headers=who).json()["items"]]


@pytest.mark.parametrize("change", [
    {"title": "  abc  "}, {"window_days": 5}, {"days_ago": -1}, {"days_ago": 91}, {"department_code": "DEPT-NONE"},
    {"source_url": "javascript:alert(1)"}, {"source_url": "https://example.com/" + "म" * 300},
])
def test_a_bad_announcement_is_refused(db, client, change):
    days_ago = change.pop("days_ago", 20)
    assert client.post(URL, json=body(days_ago=days_ago, **change), headers=ADMIN).status_code == 422
    assert db.all(select(TrackedAnnouncement)) == []


def test_officers_add_only_inside_their_area_and_visitors_not_at_all(db, client):
    for who, district in ((THANE_COLLECTOR, "MH-07"), (PUNE_DESK, None), (KONKAN, "MH-07"), (ADMIN, "MH-99")):
        assert client.post(URL, json=body(district), headers=who).status_code == 403
    assert client.post(URL, json=body()).status_code in (401, 403)
    assert client.get(URL).status_code in (401, 403)
    assert db.all(select(TrackedAnnouncement)) == []


def test_each_officer_lists_their_own_area_and_news_is_read_once(client, reads):
    client.post(URL, json=body(None), headers=ADMIN)
    client.post(URL, json=body("MH-07", days_ago=40, window_days=14), headers=PUNE_DESK)
    client.post(URL, json=body("MH-04", days_ago=2), headers=ADMIN)
    assert sorted(listed(client, ADMIN), key=str) == ["MH-04", "MH-07", None]
    reads.clear()
    assert listed(client, PUNE_DESK) == ["MH-07"]
    assert listed(client, KONKAN) == ["MH-04"]
    assert len(reads) == 2
    principal, start, end = reads[0]
    assert (principal.role, principal.district_code, (end - start).days) == (UserRole.DIO_DESK, "MH-07", 28)

    page = client.get(URL, headers=PUNE_DESK).json()
    assert (page["can_create"], page["statewide"], [d["code"] for d in page["districts"]], len(page["departments"])) == (True, False, ["MH-07"], 21)
    assert client.get(URL, headers=ADMIN).json()["statewide"] is True
    assert (page["verified_only"], client.get(URL, headers=ADMIN).json()["verified_only"]) == (True, False)


def test_only_the_last_120_days_are_listed_so_the_read_stays_bounded(db, client, reads):
    client.post(URL, json=body(), headers=ADMIN)
    for days in (119, 121, 900):
        db.add(TrackedAnnouncement(
            id=uuid.uuid4(), title=f"Old {days}", announced_at=datetime.now(timezone.utc) - timedelta(days=days),
            window_days=7, district_code="MH-07", created_by="dg",
        ))
    titles = [item["title"] for item in client.get(URL, headers=ADMIN).json()["items"]]
    assert titles == ["New water scheme", "Old 119"]
    assert (reads[-1][2] - reads[-1][1]).days <= 128


def test_unreadable_news_is_said_plainly_and_an_empty_list_reads_nothing(client, reads, monkeypatch):
    assert client.get(URL, headers=ADMIN).json()["items"] == [] and reads == []
    client.post(URL, json=body(), headers=ADMIN)
    monkeypatch.setattr("eureka.copilot.news.recent_news", lambda *args, **kwargs: None)
    assert client.get(URL, headers=ADMIN).status_code == 503


def test_only_the_creator_or_state_admin_removes_and_both_actions_are_logged(db, client):
    path = f"{URL}/{client.post(URL, json=body(), headers=PUNE_DESK).json()['id']}"
    assert client.delete(path, headers=THANE_COLLECTOR).status_code == 404
    assert client.delete(path, headers=PUNE_COLLECTOR).status_code == 403
    assert client.delete(path, headers=DEMO).status_code == 403
    assert client.delete(path, headers=PUNE_DESK).status_code == 204
    assert client.delete(path, headers=ADMIN).status_code == 404
    assert listed(client, ADMIN) == []
    assert db.all(select(TrackedAnnouncement))[0].removed_at is not None
    actions = db.all(select(HumanReviewAction).order_by(HumanReviewAction.created_at))
    assert [(a.action_taken, a.reviewer_id) for a in actions] == [("TRACK_ANNOUNCEMENT", "dio.pune"), ("REMOVE_ANNOUNCEMENT", "dio.pune")]

    statewide = f"{URL}/{client.post(URL, json=body(None), headers=ADMIN).json()['id']}"
    assert client.delete(statewide, headers=PUNE_DESK).status_code == 404


def test_the_demonstration_account_makes_marked_samples(client):
    assert client.post(URL, json=body(), headers=DEMO).json()["sample"] is True
    assert client.get(URL, headers=ADMIN).json()["items"][0]["sample"] is True


def publish(db, title, days_ago, district="MH-07", tone="negative"):
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    raw = raw_event(f"{title} {district} {days_ago}", ingested_via="rss_connector", url=f"https://news.example/{uuid.uuid4()}")
    record = normalized_record(raw)
    event = canonical_event(
        title=title, district_code=district, sentiment_label=tone, sentiment_score=0.9, first_detected_at=at, last_updated_at=at,
    )
    db.add(raw, record, event, EventSourceLink(
        id=uuid.uuid4(), canonical_event_id=event.id, normalized_record_id=record.id, similarity_score=1.0, bound_by="test",
    ))


def test_a_repeated_headline_counts_on_each_side_whatever_else_is_listed(db, monkeypatch):
    monkeypatch.setattr("eureka.copilot.news.sync_db_context", db.context)
    app = FastAPI()
    app.include_router(tracking_router.router)
    client = TestClient(app)
    for days_ago, district in ((22, "MH-07"), (18, "MH-07"), (18, "MH-07"), (1, "MH-04")):
        publish(db, "Water cut announced", days_ago, district)
    first = client.post(URL, json=body(), headers=ADMIN).json()["id"]

    def sides():
        item = next(item for item in client.get(URL, headers=ADMIN).json()["items"] if item["id"] == first)
        return item["before"]["total"], item["after"]["total"]

    assert sides() == (1, 1)
    client.post(URL, json=body("MH-04", days_ago=3, window_days=3), headers=ADMIN)
    assert sides() == (1, 1)

    principal = CopilotPrincipal(username="dg", role=UserRole.DG_STATE_ADMIN)
    today = datetime.now(timezone.utc).date()
    assert len(recent_news(principal, today - timedelta(days=40), today + timedelta(days=1))) == 1
    assert len(recent_news(principal, today - timedelta(days=40), today + timedelta(days=1), repeats=True)) == 4
