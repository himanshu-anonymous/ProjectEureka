"""Public fact-checks become suggestions for officers without touching tickets, news or scores."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape

import pytest
from sqlalchemy import select

from eureka.alerts.rules_engine import evaluate_alert_rules
from eureka.copilot.news import _collected
from eureka.ingestion import fact_checks
from eureka.models.orm import CanonicalEvent, EventSourceLink, FactCheckTicket, IngestionRun
from eureka.scoring.scoring_engine import CompositeScoringEngine
from pipeline_db import PipelineDb, canonical_event

NOW = datetime.now(timezone.utc)
PUNE = "Fact Check: Viral video of flooded Pune station is old"


def feed(*titles, age=timedelta(hours=2)):
    items = "".join(
        f"<item><title>{escape(title)}</title><link>https://checks.example/fact-check/{abs(hash(title))}</link>"
        f"<description>The claim is false.</description><pubDate>{format_datetime(NOW - age)}</pubDate></item>"
        for title in titles
    )
    return f"<rss><channel>{items}</channel></rss>"


@pytest.fixture
def db():
    return PipelineDb()


@pytest.fixture
def read(db, monkeypatch):
    def run(xml, name="Checker", now=NOW):
        monkeypatch.setattr(fact_checks, "fetch_rss_xml", lambda url: xml)
        with db.session() as session:
            return fact_checks.read_feed(session, name, f"https://{name.lower()}.example/feed", now)
    return run


@pytest.mark.parametrize("title", [
    PUNE,
    "Religious cult video from Pune falsely viral as Asansol mine tragedy",
    "महाराष्ट्रात शिपाई भरतीचा व्हायरल दावा दिशाभूल करणारा",
])
def test_a_claim_waits_for_an_officer_without_a_ticket_or_a_district(db, read, title):
    assert read(feed(title)) == {"claims": 1}
    assert read(feed(title)) == {}
    event, = db.all(select(CanonicalEvent))
    assert (event.district_code, event.verification_status, event.sentiment_label) == (None, "DISPUTED", None)
    assert db.all(select(FactCheckTicket)) == []


def test_the_same_claim_from_two_sites_is_one_event_with_two_sources(db, read):
    read(feed(PUNE), "One")
    assert read(feed(PUNE + " footage"), "Two") == {"repeated": 1}
    assert len(db.all(select(CanonicalEvent))) == 1
    assert len(db.all(select(EventSourceLink))) == 2


@pytest.mark.parametrize("title", [
    "Hasina return bid: Old video of garment workers' strike falsely viral",
    "Viral Video Claiming To Show Sheikh Hasina At Kolkata Airport Is AI-Generated",
    "",
])
def test_claims_from_elsewhere_are_ignored(db, read, title):
    assert read(feed(title) if title else "<rss><channel/></rss>") == {}
    assert db.all(select(CanonicalEvent)) == []


def test_old_articles_do_not_start_a_new_clock(db, read):
    assert read(feed(PUNE, age=timedelta(days=5))) == {}


def test_a_broken_feed_is_recorded_and_stores_nothing(db, read):
    assert read("<!DOCTYPE x><rss/>") == {"failed feeds": 1}
    run, = db.all(select(IngestionRun))
    assert run.status == "FAILED"


def test_fact_checks_leave_the_score_alone(db, read, monkeypatch):
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)
    db.add(canonical_event(sentiment_label="positive", verification_status="VERIFIED"))
    with db.session() as session:
        before = CompositeScoringEngine.compute_window_scores(session)
    read(feed(PUNE))
    with db.session() as session:
        after = CompositeScoringEngine.compute_window_scores(session)
    assert before.volume_score is after.volume_score is None
    assert before.total_composite_score == after.total_composite_score


def test_fact_checks_are_not_listed_as_news(db, read):
    read(feed(PUNE))
    assert db.all(_collected()) == []


def test_alerts_cover_real_tickets_and_skip_samples(db):
    for district, origin in (("MH-07", "officer"), ("MH-03", "demo")):
        event = canonical_event(district_code=district)
        db.add(event, FactCheckTicket(
            canonical_event_id=event.id, claim_text="c", is_rumor=True, origin=origin,
            event_timestamp=NOW - timedelta(minutes=100), status="OPEN",
        ))
    with db.session() as session:
        alerts = evaluate_alert_rules(session, now=NOW)["alerts"]
    assert [a["district_code"] for a in alerts if a["rule_id"] == "rumor_sla_breach_risk"] == ["MH-07"]
