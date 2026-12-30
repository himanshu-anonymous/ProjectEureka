"""The scheduled evidence refresh must reach new evidence without starting over."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from eureka.copilot import evidence_index
from eureka.copilot.config import CopilotSettings
from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.models.orm import FactCheckTicket
from pipeline_db import PipelineDb, canonical_event

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _approved(minute):
    return canonical_event(
        title=f"event {minute}", status="approved", verification_status="VERIFIED",
        last_updated_at=START + timedelta(minutes=minute), updated_at=START + timedelta(minutes=minute),
    )


class Qdrant:
    def __init__(self):
        self.exists = False
        self.writes = []
        self.down = False

    def client(self, **_):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def _response(self, status, body=None):
        request = evidence_index.httpx.Request("GET", "http://qdrant.local")
        return evidence_index.httpx.Response(status, json=body or {}, request=request)

    def get(self, *_, **__):
        if not self.exists:
            return self._response(404)
        return self._response(200, {"result": {"config": {"params": {"vectors": {"size": 1}}}}})

    def put(self, url, json=None, **_):
        if "/points" not in url:
            self.exists = True
        elif self.down:
            return self._response(503)
        else:
            self.writes.append([point["payload"]["text"].split("\n")[0] for point in json["points"]])
        return self._response(200)


@pytest.fixture
def index(monkeypatch):
    db, qdrant = PipelineDb(), Qdrant()
    settings = CopilotSettings(COPILOT_EVIDENCE_INDEX_ENABLED=True, QDRANT_URL="http://qdrant.local")
    monkeypatch.setattr(evidence_index, "get_copilot_settings", lambda: settings)
    monkeypatch.setattr(evidence_index, "sync_db_context", db.context)
    monkeypatch.setattr(evidence_index, "_embed_many", lambda texts: [[0.1] for _ in texts])
    monkeypatch.setattr(evidence_index.httpx, "Client", qdrant.client)
    return db, qdrant, settings


def _refresh(**options):
    return evidence_index.index_approved_evidence_task.run(**options)


def test_runs_continue_from_the_saved_cursor(index):
    db, qdrant, _ = index
    db.add(*(_approved(minute) for minute in range(5)))

    assert _refresh(limit=2, max_pages=2)["indexed"] == 4
    assert _refresh(limit=2, max_pages=2)["indexed"] == 1
    assert _refresh(limit=2, max_pages=2)["indexed"] == 0
    db.add(_approved(9))
    assert _refresh(limit=2, max_pages=2)["indexed"] == 1

    assert qdrant.writes == [["event 0", "event 1"], ["event 2", "event 3"], ["event 4"], ["event 9"]]


def test_failed_page_is_not_skipped(index):
    db, qdrant, _ = index
    db.add(_approved(0))
    qdrant.down = True
    with pytest.raises(evidence_index.httpx.HTTPStatusError):
        _refresh()

    qdrant.down = False
    assert _refresh()["indexed"] == 1


def test_lost_collection_is_rebuilt(index):
    db, qdrant, _ = index
    db.add(_approved(0))
    _refresh()
    qdrant.exists = False

    assert _refresh()["indexed"] == 1


def test_ticket_is_indexed_when_its_event_is_approved_later(index):
    db, qdrant, _ = index
    event = canonical_event(last_updated_at=START)
    ticket = FactCheckTicket(
        id=uuid.uuid4(), canonical_event_id=event.id, claim_text="old ticket", is_rumor=True,
        event_timestamp=START, status="REFUTED", updated_at=START,
    )
    db.add(event, ticket, _approved(5))
    _refresh()

    with db.context() as session:
        late = session.get(type(event), event.id)
        late.status, late.verification_status = "approved", "VERIFIED"
        late.last_updated_at = START + timedelta(minutes=9)
    _refresh()

    assert sorted(qdrant.writes[-1]) == ["old ticket", "t"]


def test_disabled_index_does_nothing(index):
    db, qdrant, settings = index
    db.add(_approved(0))
    settings.COPILOT_EVIDENCE_INDEX_ENABLED = False
    assert _refresh()["status"] == "disabled"
    assert qdrant.writes == []


def test_refresh_is_scheduled_on_the_ml_queue_with_an_expiry():
    entry = celery_app.conf.beat_schedule["refresh-evidence-index"]
    assert entry["task"] == evidence_index.index_approved_evidence_task.name
    assert entry["options"] == {"queue": "ml_inference", "expires": entry["schedule"]}
    assert entry["schedule"] == get_settings().EVIDENCE_INDEX_INTERVAL_SECONDS
    assert CopilotSettings.model_fields["COPILOT_EVIDENCE_INDEX_ENABLED"].default is False


def test_release_published_before_the_cursor_is_still_indexed(index):
    db, qdrant, _ = index
    db.add(_approved(60))
    _refresh()
    db.add(canonical_event(
        title="old release", status="approved", verification_status="VERIFIED", district_code=None,
        last_updated_at=START - timedelta(days=900), updated_at=START + timedelta(minutes=61),
    ))

    assert _refresh()["indexed"] == 1
    assert qdrant.writes[-1] == ["old release"]
