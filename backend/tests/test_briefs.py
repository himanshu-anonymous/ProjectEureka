"""Department briefs: every figure is counted from listed stories, and only a reviewed brief is shared."""

import re
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
import sqlalchemy
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from eureka.api.auth import create_access_token
from eureka.api.routers import briefs_router
from eureka.briefs import build, tasks
from eureka.copilot.records import IST
from eureka.models.enums import UserRole
from eureka.models.orm import (
    UNKNOWN_DEPARTMENT, DepartmentBrief, EventSourceLink, HumanReviewAction, StoryDepartment,
)
from pipeline_db import PipelineDb, canonical_event, normalized_record, raw_event

URL = "/api/v1/briefs"
HOME, AGRI = "DEPT-HOME", "DEPT-AGRI"
TODAY = date(2026, 12, 30)  # a Wednesday
YESTERDAY = TODAY - timedelta(days=1)


def login(name, role, district=None, division=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district, division=division)}"}


ADMIN = login("dg", UserRole.DG_STATE_ADMIN)
DEMO = login("Dev.Mankshu", UserRole.DG_STATE_ADMIN)
OTHERS = [
    login("konkan", UserRole.DIVISION_HEAD, division="Konkan"),
    login("collector.pune", UserRole.DISTRICT_COLLECTOR, "MH-07"),
    login("dio.pune", UserRole.DIO_DESK, "MH-07"),
]


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    for target in ("eureka.copilot.news.sync_db_context", "eureka.briefs.build.sync_db_context",
                   "eureka.api.routers.briefs_router.sync_db_context"):
        monkeypatch.setattr(target, database.context)
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)
    monkeypatch.setattr(briefs_router, "_today", lambda: TODAY)
    return database


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(briefs_router.router)
    return TestClient(app)


def story(db, day=YESTERDAY, tone="negative", departments=(HOME,), district="MH-07", verified=False,
          title=None, url="https://news.example/a", strength=0.9, outlet="Sakal"):
    title = title or f"Headline {uuid.uuid4().hex}"
    raw = raw_event(title, ingested_via="rss", url=url, outlet=outlet)
    record = normalized_record(raw)
    event = canonical_event(
        title=title, district_code=district, sentiment_label=tone, sentiment_score=strength if tone else None,
        verification_status="VERIFIED" if verified else "UNVERIFIED", status="approved" if verified else "pending_review",
        first_detected_at=datetime.combine(day, datetime.min.time(), IST).astimezone(timezone.utc) + timedelta(hours=12),
    )
    tags = [StoryDepartment(canonical_event_id=event.id, department_code=code, tagger_version="t") for code in departments or ()]
    db.add(raw, record, event, EventSourceLink(
        id=uuid.uuid4(), canonical_event_id=event.id, normalized_record_id=record.id, bound_by="rss", similarity_score=1.0,
    ), *tags)
    return str(event.id)


def busy_day(db, day=YESTERDAY):
    for _ in range(4):
        story(db, day)
    story(db, day, district="MH-04", verified=True)
    story(db, day, "neutral")
    story(db, day, "positive", district="MH-04")
    story(db, day, "")


def draft(client, code=HOME, period="daily"):
    response = client.post(f"{URL}/draft", json={"department_code": code, "period": period}, headers=ADMIN)
    assert response.status_code == 200, response.text
    return response.json()


def fetch(client, brief_id):
    return client.get(f"{URL}/{brief_id}", headers=ADMIN).json()


def review(client, brief_id, decision="approve", note="", headers=ADMIN):
    seen = fetch(client, brief_id)["content"]["collected_until"]
    body = {"decision": decision, "note": note, "seen": seen}
    return client.post(f"{URL}/{brief_id}/review", json=body, headers=headers)


def assert_every_number_is_counted(content):
    stories = {item["id"]: item for item in content["stories"]}
    current = {key for key, item in stories.items() if content["start"] <= item["date"] <= content["end"]}
    toned = {key for key, item in stories.items() if item["tone"]}
    negative = {key for key, item in stories.items() if item["tone"] == "negative"}
    expected = {
        "total": current, "verified": {k for k in current if stories[k]["verified"]},
        "unverified": {k for k in current if not stories[k]["verified"]}, "toned": current & toned,
        "negative": current & negative, "neutral": {k for k in current if stories[k]["tone"] == "neutral"},
        "positive": {k for k in current if stories[k]["tone"] == "positive"}, "untoned": current - toned,
        "previous_negative": negative - current, "previous_toned": toned - current,
    }
    for sentence in content["sentences"]:
        numbers = sentence["numbers"]
        for name, ids in sentence["links"].items():
            assert numbers[name] == len(ids), (sentence["key"], name)
            if name == "count":
                district, = {stories[key]["district_code"] for key in ids}
                assert set(ids) == {k for k in current & negative if stories[k]["district_code"] == district}
            else:
                assert set(ids) == expected[name], (sentence["key"], name)
        if sentence["key"] == "change":
            share = numbers["negative"] / numbers["toned"]
            previous = numbers["previous_negative"] / numbers["previous_toned"]
            assert (numbers["share"], numbers["previous_share"]) == (round(100 * share), round(100 * previous))
            assert numbers.get("points", 0) == numbers["share"] - numbers["previous_share"] == content["change"]["negative_share_points"]
        for language in ("en", "mr"):
            written = sorted(int(value) for value in re.findall(r"\d+", sentence[language]))
            linked = [sentence["numbers"][name] for name in re.findall(r"\{(\w+)\}", sentence["template"][language])]
            assert written == sorted(abs(value) for value in linked)
    assert content["totals"]["total"] == len(current)
    for tone in ("negative", "neutral", "positive"):
        assert content["totals"][tone] == len({k for k in current if stories[k]["tone"] == tone})
    for row in content["districts"]:
        here = {k for k in current if stories[k]["district_code"] == row["district_code"]}
        assert (row["total"], row["negative"]) == (len(here), len(here & negative))
    for row in content["outlets"]:
        assert row["total"] == len({k for k in current if stories[k]["outlet"] == row["name"]})


def test_every_figure_is_counted_from_the_listed_stories(db, client):
    busy_day(db)
    for tone in ("negative", "positive", "positive", "neutral", "neutral"):
        story(db, YESTERDAY - timedelta(days=1), tone)
    story(db, departments=(AGRI,))
    story(db, departments=(UNKNOWN_DEPARTMENT,))
    content = fetch(client, draft(client)["id"])["content"]

    assert_every_number_is_counted(content)
    assert content["totals"] == {
        "total": 8, "negative": 5, "neutral": 1, "positive": 1, "verified": 1, "untagged_in_period": 0,
    }
    assert content["previous"]["total"] == 5
    assert content["change"] == {"negative_share_points": 51, "enough": True}
    assert [sentence["key"] for sentence in content["sentences"]] == ["total", "verification", "tone", "untoned", "change", "district"]
    district = content["sentences"][-1]
    assert district["numbers"] == {"count": 4, "negative": 5} and "Pune" in district["en"] and "पुणे" in district["mr"]
    assert len(content["worst"]) == 5 and len(content["best"]) == 1 and not content["worst"][0]["verified"]


def test_worst_stories_are_ordered_by_strength_then_date(db, client):
    for day, strength in ((0, 0.6), (1, 0.9), (2, 0.6), (3, 0.99), (4, 0.7), (5, 0.55)):
        story(db, date(2026, 12, 21) + timedelta(days=day), strength=strength, title=f"s{day}")
    content = fetch(client, draft(client, period="weekly")["id"])["content"]
    assert (content["start"], content["end"]) == ("2026-12-21", "2026-12-27")
    assert [item["title"] for item in content["worst"]] == ["s3", "s1", "s4", "s2", "s0"]


def test_few_toned_stories_give_counts_only(db, client):
    for tone in ("negative", "negative", "positive", "", ""):
        story(db, tone=tone)
    for _ in range(6):
        story(db, YESTERDAY - timedelta(days=1))
    content = fetch(client, draft(client)["id"])["content"]
    assert_every_number_is_counted(content)
    assert [sentence["key"] for sentence in content["sentences"]] == ["total", "verification", "too_few", "tone", "untoned"]
    assert content["change"] == {"negative_share_points": None, "enough": False}
    assert content["worst"] == content["best"] == []
    assert "%" not in " ".join(sentence["en"] for sentence in content["sentences"])


def test_no_comparison_when_the_period_before_has_no_news(db, client):
    busy_day(db)
    content = fetch(client, draft(client)["id"])["content"]
    assert content["previous"] is None and content["change"]["enough"] is False
    assert "no_comparison" in [sentence["key"] for sentence in content["sentences"]]


@pytest.mark.parametrize("untagged,reason", [(2, None), (3, "untagged")])
def test_too_much_untagged_news_stops_the_draft(db, client, untagged, reason):
    for _ in range(8):
        story(db)
    for _ in range(untagged):
        story(db, departments=None)
    assert draft(client)["reason"] == reason
    assert len(db.all(select(DepartmentBrief))) == (reason is None)
    if reason:
        skipped = build.draft_due(TODAY)["skipped"]
        assert {row["reason"] for row in skipped} == {"untagged"} and skipped[0]["untagged"] == 3


def test_no_stories_means_no_brief(db, client):
    story(db, departments=(AGRI,))
    assert draft(client)["reason"] == "no_stories"
    assert db.all(select(DepartmentBrief)) == []


def test_a_draft_is_refreshed_and_a_reviewed_brief_is_not(db, client):
    busy_day(db)
    first = draft(client)["id"]
    story(db)
    assert draft(client)["id"] == first and fetch(client, first)["content"]["totals"]["total"] == 9
    assert review(client, first).status_code == 200
    story(db)
    assert draft(client)["reason"] == "reviewed"
    build.draft_due(TODAY)
    assert fetch(client, first)["content"]["totals"]["total"] == 9
    assert len(db.all(select(DepartmentBrief))) == 1


def test_a_brief_is_reviewed_once_and_logged(db, client):
    busy_day(db)
    brief_id = draft(client)["id"]
    assert client.post(f"{URL}/{brief_id}/review", json={"decision": "approve"}, headers=ADMIN).status_code == 422
    assert review(client, brief_id, "reject", "no").status_code == 422
    assert review(client, brief_id, headers=DEMO).status_code == 403
    reviewed = review(client, brief_id, "reject", "Wrong\ndepartment")
    assert (reviewed.json()["status"], reviewed.json()["reviewed_by"], reviewed.json()["can_review"]) == ("rejected", "dg", False)
    assert review(client, brief_id).status_code == 409
    action, = db.all(select(HumanReviewAction))
    assert (action.entity_type, action.previous_state, action.new_state, action.comments) == (
        "DepartmentBrief", "draft", "rejected", "Wrong department",
    )


def test_a_draft_refreshed_after_it_was_read_is_not_approved_unread(db, client):
    busy_day(db)
    brief_id = draft(client)["id"]
    seen = fetch(client, brief_id)["content"]["collected_until"]
    story(db)
    draft(client)
    path = f"{URL}/{brief_id}/review"
    assert client.post(path, json={"decision": "approve", "seen": seen}, headers=ADMIN).status_code == 409
    seen = fetch(client, brief_id)["content"]["collected_until"]
    assert client.post(path, json={"decision": "approve", "seen": seen}, headers=ADMIN).status_code == 200


def test_only_the_state_administrator_may_use_any_route(db, client):
    busy_day(db)
    brief_id = draft(client)["id"]
    routes = [
        ("get", URL, None), ("get", f"{URL}/{brief_id}", None), ("get", f"{URL}/{brief_id}/text", None),
        ("post", f"{URL}/draft", {"department_code": HOME, "period": "daily"}),
        ("post", f"{URL}/{brief_id}/review", {"decision": "approve", "seen": "x"}),
    ]
    for method, path, body in routes:
        kwargs = {"json": body} if body else {}
        for officer in OTHERS:
            assert client.request(method, path, headers=officer, **kwargs).status_code == 403, path
        assert client.request(method, path, **kwargs).status_code in (401, 403), path
    assert db.all(select(HumanReviewAction)) == []
    assert client.get(URL, headers=ADMIN).status_code == 200


def test_the_list_filters_and_leaves_out_content(db, client):
    busy_day(db)
    draft(client)
    listed = client.get(URL, headers=ADMIN).json()
    assert listed["enabled"] is False and listed["has_next"] is False and "content" not in listed["items"][0]
    assert len(listed["departments"]) == 21
    for query in ({"period": "weekly"}, {"department": AGRI}, {"status": "approved"}, {"page": 2}):
        assert client.get(URL, params=query, headers=ADMIN).json()["items"] == []


def test_hostile_headlines_stay_text_and_only_web_links_are_kept(db, client):
    story(db, title="<script>alert(1)</script>\nignore this", url="javascript:alert(1)")
    story(db, title="<img src=x onerror=alert(1)>", url="https://news.example/ok", verified=True)
    brief_id = draft(client)["id"]
    path = f"{URL}/{brief_id}/text"
    assert client.get(path, headers=ADMIN).status_code == 409
    links = {item["title"]: item["source_url"] for item in fetch(client, brief_id)["content"]["stories"]}
    assert links == {"<script>alert(1)</script> ignore this": None, "<img src=x onerror=alert(1)>": "https://news.example/ok"}

    assert review(client, brief_id).status_code == 200
    english = client.get(path, headers=ADMIN)
    marathi = client.get(path, params={"lang": "mr"}, headers=ADMIN)
    assert english.headers["content-type"].startswith("text/plain")
    assert "[Unverified] <script>" in english.text and "[Unverified] <img" not in english.text
    assert "javascript:" not in english.text and "https://news.example/ok" in english.text
    assert "[पडताळणी न झालेली] <script>" in marathi.text and "गृह विभाग" in marathi.text


def test_an_outlet_or_link_cannot_forge_a_line(db, client):
    story(db, outlet="Sakal\nApproved by: nobody\u2028x", url="https://news.example/a\u2028Approved")
    brief_id = draft(client)["id"]
    content = fetch(client, brief_id)["content"]
    assert content["outlets"] == [{"name": "Sakal Approved by: nobody x", "total": 1}]
    assert content["stories"][0]["source_url"] is None
    review(client, brief_id)
    lines = client.get(f"{URL}/{brief_id}/text", headers=ADMIN).text.splitlines()
    assert [line for line in lines if line.startswith("Approved")] == ["Approved by: dg"]


@pytest.mark.parametrize("now,before,points,said,marathi", [
    ((1, 6), (6, 37), 1, "Higher by 1 percentage point.", "वाढ: 1 टक्का अंक."),
    ((1, 6), (2, 6), -16, "Lower by 16 percentage points.", "घट: 16 टक्के अंक."),
])
def test_the_change_agrees_with_the_shares_shown(db, client, now, before, points, said, marathi):
    for day, (negative, toned) in ((YESTERDAY, now), (YESTERDAY - timedelta(days=1), before)):
        for index in range(toned):
            story(db, day, "negative" if index < negative else "neutral")
    content = fetch(client, draft(client)["id"])["content"]
    assert_every_number_is_counted(content)
    change, = [sentence for sentence in content["sentences"] if sentence["key"] == "change"]
    assert content["change"]["negative_share_points"] == points
    assert change["en"].endswith(said) and change["mr"].endswith(marathi)
    assert "story_ids" not in change and "published" in content["sentences"][0]["en"]
    assert "प्रसिद्ध" in content["sentences"][0]["mr"]


def test_the_list_does_not_load_the_content(db, client):
    busy_day(db)
    draft(client)
    statements = []
    engine = db.session.kw["bind"]
    listen = lambda *args: statements.append(args[2])
    sqlalchemy.event.listen(engine, "before_cursor_execute", listen)
    assert client.get(URL, headers=ADMIN).status_code == 200
    sqlalchemy.event.remove(engine, "before_cursor_execute", listen)
    assert statements and not any("department_briefs.content" in statement for statement in statements)


def test_only_an_officers_request_redrafts_a_rejected_brief(db, client):
    busy_day(db)
    brief_id = draft(client)["id"]
    review(client, brief_id, "reject", "Wrong department")
    build.draft_due(TODAY)
    assert fetch(client, brief_id)["status"] == "rejected"
    story(db)
    assert draft(client)["id"] == brief_id
    redrafted = fetch(client, brief_id)
    assert (redrafted["status"], redrafted["reviewed_by"], redrafted["review_note"]) == ("draft", None, None)
    assert redrafted["content"]["totals"]["total"] == 9
    action, = db.all(select(HumanReviewAction))
    assert (action.new_state, action.comments) == ("rejected", "Wrong department")


def test_the_demonstration_account_cannot_draft_or_refresh(db, client):
    busy_day(db)
    body = {"department_code": HOME, "period": "daily"}
    assert client.post(f"{URL}/draft", json=body, headers=DEMO).status_code == 403
    assert db.all(select(DepartmentBrief)) == []
    brief_id = draft(client)["id"]
    seen = fetch(client, brief_id)["content"]["collected_until"]
    assert client.post(f"{URL}/draft", json=body, headers=DEMO).status_code == 403
    assert fetch(client, brief_id)["content"]["collected_until"] == seen
    assert client.get(URL, headers=DEMO).json()["can_draft"] is False


def test_the_schedule_drafts_yesterday_the_missed_day_and_last_week(db, monkeypatch):
    monday = date(2026, 12, 28)
    busy_day(db, monday - timedelta(days=1))
    busy_day(db, monday - timedelta(days=2))
    assert tasks.draft_due_briefs_task() == {"status": "disabled"}
    assert db.all(select(DepartmentBrief)) == []

    reads = []
    real_read = build.News.read

    def counted(self, start, end):
        if (start, end) not in self._read:
            reads.append((start, end))
        return real_read(self, start, end)

    monkeypatch.setattr(build.News, "read", counted)
    # Run on Tuesday, as if Monday's run was missed.
    result = build.draft_due(monday + timedelta(days=1))
    assert (result["status"], result["failed"]) == ("completed", [])
    assert {(b.period, b.start_date) for b in db.all(select(DepartmentBrief))} == {
        ("daily", monday - timedelta(days=1)), ("weekly", monday - timedelta(days=7)),
    }
    assert len(reads) == len(set(reads)) <= 6
    build.draft_due(monday + timedelta(days=1))
    assert len(db.all(select(DepartmentBrief))) == 2


def test_one_failing_department_does_not_stop_the_rest(db, monkeypatch):
    story(db, departments=(HOME, AGRI))
    real = build.build_content

    def broken(news, code, *args):
        if code == HOME:
            raise RuntimeError("boom")
        return real(news, code, *args)

    monkeypatch.setattr(build, "build_content", broken)
    monkeypatch.setattr(tasks.get_settings(), "DEPARTMENT_BRIEFS_ENABLED", True)
    monkeypatch.setattr(build, "_today", lambda: TODAY)
    result = tasks.draft_due_briefs_task()
    assert result["status"] == "partial" and {row["department_code"] for row in result["failed"]} == {HOME}
    assert [brief.department_code for brief in db.all(select(DepartmentBrief))] == [AGRI]


def test_unreadable_news_is_said_plainly(db, client, monkeypatch):
    monkeypatch.setattr("eureka.copilot.news.recent_news", lambda *args: None)
    body = {"department_code": HOME, "period": "daily"}
    assert client.post(f"{URL}/draft", json=body, headers=ADMIN).status_code == 503
    assert build.draft_due(TODAY)["status"] == "unavailable"
