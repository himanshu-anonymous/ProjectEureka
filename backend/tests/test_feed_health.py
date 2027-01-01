"""One broken feed never stops the others, and each feed's state is told apart."""

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from eureka.api.auth import create_access_token
from eureka.api.routers import pipeline_health
from eureka.core.config import get_settings
from eureka.ingestion import rss_connector
from eureka.ingestion.feed_health import error_kind, feed_health
from eureka.models.enums import SourceLane, UserRole
from eureka.models.orm import IngestionRun, RawEvent, SourceRegistry
from pipeline_db import PipelineDb

FEEDS = [{"name": name, "url": f"https://feeds.example/{name}", "language": "en", "outlet": name} for name in ("Broken", "Good", "Silent")]
XML = "<rss><channel><item><title>Pune bridge opened</title><link>https://feeds.example/1</link></item></channel></rss>"


def fetch(url):
    if url.endswith("Broken"):
        request = httpx.Request("GET", url)
        raise httpx.HTTPStatusError("403 from host 10.0.0.1", request=request, response=httpx.Response(403, request=request))
    return XML if url.endswith("Good") else "<rss><channel></channel></rss>"


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    monkeypatch.setattr(rss_connector, "sync_db_context", database.context)
    monkeypatch.setattr(pipeline_health, "sync_db_context", database.context)
    monkeypatch.setattr(rss_connector, "fetch_rss_xml", fetch)
    monkeypatch.setattr(get_settings(), "RSS_FEEDS_JSON", json.dumps(FEEDS))
    monkeypatch.setattr("eureka.irf_binding.binding_tasks.normalize_and_bind_task.delay", lambda raw_id: None)
    return database


def states(db, later=timedelta()):
    with db.context() as session:
        return {feed["name"]: feed for feed in feed_health(session, datetime.now(timezone.utc) + later)}


def test_one_bad_feed_does_not_stop_the_others_and_is_warned_about_once(db, caplog):
    with caplog.at_level(logging.WARNING, logger=rss_connector.__name__):
        first = rss_connector.poll_rss_feeds_task.run()
        rss_connector.poll_rss_feeds_task.run()
    assert [item["status"] for item in first["results"]] == ["failed", "completed", "completed"]
    assert len([record for record in caplog.records if "started failing" in record.getMessage()]) == 1
    health = states(db)
    assert [health[name]["status"] for name in ("Broken", "Good", "Silent")] == ["failing", "ok", "quiet"]
    assert (health["Broken"]["last_error"], health["Broken"]["last_success"], health["Broken"]["new_24h"]) == ("refused", None, None)
    assert (health["Good"]["new_24h"], health["Silent"]["new_24h"], health["Good"]["last_error"]) == (1, 0, None)
    assert states(db, timedelta(minutes=61))["Good"]["status"] == "failing"


def test_a_feed_that_breaks_while_being_saved_is_recorded_and_skipped(db, monkeypatch):
    real = rss_connector.parse_rss_feed

    def parse(xml, **kwargs):
        items = real(xml, **kwargs)
        return [None] if kwargs["outlet"] == "Silent" else items

    monkeypatch.setattr(rss_connector, "parse_rss_feed", parse)
    monkeypatch.setattr(get_settings(), "RSS_FEEDS_JSON", json.dumps(FEEDS[::-1]))
    results = rss_connector.poll_rss_feeds_task.run()["results"]
    assert [item["status"] for item in results] == ["failed", "completed", "failed"]
    assert len(db.all(select(RawEvent))) == 1
    assert states(db)["Silent"]["last_error"] == "other"


def test_a_feed_never_polled_is_failing_and_reading_health_creates_nothing(db):
    assert {feed["status"] for feed in states(db).values()} == {"failing"}
    assert db.all(select(SourceRegistry)) == [] and db.all(select(IngestionRun)) == []


def test_error_kinds():
    assert error_kind(httpx.ConnectTimeout("t")) == "timeout"
    assert error_kind(httpx.ConnectError("c")) == "network"
    assert error_kind(ValueError("too large")) == "rejected"
    try:
        raise ValueError("hostname could not be resolved") from OSError("dns")
    except ValueError as unresolved:
        assert error_kind(unresolved) == "network"


def test_a_nameless_feed_never_shows_its_address(db, monkeypatch):
    feeds = [{"url": "https://feeds.example/Good?key=secret"}, {"url": "https://feeds.example/Silent", "outlet": "Paper"}]
    monkeypatch.setattr(get_settings(), "RSS_FEEDS_JSON", json.dumps(feeds))
    rss_connector.poll_rss_feeds_task.run()
    assert list(states(db)) == ["Feed 1", "Paper"]


def test_a_slow_schedule_allows_two_polls_before_failing(db, monkeypatch):
    rss_connector.poll_rss_feeds_task.run()
    monkeypatch.setattr(get_settings(), "RSS_POLL_INTERVAL_SECONDS", 3600)
    assert states(db, timedelta(minutes=110))["Good"]["status"] == "ok"
    assert states(db, timedelta(minutes=121))["Good"]["status"] == "failing"


def test_two_sources_with_one_address_do_not_break_the_report(db):
    for name in ("First", "Second"):
        db.add(SourceRegistry(id=uuid.uuid4(), name=name, lane=SourceLane.LANE_3_SCRAPE_WEB, base_url=FEEDS[1]["url"], config_json={}))
    assert len(states(db)) == 3


def test_state_admins_see_the_feeds_without_addresses_or_error_text(db, monkeypatch):
    rss_connector.poll_rss_feeds_task.run()
    app = FastAPI()
    app.include_router(pipeline_health.router)
    client = TestClient(app)

    def ask(role, district=None):
        headers = {"Authorization": f"Bearer {create_access_token(str(uuid.uuid4()), role, district)}"}
        return client.get("/api/v1/ops/pipelines", headers=headers)

    assert ask(UserRole.DISTRICT_COLLECTOR, "MH-07").status_code == 403
    response = ask(UserRole.DG_STATE_ADMIN)
    assert (response.json()["status"], len(response.json()["feeds"])) == ("attention", 3)
    assert "10.0.0.1" not in response.text and "feeds.example" not in response.text

    monkeypatch.setattr(get_settings(), "RSS_FEEDS_JSON", "[not json")
    assert ask(UserRole.DG_STATE_ADMIN).json()["feeds"] is None


PAGE = "<!DOCTYPE html><html><body>Busy</body></html>"


@pytest.mark.parametrize("replies, expected", [
    ([PAGE, XML], XML),
    ([httpx.ConnectError("tls"), PAGE, XML], XML),
    ([PAGE, PAGE, PAGE], PAGE),
])
def test_a_brief_fault_is_tried_again(monkeypatch, replies, expected):
    waits, left = [], list(replies)

    def once(url, timeout):
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(rss_connector, "_fetch_rss_once", once)
    monkeypatch.setattr(rss_connector.time, "sleep", waits.append)
    assert rss_connector.fetch_rss_xml("https://feeds.example/x") == expected
    assert left == [] and waits == [2, 8][: len(replies) - 1]


@pytest.mark.parametrize("fault", [httpx.ReadTimeout("slow"), ValueError("private address")])
def test_a_timeout_or_a_blocked_address_is_not_tried_again(monkeypatch, fault):
    calls = []

    def once(url, timeout):
        calls.append(url)
        raise fault

    monkeypatch.setattr(rss_connector, "_fetch_rss_once", once)
    with pytest.raises(type(fault)):
        rss_connector.fetch_rss_xml("https://feeds.example/x")
    assert len(calls) == 1
