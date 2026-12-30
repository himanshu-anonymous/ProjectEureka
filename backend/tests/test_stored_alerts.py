"""One alert per continuing problem, shown and emailed only to officers of its area."""

import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from eureka.alerts import delivery, rules_engine
from eureka.alerts.inbox import store_alerts
from eureka.api.auth import create_access_token
from eureka.api.routers import alerts_router, predictive_router
from eureka.copilot import tools
from eureka.core.config import get_settings
from eureka.models.enums import UserRole
from eureka.models.orm import (
    DEMO_ORIGIN, OFFICER_REPORT_BINDING, AlertDelivery, AlertRead, EventSourceLink, FactCheckTicket, StoredAlert,
)
from pipeline_db import PipelineDb, canonical_event, normalized_record, raw_event

NOW = datetime.now(timezone.utc)


def login(name, role, district=None, division=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district, division=division)}"}


ADMIN = login("dg", UserRole.DG_STATE_ADMIN)
PUNE = login("collector.pune", UserRole.DISTRICT_COLLECTOR, "MH-07")
PUNE_DESK = login("dio.pune", UserRole.DIO_DESK, "MH-07")
KONKAN = login("konkan", UserRole.DIVISION_HEAD, division="Konkan")


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    for module in (rules_engine, delivery, tools):
        monkeypatch.setattr(module, "sync_db_context", database.context)
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)
    return database


@pytest.fixture
def settings(monkeypatch):
    values = get_settings()
    for name, value in {
        "ALERT_STORE_ENABLED": True, "ALERT_EMAIL_ENABLED": True, "ALERT_MIN_STORIES": 5,
        "SMTP_HOST": "smtp.invalid", "SMTP_FROM": "alerts@example.com", "SMTP_USERNAME": "",
        "ALERT_EMAIL_RECIPIENTS_JSON": '[{"email": "state@example.com"}, {"email": "pune@example.com", "districts": ["MH-07"]}]',
    }.items():
        monkeypatch.setattr(values, name, value)
    return values


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(alerts_router.router)

    def get_db():
        with db.context() as session:
            yield session

    app.dependency_overrides[alerts_router.get_db] = get_db
    return TestClient(app)


def story(db, title, label="negative", score=-0.8, collected=True, bound_by="SemIf-OpenJev", **values):
    event = canonical_event(**{
        "title": title, "district_code": "MH-07", "sentiment_label": label, "sentiment_score": score, **values,
    })
    raw = raw_event(title, **({"ingested_via": "rss"} if collected else {}))
    record = normalized_record(raw)
    db.add(event, raw, record, EventSourceLink(
        id=uuid.uuid4(), canonical_event_id=event.id, normalized_record_id=record.id, similarity_score=1.0, bound_by=bound_by,
    ))
    return event


def spikes(db, **kwargs):
    with db.context() as session:
        return rules_engine.evaluate_alert_rules(session, **kwargs)["alerts"]


def alert(key="ALT-1", district="MH-07", severity="critical"):
    return {
        "alert_id": key, "rule_id": "negative_sentiment_spike", "severity": severity, "district_code": district,
        "negative_count": 4, "event_count": 5, "metric_value": 0.8,
    }


def store(db, alerts, now=NOW):
    with db.context() as session:
        store_alerts(session, alerts, now)


def stored(db):
    return db.all(select(StoredAlert).order_by(StoredAlert.first_seen_at))


def test_the_share_counts_only_collected_news_with_a_tone(db, settings):
    for index in range(4):
        story(db, f"Road closed {index}")
    story(db, "Road closed 0")  # the same headline again
    story(db, "Not scored yet", label=None, score=None)
    story(db, "Sample", collected=False)
    story(db, "Officer report", bound_by=OFFICER_REPORT_BINDING)
    story(db, "Rejected", status="rejected")
    assert spikes(db) == []
    story(db, "Weakly negative", score=-0.2)
    found, = spikes(db)
    assert (found["event_count"], found["negative_count"], found["metric_value"]) == (5, 4, 0.8)
    assert found["related_ids"] == []
    assert spikes(db, min_events=6) == []


def test_only_verified_ids_are_named(db, settings):
    checked = story(db, "Checked", status="approved", verification_status="VERIFIED")
    for index in range(4):
        story(db, f"Waiting {index}")
    assert spikes(db)[0]["related_ids"] == [str(checked.id)]


def test_one_row_while_it_lasts_and_a_new_one_when_it_returns(db):
    store(db, [alert(severity="high")])
    store(db, [alert()], NOW + timedelta(minutes=5))
    row, = stored(db)
    turned = (NOW + timedelta(minutes=5)).isoformat()
    assert (row.severity, row.details, row.closed_at) == ("critical", {"negative": 4, "total": 5, "share": 0.8, "critical_since": turned}, None)
    store(db, [], NOW + timedelta(minutes=30))
    assert stored(db)[0].closed_at is None
    store(db, [], NOW + timedelta(minutes=35))
    assert stored(db)[0].closed_at is not None
    store(db, [alert()], NOW + timedelta(minutes=40))
    assert [row.closed_at is None for row in stored(db)] == [False, True]


def test_two_workers_cannot_open_the_same_alert_twice(db, monkeypatch):
    store(db, [alert()])
    with db.context() as session:
        monkeypatch.setattr(session, "scalars", lambda *_: [])  # this worker read before the other one saved
        store_alerts(session, [alert()], NOW)
    assert len(stored(db)) == 1


def test_the_task_stores_only_when_switched_on_and_keeps_alerts_when_evaluation_fails(db, settings, monkeypatch):
    for index in range(5):
        story(db, f"Flood {index}")
    monkeypatch.setattr(settings, "ALERT_STORE_ENABLED", False)
    rules_engine.evaluate_alert_rules_task.run()
    assert stored(db) == []
    monkeypatch.setattr(settings, "ALERT_STORE_ENABLED", True)
    rules_engine.evaluate_alert_rules_task.run()
    with db.context() as session:
        session.scalar(select(StoredAlert)).last_seen_at = NOW - timedelta(hours=2)

    def broken(*_args, **_kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(rules_engine, "evaluate_alert_rules", broken)
    with pytest.raises(RuntimeError):
        rules_engine.evaluate_alert_rules_task.run()
    row, = stored(db)
    assert row.closed_at is None


def test_the_inbox_is_limited_to_the_officers_area(db, settings, client):
    store(db, [alert("ALT-PUNE"), alert("ALT-THANE", "MH-04"), alert("ALT-STATE", None)])
    ids = {row.alert_key: str(row.id) for row in stored(db)}

    def inbox(headers, query=""):
        return client.get(f"/api/v1/alerts/inbox{query}", headers=headers).json()

    assert inbox(ADMIN)["unread"] == 3
    for headers in (PUNE, PUNE_DESK):
        assert [row["id"] for row in inbox(headers)["alerts"]] == [ids["ALT-PUNE"]]
    assert [row["district_code"] for row in inbox(KONKAN)["alerts"]] == ["MH-04"]
    for outside in (ids["ALT-THANE"], ids["ALT-STATE"], str(uuid.uuid4()), "nonsense"):
        assert client.post(f"/api/v1/alerts/inbox/{outside}/read", headers=PUNE).status_code == 404
    assert db.all(select(AlertRead)) == []
    assert client.get("/api/v1/alerts/inbox").status_code in (401, 403)

    for _ in range(2):
        assert client.post(f"/api/v1/alerts/inbox/{ids['ALT-PUNE']}/read", headers=PUNE).status_code == 200
    assert (inbox(PUNE)["unread"], inbox(PUNE)["alerts"][0]["read"], inbox(PUNE_DESK)["unread"]) == (0, True, 1)
    assert client.post("/api/v1/alerts/inbox/read-all", headers=KONKAN).json() == {"marked": 1}
    assert {(row.username, str(row.alert_id)) for row in db.all(select(AlertRead))} == {
        ("collector.pune", ids["ALT-PUNE"]), ("konkan", ids["ALT-THANE"]),
    }
    assert [row["read"] for row in inbox(ADMIN)["alerts"]] == [False, False, False]


def test_ended_alerts_leave_the_open_list(db, settings, client):
    store(db, [alert()])
    store(db, [], NOW + timedelta(hours=1))
    assert client.get("/api/v1/alerts/inbox", headers=PUNE).json()["alerts"] == []
    ended, = client.get("/api/v1/alerts/inbox?status=all", headers=PUNE).json()["alerts"]
    assert ended["closed_at"]


def test_the_inbox_says_when_it_is_switched_off(db, settings, client, monkeypatch):
    store(db, [alert()])
    monkeypatch.setattr(settings, "ALERT_STORE_ENABLED", False)
    assert client.get("/api/v1/alerts/inbox", headers=ADMIN).json() == {"enabled": False, "unread": 0, "alerts": []}


class FakeSmtp:
    sent = []
    steps = []
    error = None  # raised by send_message
    connect_error = None
    quit_error = None

    def __init__(self, host, port, timeout):
        assert timeout == 20
        if self.connect_error:
            self.steps.append("connect")
            raise self.connect_error

    def starttls(self, context):
        assert context.check_hostname
        self.steps.append("starttls")

    def send_message(self, message):
        self.steps.append("send")
        if self.error:
            raise self.error
        self.sent.append(message)

    def quit(self):
        if self.quit_error:
            raise self.quit_error

    def close(self):
        pass


@pytest.fixture
def smtp(monkeypatch):
    FakeSmtp.sent, FakeSmtp.steps = [], []
    FakeSmtp.error = FakeSmtp.connect_error = FakeSmtp.quit_error = None
    monkeypatch.setattr(delivery.smtplib, "SMTP", FakeSmtp)
    return FakeSmtp


def deliveries(db):
    return db.all(select(AlertDelivery))


def wait(db, minutes):
    with db.context() as session:
        for row in session.scalars(select(AlertDelivery)):
            row.created_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)


@pytest.mark.parametrize("name, value", [
    ("ALERT_EMAIL_ENABLED", False), ("ALERT_STORE_ENABLED", False), ("SMTP_HOST", ""), ("SMTP_FROM", ""),
    ("ALERT_EMAIL_RECIPIENTS_JSON", "[]"), ("ALERT_EMAIL_RECIPIENTS_JSON", "not json"),
    ("ALERT_EMAIL_RECIPIENTS_JSON", '[{"email": "a@example.com", "districts": ["Pune"]}]'),
    ("ALERT_EMAIL_RECIPIENTS_JSON", '[{"email": "a@example.com", "districts": []}]'),
])
def test_no_email_until_everything_is_set(db, settings, smtp, monkeypatch, name, value):
    store(db, [alert()])
    monkeypatch.setattr(settings, name, value)
    delivery.send_alert_emails_task()
    assert smtp.steps == [] and deliveries(db) == []


def test_repeated_addresses_are_merged():
    raw = (
        '[{"email": "A@example.com", "districts": ["MH-07"]}, {"email": "a@example.com", "districts": ["MH-04"]},'
        ' {"email": "b@example.com", "districts": ["MH-07"]}, {"email": "b@example.com"}]'
    )
    assert delivery._recipients(raw) == [("a@example.com", {"MH-04", "MH-07"}), ("b@example.com", None)]


def test_each_recipient_gets_one_digest_of_their_area(db, settings, smtp):
    store(db, [alert("ALT-PUNE"), alert("ALT-THANE", "MH-04"), alert("ALT-HIGH", severity="high")])
    assert delivery.send_alert_emails_task() == {"status": "done", "sent": 2, "failed": 0}
    assert delivery.send_alert_emails_task() == {"status": "done", "sent": 0, "failed": 0}
    bodies = {str(m["To"]): m.get_content() for m in smtp.sent}
    assert "Pune:" in bodies["state@example.com"] and "Thane:" in bodies["state@example.com"]
    assert "Pune:" in bodies["pune@example.com"] and "Thane:" not in bodies["pune@example.com"]
    assert "includes unverified news" in bodies["pune@example.com"] and "पडताळणी न झालेल्या" in bodies["pune@example.com"]
    assert smtp.steps.count("starttls") == 2
    assert sorted((row.status, row.attempts) for row in deliveries(db)) == [("sent", 1)] * 3


def test_alerts_not_seen_lately_or_long_critical_are_not_sent(db, settings, smtp):
    store(db, [alert("ALT-UNSEEN")], NOW - timedelta(minutes=20))
    with db.context() as session:
        row = session.scalar(select(StoredAlert))
        row.details = {**row.details, "critical_since": NOW.isoformat()}
    store(db, [alert("ALT-UNSEEN"), alert("ALT-OLD")], NOW - timedelta(hours=25))
    store(db, [alert("ALT-OLD")])
    with db.context() as session:
        session.scalar(select(StoredAlert).where(StoredAlert.alert_key == "ALT-UNSEEN")).last_seen_at = NOW - timedelta(minutes=20)
    delivery.send_alert_emails_task()
    assert smtp.steps == []


def rumour(minutes, severity="critical"):
    return {
        "alert_id": f"ALT-R{minutes}", "rule_id": "rumor_sla_breach_risk", "severity": severity, "district_code": "MH-07",
        "related_ids": ["t1"], "metric_value": minutes,
    }


def test_rumours_already_a_day_old_are_not_emailed(db, settings, smtp):
    store(db, [rumour(1500), rumour(95)])
    delivery.send_alert_emails_task()
    assert all("95 minutes" in m.get_content() and "1500" not in m.get_content() for m in smtp.sent)
    assert len(smtp.sent) == 2 and len(deliveries(db)) == 2


def test_turning_critical_later_is_emailed_and_unread_again(db, settings, smtp):
    store(db, [alert(severity="high")], NOW - timedelta(hours=30))
    db.add(AlertRead(alert_id=stored(db)[0].id, username="dg"))
    store(db, [alert(severity="high")])
    assert len(db.all(select(AlertRead))) == 1
    store(db, [alert()])
    assert db.all(select(AlertRead)) == []
    assert delivery.send_alert_emails_task()["sent"] == 2
    db.add(AlertRead(alert_id=stored(db)[0].id, username="dg"))
    store(db, [alert(severity="high")])
    store(db, [alert()])
    assert len(db.all(select(AlertRead))) == 1


def test_an_answered_rumour_closes_at_once(db):
    store(db, [rumour(95)])
    store(db, [], NOW + timedelta(minutes=5))
    assert stored(db)[0].closed_at is not None


def test_connection_failures_are_retried_three_times_with_growing_delay(db, settings, smtp, caplog):
    store(db, [alert(district="MH-04")])
    smtp.connect_error = ConnectionRefusedError("state@example.com")
    for minutes, tries in ((0, 1), (4, 1), (6, 2), (34, 2), (36, 3), (600, 3)):
        wait(db, minutes)
        delivery.send_alert_emails_task()
        assert smtp.steps.count("connect") == tries
    row, = deliveries(db)
    assert (row.status, row.attempts, row.last_error) == ("failed", 3, "ConnectionRefusedError")
    assert "example.com" not in caplog.text


def test_a_refused_message_is_retried(db, settings, smtp):
    store(db, [alert(district="MH-04")])
    smtp.error = smtplib.SMTPRecipientsRefused({"state@example.com": (550, b"no")})
    delivery.send_alert_emails_task()
    smtp.error = None
    wait(db, 6)
    assert delivery.send_alert_emails_task()["sent"] == 1


@pytest.mark.parametrize("error", [smtplib.SMTPServerDisconnected("gone"), TimeoutError()])
def test_a_line_lost_while_sending_is_never_retried(db, settings, smtp, error):
    store(db, [alert(district="MH-04")])
    smtp.error = error
    delivery.send_alert_emails_task()
    smtp.error = None
    wait(db, 600)
    delivery.send_alert_emails_task()
    row, = deliveries(db)
    assert (row.status, smtp.steps.count("send")) == ("unknown", 1)


def test_an_error_on_quit_does_not_undo_a_sent_message(db, settings, smtp):
    store(db, [alert(district="MH-04")])
    smtp.quit_error = smtplib.SMTPResponseException(421, b"closing")
    assert delivery.send_alert_emails_task() == {"status": "done", "sent": 1, "failed": 0}
    assert deliveries(db)[0].status == "sent"


def test_a_crash_while_sending_is_not_repeated(db, settings, smtp):
    store(db, [alert(district="MH-04")])
    smtp.error = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        delivery.send_alert_emails_task()
    smtp.error = None
    wait(db, 600)
    delivery.send_alert_emails_task()
    assert smtp.steps.count("send") == 1


@pytest.mark.parametrize("headers, expected", [(ADMIN, 200), (KONKAN, 0)])
def test_only_the_state_may_go_below_the_story_minimum(db, settings, client, headers, expected):
    story(db, "Lone story", district_code="MH-04")
    found = client.get("/api/v1/alerts/active?min_events=1", headers=headers).json()["total"]
    evaluated = client.post("/api/v1/alerts/evaluate", headers=headers, json={"min_events": 1}).json()["total"]
    assert (found, evaluated) == ((1, 1) if expected else (0, 0))


def test_sample_tickets_do_not_feed_the_forecast(db):
    for origin in (DEMO_ORIGIN, "officer"):
        event = story(db, origin)
        db.add(FactCheckTicket(canonical_event_id=event.id, claim_text=origin, event_timestamp=NOW, status="OPEN", origin=origin))
    with db.context() as session:
        features, _, _ = predictive_router.build_latest_stgnn_inputs(session)
    assert features[:, 2, :].sum() == 1


def test_sample_tickets_are_left_out_of_rumour_answers(db):
    for origin, claim in ((DEMO_ORIGIN, "sample claim"), ("officer", "real claim")):
        event = story(db, claim)
        db.add(FactCheckTicket(canonical_event_id=event.id, claim_text=claim, event_timestamp=NOW, status="OPEN", origin=origin))
    admin = tools.CopilotPrincipal(username="dg", role=UserRole.DG_STATE_ADMIN.value)
    result = tools.tool_active_rumors(admin, tools.ActiveRumorsArgs())
    assert [ticket["claim_text"] for ticket in result["data"]["tickets"]] == ["real claim"]


def forecast(db, monkeypatch, headers, session=True, query=""):
    app = FastAPI()
    app.include_router(predictive_router.router)

    def get_db():
        if not session:
            yield None
            return
        with db.context() as active:
            yield active

    app.dependency_overrides[predictive_router.get_db] = get_db
    rows = [{"district_code": code, "risk_score": 0.5} for code in ("MH-04", "MH-07")]
    calls = []

    def dispatch(**_):
        calls.append(1)
        return SimpleNamespace(get=lambda timeout: {"district_risk_matrix": rows})

    monkeypatch.setattr(predictive_router.infer_stgnn_onnx_task, "apply_async", dispatch)
    return TestClient(app).get(f"/api/v1/predictive/stgnn{query}", headers=headers).json(), calls


@pytest.mark.parametrize("session", [True, False])
def test_no_data_is_an_unavailable_forecast_not_a_live_one(db, monkeypatch, session):
    body, calls = forecast(db, monkeypatch, ADMIN, session=session)
    assert (body["source_status"], body["district_risk_matrix"], calls) == ("unavailable", [], [])


def test_neighbours_outside_the_area_are_not_named(db, monkeypatch):
    story(db, "Rain")

    def neighbours(headers, query=""):
        body, _ = forecast(db, monkeypatch, headers, query=query)
        assert body["source_status"] == "live"
        return {name for row in body["district_risk_matrix"] for name in row["predicted_contagion_districts"]}

    konkan = set(predictive_router.resolve_division_district_codes("Konkan"))
    assert neighbours(PUNE) == set()
    assert neighbours(KONKAN) and neighbours(KONKAN) <= konkan
    assert neighbours(ADMIN, "?district_code=MH-07")
