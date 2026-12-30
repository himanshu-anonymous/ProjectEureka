"""Officers report rumours for their own area, and a named answer stops the clock."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from eureka.api.auth import create_access_token
from eureka.api.routers import rumour_router
from eureka.copilot.news import _collected
from eureka.models.enums import UserRole
from eureka.models.orm import CanonicalEvent, FactCheckTicket, HumanReviewAction
from eureka.scoring.scoring_engine import CompositeScoringEngine
from pipeline_db import PipelineDb, canonical_event

URL = "/api/v1/rumours"
CLAIM = {"claim": "Pune water supply is poisoned", "district_code": "MH-07", "seen_on": "whatsapp", "link": "https://example.com/post"}
FALSE = {"verdict": "false", "answer": "The water was tested today and is safe."}


def login(name, role, district=None, division=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district, division=division)}"}


ADMIN = login("dg", UserRole.DG_STATE_ADMIN)
DEMO = login("Dev.Mankshu", UserRole.DG_STATE_ADMIN)
PUNE_DESK = login("dio.pune", UserRole.DIO_DESK, "MH-07")
PUNE_COLLECTOR = login("collector.pune", UserRole.DISTRICT_COLLECTOR, "MH-07")
THANE_COLLECTOR = login("collector.thane", UserRole.DISTRICT_COLLECTOR, "MH-04")
KONKAN = login("konkan", UserRole.DIVISION_HEAD, division="Konkan")


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    monkeypatch.setattr(rumour_router, "sync_db_context", database.context)
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)
    return database


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(rumour_router.router)
    return TestClient(app)


def score(db):
    with db.session() as session:
        return CompositeScoringEngine.compute_window_scores(session)


def age(db, minutes):
    with db.context() as session:
        session.scalar(select(FactCheckTicket)).event_timestamp = datetime.now(timezone.utc) - timedelta(minutes=minutes)


def test_a_report_opens_a_ticket_with_ninety_minutes(db, client):
    response = client.post(URL, json=CLAIM, headers=PUNE_DESK)
    assert response.status_code == 201
    report = response.json()
    assert datetime.fromisoformat(report["answer_by"]) - datetime.fromisoformat(report["reported_at"]) == timedelta(minutes=90)
    assert (report["open"], report["late"], report["reported_by"], report["sample"]) == (True, False, "dio.pune", False)
    ticket, = db.all(select(FactCheckTicket))
    event, = db.all(select(CanonicalEvent))
    assert (ticket.status, ticket.origin, ticket.assigned_to) == ("OPEN", "officer", "District Collector, Pune")
    assert (event.district_code, event.status, event.verification_status) == ("MH-07", "pending_review", "UNVERIFIED")
    assert db.all(_collected()) == []


@pytest.mark.parametrize("change", [
    {"claim": "   short   "}, {"claim": "x" * 501}, {"link": "javascript:alert(1)"}, {"seen_on": "rumour mill"},
])
def test_a_bad_report_is_refused(db, client, change):
    assert client.post(URL, json={**CLAIM, **change}, headers=ADMIN).status_code == 422
    assert db.all(select(FactCheckTicket)) == []


@pytest.mark.parametrize("change", [{}, {"district_code": "MH-99"}])
def test_other_areas_and_visitors_are_refused(db, client, change):
    for officer in (THANE_COLLECTOR, KONKAN):
        assert client.post(URL, json={**CLAIM, **change}, headers=officer).status_code == 403
    assert client.post(URL, json=CLAIM).status_code in (401, 403)
    assert client.get(URL).status_code in (401, 403)
    assert db.all(select(FactCheckTicket)) == []


def test_the_list_shows_only_the_officers_area(client):
    client.post(URL, json=CLAIM, headers=ADMIN)
    pune, thane, konkan = (client.get(URL, headers=who).json() for who in (PUNE_DESK, THANE_COLLECTOR, KONKAN))
    assert (len(pune["reports"]), pune["can_answer"], [d["code"] for d in pune["districts"]]) == (1, False, ["MH-07"])
    assert (thane["reports"], thane["can_answer"]) == ([], True)
    assert (konkan["reports"], konkan["can_answer"], len(konkan["districts"])) == ([], False, 7)


def test_the_same_open_claim_is_reported_once(client):
    client.post(URL, json=CLAIM, headers=PUNE_DESK)
    again = client.post(URL, json={**CLAIM, "claim": "  pune WATER supply  is poisoned "}, headers=PUNE_DESK)
    assert again.status_code == 409


def test_only_the_collector_or_state_admin_answers_and_only_once(db, client):
    path = f"{URL}/{client.post(URL, json=CLAIM, headers=PUNE_DESK).json()['id']}/answer"
    assert client.post(path, json=FALSE, headers=PUNE_DESK).status_code == 403
    assert client.post(path, json=FALSE, headers=THANE_COLLECTOR).status_code == 404
    answered = client.post(path, json=FALSE, headers=PUNE_COLLECTOR)
    assert answered.status_code == 200
    assert (answered.json()["verdict"], answered.json()["answer"], answered.json()["late"]) == ("false", FALSE["answer"], False)
    assert client.post(path, json=FALSE, headers=ADMIN).status_code == 409
    action, = db.all(select(HumanReviewAction))
    assert (action.reviewer_id, action.previous_state, action.new_state) == ("collector.pune", "OPEN", "REFUTED")


@pytest.mark.parametrize("minutes,verdict,expected", [(80, "false", 1.0), (100, "false", 0.0), (100, "true", None)])
def test_answers_reach_the_score(db, client, minutes, verdict, expected):
    db.add(canonical_event(sentiment_label="positive", verification_status="VERIFIED"))
    evidence = score(db).sentiment_score
    report = client.post(URL, json=CLAIM, headers=ADMIN).json()
    assert score(db).volume_score == 0.0
    age(db, minutes)
    client.post(f"{URL}/{report['id']}/answer", json={**FALSE, "verdict": verdict}, headers=ADMIN)
    after = score(db)
    assert (after.volume_score, after.sentiment_score) == (expected, evidence)


def test_the_demonstration_account_makes_samples_and_cannot_answer_real_reports(db, client):
    real = client.post(URL, json=CLAIM, headers=PUNE_DESK).json()
    sample = client.post(URL, json={**CLAIM, "claim": "Schools in Pune close tomorrow"}, headers=DEMO).json()
    assert (real["sample"], sample["sample"]) == (False, True)
    assert client.post(f"{URL}/{real['id']}/answer", json=FALSE, headers=DEMO).status_code == 403
    assert client.post(f"{URL}/{sample['id']}/answer", json=FALSE, headers=DEMO).status_code == 200
    db.add(canonical_event(sentiment_label="positive", verification_status="VERIFIED"))
    assert score(db).calculation_metadata["total_rumors"] == 1
