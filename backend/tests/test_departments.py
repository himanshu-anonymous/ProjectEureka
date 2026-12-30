"""Stories get the departments they are about, or an honest unknown, and officers see only their own area's coverage."""

import importlib.util
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from eureka.api.auth import create_access_token
from eureka.api.routers import departments_router
from eureka.copilot import news
from eureka.core.reference_data import DEPARTMENT_CODES_EN
from eureka.departments import tasks
from eureka.departments.schemes import SCHEMES
from eureka.departments.tagger import TAGGER_VERSION, department_codes, tag_story
from eureka.irf_binding import engine
from eureka.irf_binding.engine import SemIfOpenJevBindingEngine, TextNormalizer
from eureka.ingestion.district_tagger import MULTILINGUAL_DISTRICT_CITY_ALIASES
from eureka.models.enums import UserRole
from eureka.models.orm import (
    FACT_CHECK_BINDING, MAHASAMVAD_BINDING, OFFICER_REPORT_BINDING, UNKNOWN_DEPARTMENT, CanonicalEvent, EventSourceLink, OutboxEvent, StoryDepartment,
)
from pipeline_db import PipelineDb, canonical_event, normalized_record, raw_event

URL = "/api/v1/departments"
DAM = "Koyna dam water stock rises"


def login(name, role, district=None, division=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district, division=division)}"}


ADMIN = login("dg", UserRole.DG_STATE_ADMIN)
PUNE_DESK = login("dio.pune", UserRole.DIO_DESK, "MH-07")


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    for module in (news, tasks, departments_router):
        monkeypatch.setattr(module, "sync_db_context", database.context)
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)
    enable(monkeypatch, True)
    return database


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(departments_router.router)
    return TestClient(app)


def enable(monkeypatch, on):
    for module in (tasks, departments_router, engine):
        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(DEPARTMENT_TAGS_ENABLED=on))


def add_story(db, title, *, days_ago=0, binding="SemIf-OpenJev", url="https://news.example/a", **values):
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    event = canonical_event(title=title, summary=title, first_detected_at=when, **values)
    raw = raw_event(title, ingested_via="rss_connector", url=url, outlet="Example Times")
    record = normalized_record(raw)
    link = EventSourceLink(id=uuid.uuid4(), canonical_event_id=event.id, normalized_record_id=record.id, similarity_score=1.0, bound_by=binding)
    db.add(event, raw, record, link)
    return event.id


def tags_of(db, story_id):
    rows = db.all(select(StoryDepartment).where(StoryDepartment.canonical_event_id == story_id))
    return {(row.department_code, row.scheme_code) for row in rows}


@pytest.mark.parametrize("title,expected", [
    ("पोलिसांनी दोघांना अटक केली", {"DEPT-HOME"}),
    ("Two students of Pune college murdered", {"DEPT-HOME"}),
    ("बिबट्याच्या हल्ल्यात महिला ठार", {"DEPT-REV"}),
    ("वीज पडून दोन शेतकऱ्यांचा मृत्यू", {"DEPT-REV"}),
    ("वीजबिल थकबाकीदारांवर महावितरणची कारवाई", {"DEPT-ENERGY"}),
    ("सातबारा उताऱ्यासाठी लाच घेताना तलाठी जाळ्यात", {"DEPT-HOME", "DEPT-REV"}),
    ("जिल्हा परिषद शाळेत शिक्षकांची कमतरता", {"DEPT-SES"}),
    ("वैद्यकीय महाविद्यालयाला मान्यता", {"DEPT-MEDED"}),
    ("Pune airport road to get new flyover, says PMC", {"DEPT-UD"}),
    ("Potholes on Nashik highway anger commuters", {"DEPT-PWD"}),
    ("ग्रामपंचायतीचा पाणीपुरवठा बंद", {"DEPT-RDPR"}),
    ("मतदारसंघातील रस्त्याचे काम रखडले", {"DEPT-PWD"}),
    ("Government to fill teacher vacancies", {"DEPT-SES"}),
    ("Doctors shortage at rural hospital", {"DEPT-PH"}),
    ("Biker killed in accident on highway", {"DEPT-HOME"}),
    ("नगर परिषदेच्या छाप्यात मांजा जप्त", {"DEPT-UD"}),
    ("Water cut in Thane on Friday", {"DEPT-UD"}),
    ("Film star's house robbed, police arrest cook", {"DEPT-HOME"}),
])
def test_headlines_name_their_departments(title, expected):
    assert set(department_codes(tag_story(title))) == expected


@pytest.mark.parametrize("title", [
    "", "Home loan rates cut by three banks", "Salman Khan's police drama gets a new trailer", "BJP accused Congress of lying on farm laws",
    "Pakistan police arrest 12 in Lahore", "Sensex tumbles 800 points", "Rohit Sharma hits century as Mumbai win", "धरणे आंदोलन तिसऱ्या दिवशीही सुरूच",
    "Actor injured in car accident", "Rahul Deshpande meets with accident, stable", "College wins inter-collegiate football trophy",
    "शाळेत वार्षिक स्नेहसंमेलन उत्साहात", "ED raids five places in money laundering case", "Hospital sues insurer over trademark",
    "Exhibition of paintings held for women artists", "Garden show brings a riot of colours", "Tech giant firing employees again", "COP 30 talks end without deal",
    "मराठ्यांनी अटकेपार झेंडा रोवला", "नाशिक जेल रोड परिसरात कीर्तन", "Jail Road residents greet new year", "वाळूज येथे भजन", "Ayushman Khurrana turns producer",
    "महिला कल्याण संस्थेचा पाणीपुरवठा उपक्रम", "गावात पाण्यासाठी महिलांची पायपीट", "जलजीवन मिशनची कामे रखडली",
    "महापालिका निवडणुकीसाठी भाजपची पहिली यादी जाहीर", "ज्येष्ठ अभिनेते कालवश", "मतचोरीच्या आरोपावरून विरोधक आक्रमक", "Heart attack claims life of veteran writer",
])
def test_other_headlines_are_unknown(title):
    assert tag_story(title) == []


@pytest.mark.parametrize("title,tag", [
    ("लाडकी बहीण योजनेचा हप्ता कधी?", ("DEPT-WCD", "LADKI-BAHIN")),
    ("Ladki Bahin beneficiaries to complete e-KYC", ("DEPT-WCD", "LADKI-BAHIN")),
    ("आयुष्मान कार्ड वाटप शिबिर", ("DEPT-PH", "PMJAY")),
])
def test_schemes_bring_their_department(title, tag):
    assert [found[:2] for found in tag_story(title)] == [tag]


def test_place_names_are_not_subjects():
    places = {name for names in MULTILINGUAL_DISTRICT_CITY_ALIASES.values() for name in names} | {"चाकूर", "वाळूज", "वाळवा", "धरणगाव", "लाखांदूर", "चोपडा"}
    assert {name for name in places if tag_story(name) or tag_story(f"{name} येथे कीर्तन")} == set()


def test_every_scheme_belongs_to_a_known_department():
    assert {department for _code, department, *_rest in SCHEMES} <= set(DEPARTMENT_CODES_EN)
    assert len({code for code, *_rest in SCHEMES}) == len(SCHEMES)


def test_one_passing_word_in_the_text_is_not_enough():
    assert tag_story("A quiet week", "Visitors passed the dam on the way.") == []
    assert department_codes(tag_story("A quiet week", "<p>The dam is full and irrigation starts on Monday.</p>")) == ["DEPT-WR"]
    assert tag_story("Rohit Sharma retires from cricket", "Police and accident teams managed the crowd.") == []


def test_the_task_tags_recent_stories_once(db):
    dam, plain, old = add_story(db, DAM), add_story(db, "A quiet week"), add_story(db, DAM, days_ago=9)
    release = add_story(db, "लाडकी बहीण योजनेचा हप्ता", binding=MAHASAMVAD_BINDING)
    claims = [add_story(db, DAM, binding=binding) for binding in (FACT_CHECK_BINDING, OFFICER_REPORT_BINDING)]
    assert tasks.tag_new_stories_task() == {"status": "success", "stories": 3, "unknown": 1}
    assert (tags_of(db, dam), tags_of(db, plain), tags_of(db, release)) == (
        {("DEPT-WR", "")}, {(UNKNOWN_DEPARTMENT, "")}, {("DEPT-WCD", "LADKI-BAHIN")},
    )
    assert [tags_of(db, story) for story in (old, *claims)] == [set()] * 3
    assert tasks.tag_new_stories_task()["stories"] == 0


def test_the_task_does_nothing_while_switched_off(db, monkeypatch):
    enable(monkeypatch, False)
    add_story(db, DAM)
    assert tasks.tag_new_stories_task() == {"status": "disabled"}
    assert db.all(select(StoryDepartment)) == []


def test_tags_of_an_older_version_are_replaced(db):
    story = add_story(db, DAM)
    db.add(StoryDepartment(id=uuid.uuid4(), canonical_event_id=story, department_code="DEPT-HOME", scheme_code="", tagger_version="0"))
    tasks.tag_new_stories_task()
    row, = db.all(select(StoryDepartment))
    assert (row.department_code, row.tagger_version, row.matched_text) == ("DEPT-WR", TAGGER_VERSION, "Koyna dam")


def test_a_story_another_worker_just_tagged_is_left_alone(db, monkeypatch):
    story = add_story(db, DAM)

    def tagged_meanwhile(title, summary):
        db.add(StoryDepartment(id=uuid.uuid4(), canonical_event_id=story, department_code="DEPT-WR", scheme_code="", tagger_version=TAGGER_VERSION))
        return tag_story(title, summary)

    monkeypatch.setattr(tasks, "tag_story", tagged_meanwhile)
    assert tasks.tag_new_stories_task()["status"] == "success"
    assert len(db.all(select(StoryDepartment))) == 1


def test_the_backfill_counts_first_and_continues_where_it_stopped(db, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "scripts" / "tag_story_departments.py"
    spec = importlib.util.spec_from_file_location("tag_story_departments", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, "sync_db_context", db.context)
    for days in range(5):
        add_story(db, DAM, days_ago=days * 10)
    since = datetime.now(timezone.utc) - timedelta(days=35)
    assert script.run(since, 3) == {"stories": 4, "DEPT-WR": 4}
    assert db.all(select(StoryDepartment)) == []
    with db.context() as session:
        tasks.tag_batch(session, since, 1)
    assert script.run(since, 2, apply=True)["stories"] == 3
    assert len(db.all(select(StoryDepartment))) == 4


def test_coverage_counts_departments_unknown_and_untagged_apart(db, client):
    for number, tone in enumerate(["negative"] * 3 + ["positive"] * 2):
        add_story(db, f"{DAM} {number}", sentiment_label=tone, sentiment_score=0.9)
    add_story(db, "आयुष्मान कार्ड वाटप शिबिर", sentiment_label="positive", sentiment_score=0.9)
    add_story(db, "A quiet week")
    tasks.tag_new_stories_task()
    add_story(db, "Another quiet week")
    body = client.get(URL, headers=ADMIN).json()
    assert (body["tagged"], body["unknown"], body["untagged"], len(body["departments"])) == (6, 1, 1, 21)
    water, health = body["departments"][:2]
    assert (water["code"], water["total"], water["negative"], water["enough"], water["negative_share"]) == ("DEPT-WR", 5, 3, True, 0.6)
    assert water["previous_negative_share"] is None
    assert (health["enough"], health["negative_share"], health["schemes"][0]["code"]) == (False, None, "PMJAY")


def test_the_period_before_has_the_same_length(db, client):
    for number in range(5):
        add_story(db, f"{DAM} {number}", days_ago=8, sentiment_label="negative", sentiment_score=0.9)
    with db.context() as session:
        tasks.tag_batch(session, datetime.now(timezone.utc) - timedelta(days=30), 100)
    water = next(item for item in client.get(f"{URL}?days=7", headers=ADMIN).json()["departments"] if item["code"] == "DEPT-WR")
    assert (water["total"], water["negative_share"], water["previous_negative_share"]) == (0, None, 1.0)


def test_the_period_before_is_not_compared_when_much_of_it_is_untagged(db, client):
    for number in range(5):
        add_story(db, f"{DAM} {number}", days_ago=8, sentiment_label="negative", sentiment_score=0.9)
    with db.context() as session:
        tasks.tag_batch(session, datetime.now(timezone.utc) - timedelta(days=30), 100)

    def before():
        body = client.get(f"{URL}?days=7", headers=ADMIN).json()
        return body["previous_untagged"], next(item for item in body["departments"] if item["code"] == "DEPT-WR")["previous_negative_share"]

    add_story(db, "Quiet week one", days_ago=9)
    assert before() == (1, 1.0)
    add_story(db, "Quiet week two", days_ago=9)
    assert before() == (2, None)


def test_one_department_has_a_day_by_day_trend_and_safe_links(db, client):
    add_story(db, DAM, sentiment_label="negative", sentiment_score=0.9)
    add_story(db, "Ujani dam canal repaired", days_ago=1, url="javascript:alert(1)")
    tasks.tag_new_stories_task()
    body = client.get(f"{URL}/dept-wr?days=7", headers=ADMIN).json()
    assert (body["code"], body["total"], len(body["by_day"])) == ("DEPT-WR", 2, 7)
    assert [day["total"] for day in body["by_day"]][-2:] == [1, 1]
    assert [story["source_url"] for story in body["stories"]] == ["https://news.example/a", None]
    assert client.get(f"{URL}/DEPT-NONE", headers=ADMIN).status_code == 404


def test_officers_see_verified_news_of_their_own_area_only(db, client):
    approved = {"status": "approved", "verification_status": "VERIFIED"}
    add_story(db, f"{DAM} in Pune", district_code="MH-07", **approved)
    add_story(db, f"{DAM} in Thane", district_code="MH-04", **approved)
    add_story(db, f"{DAM}, not verified", district_code="MH-07")
    tasks.tag_new_stories_task()
    body = client.get(f"{URL}/DEPT-WR", headers=PUNE_DESK).json()
    assert [story["title"] for story in body["stories"]] == [f"{DAM} in Pune"]
    assert client.get(URL, headers=PUNE_DESK).json()["tagged"] == 1
    assert client.get(URL, headers=ADMIN).json()["tagged"] == 3


def test_visitors_bad_periods_and_failures(client, monkeypatch):
    assert client.get(URL).status_code in (401, 403)
    assert [client.get(f"{URL}?days={days}", headers=ADMIN).status_code for days in (0, 91)] == [422, 422]
    monkeypatch.setattr(news, "recent_news", lambda *_args: None)
    assert client.get(URL, headers=ADMIN).status_code == 503


def test_the_list_says_when_tagging_is_off(client, monkeypatch):
    enable(monkeypatch, False)
    body = client.get(URL, headers=ADMIN).json()
    assert (body["tagging_enabled"], body["tagged"], body["untagged"]) == (False, 0, 0)


@pytest.mark.parametrize("title,code", [(DAM, "DEPT-WR"), ("Home loan rates cut by three banks", None)])
def test_new_events_store_the_tagged_department_or_nothing(db, title, code):
    raw = raw_event(title, title=title)
    result = TextNormalizer.normalize(title, {"title": title})
    assert "department" not in result.entities
    record = normalized_record(raw)
    record.title, record.entities = title, result.entities
    with db.context() as session:
        session.add_all([raw, record])
        session.flush()
        SemIfOpenJevBindingEngine.bind_record(session, record)
    event, = db.all(select(CanonicalEvent))
    outbox, = db.all(select(OutboxEvent))
    name = DEPARTMENT_CODES_EN.get(code)
    assert (event.department_code, event.department_name) == (code, name)
    assert (outbox.payload["department_code"], outbox.payload["department_name"]) == (code, name)


def test_new_events_store_no_department_while_tagging_is_off(db, monkeypatch):
    enable(monkeypatch, False)
    raw = raw_event(DAM)
    record = normalized_record(raw)
    record.title = DAM
    with db.context() as session:
        session.add_all([raw, record])
        session.flush()
        SemIfOpenJevBindingEngine.bind_record(session, record)
    event, = db.all(select(CanonicalEvent))
    assert (event.department_code, event.department_name) == (None, None)
