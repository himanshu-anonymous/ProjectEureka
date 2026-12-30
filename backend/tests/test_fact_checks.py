"""Public fact-check feeds become rumour tickets without touching news, evidence or tone figures."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape

import pytest
from sqlalchemy import select

from eureka.alerts.rules_engine import evaluate_alert_rules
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


def test_a_claim_about_one_district_opens_one_ticket_timed_from_detection(db, read):
    assert read(feed(PUNE)) == {"tickets": 1}
    assert read(feed(PUNE)) == {}

    ticket, = db.all(select(FactCheckTicket))
    event, = db.all(select(CanonicalEvent))
    assert (ticket.status, ticket.origin, ticket.refuted_at) == ("OPEN", "feed", None)
    assert ticket.event_timestamp.replace(tzinfo=timezone.utc) == NOW
    assert "https://checks.example/fact-check/" in ticket.resolution_notes
    assert (event.district_code, event.verification_status, event.sentiment_label) == ("MH-07", "DISPUTED", None)


def test_the_same_claim_from_two_sites_is_one_ticket_with_two_sources(db, read):
    read(feed(PUNE), "One")
    read(feed(PUNE + " footage"), "Two")
    assert len(db.all(select(FactCheckTicket))) == 1
    assert len(db.all(select(EventSourceLink))) == 2


def test_a_state_claim_without_one_district_waits_for_an_officer(db, read):
    title = "महाराष्ट्रात शिपाई भरतीचा व्हायरल दावा दिशाभूल करणारा"
    assert read(feed(title)) == {"for review": 1}
    assert db.all(select(FactCheckTicket)) == []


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


def test_fact_checks_change_only_the_rumour_part_of_the_score(db, read, monkeypatch):
    monkeypatch.setattr("eureka.core.database.is_sqlite_fallback_allowed", lambda: True)
    db.add(canonical_event(sentiment_label="positive", verification_status="VERIFIED"))
    with db.session() as session:
        before = CompositeScoringEngine.compute_window_scores(session)
    read(feed(PUNE))
    with db.session() as session:
        after = CompositeScoringEngine.compute_window_scores(session)
    assert (before.volume_score, after.volume_score) == (None, 0.0)
    assert (before.sentiment_score, before.crisis_sla_score) == (after.sentiment_score, after.crisis_sla_score)


def test_alerts_cover_real_tickets_and_skip_samples(db, read):
    read(feed(PUNE), now=NOW - timedelta(minutes=100))
    sample = canonical_event(district_code="MH-03")
    db.add(sample, FactCheckTicket(
        canonical_event_id=sample.id, claim_text="c", is_rumor=True, origin="demo",
        event_timestamp=NOW - timedelta(days=20), status="OPEN",
    ))
    with db.session() as session:
        alerts = evaluate_alert_rules(session, now=NOW)["alerts"]
    assert [a["district_code"] for a in alerts if a["rule_id"] == "rumor_sla_breach_risk"] == ["MH-07"]
