"""An unchanged item must not cost a source the new items fetched with it."""

import json

import pytest
from sqlalchemy import select

from eureka.models.enums import IngestionRunStatus, SourceLane
from eureka.models.orm import IngestionRun, RawEvent
from eureka.quad_ingestion.api_connectors import BaseApiConnector
from eureka.quad_ingestion.crawl4ai_scraper import Crawl4AIScraperService
from eureka.tasks import irf_tasks, quad_tasks
from pipeline_db import PipelineDb, source


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    monkeypatch.setattr(quad_tasks, "sync_db_context", database.context)
    monkeypatch.setattr(irf_tasks.normalize_and_bind_task, "delay", lambda _: None)
    return database


@pytest.mark.parametrize("lane, key", [
    (SourceLane.LANE_1_API_GOV, "records"), (SourceLane.LANE_2_API_PORTAL, "data"),
])
def test_api_source_keeps_new_items_and_skips_seen_ones(db, monkeypatch, lane, key):
    pages = [[{"n": 1}], [{"n": 1}, {"n": 2}, {"n": 2}]]
    monkeypatch.setattr(BaseApiConnector, "fetch_json", lambda *_, **__: {key: pages.pop(0)})
    source_id = str(db.add(source(lane)).id)

    counts = [quad_tasks.ingest_source_task.run(source_id)["items_ingested"] for _ in range(2)]

    assert counts == [1, 1]
    assert [json.loads(row.raw_content)["n"] for row in db.all(select(RawEvent))] == [1, 2]
    assert {run.status for run in db.all(select(IngestionRun))} == {IngestionRunStatus.COMPLETED}


def test_crawl_keeps_the_changed_page_when_another_is_unchanged(db, monkeypatch):
    pages = {"u1": "same", "u2": "old", "u3": "same"}
    monkeypatch.setattr(
        Crawl4AIScraperService, "scrape_url_sync", lambda self, url, *_: {"markdown": pages[url], "url": url}
    )
    source_id = str(db.add(source(SourceLane.LANE_3_SCRAPE_WEB, urls=list(pages))).id)
    assert quad_tasks.ingest_source_task.run(source_id)["items_ingested"] == 2

    pages["u2"] = "new"
    assert quad_tasks.ingest_source_task.run(source_id)["items_ingested"] == 1
    assert {row.raw_content for row in db.all(select(RawEvent))} == {"same", "old", "new"}


def test_two_sources_may_hold_the_same_item(db, monkeypatch):
    monkeypatch.setattr(BaseApiConnector, "fetch_json", lambda *_, **__: {"records": [{"n": 1}]})
    for _ in range(2):
        source_id = str(db.add(source(SourceLane.LANE_1_API_GOV)).id)
        assert quad_tasks.ingest_source_task.run(source_id)["items_ingested"] == 1
