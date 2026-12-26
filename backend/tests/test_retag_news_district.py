"""Stored news gets its district again, with a file that can put the old one back."""

import importlib.util
import json
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, VerificationStatus
from eureka.models.orm import CanonicalEvent, EventSourceLink, IngestionRun, NormalizedRecord, OutboxEvent, RawEvent, SourceRegistry

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


@pytest.fixture
def desk(monkeypatch, tmp_path):
    path = Path(__file__).resolve().parents[1] / "scripts" / "retag_news_district.py"
    spec = importlib.util.spec_from_file_location("retag_news_district", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    engine = create_engine(f"sqlite:///{tmp_path / 'news.db'}", poolclass=NullPool)
    for model in (SourceRegistry, IngestionRun, RawEvent, NormalizedRecord, CanonicalEvent, EventSourceLink, OutboxEvent):
        model.__table__.create(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def context():
        with factory() as session:
            yield session

    monkeypatch.setattr(script, "sync_db_context", context)

    def add(title, district, via="rss_connector", state=VerificationStatus.UNVERIFIED):
        event_id, raw_id, record_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        with factory() as session:
            session.add_all([
                CanonicalEvent(id=event_id, title=title, summary=title, primary_language=DetectedLanguage.MARATHI, district_code=district,
                               district_name="old", status=CanonicalEventStatus.PENDING_REVIEW, verification_status=state,
                               first_detected_at=NOW, last_updated_at=NOW),
                RawEvent(id=raw_id, ingestion_run_id=uuid.uuid4(), source_id=uuid.uuid4(), lane="x", payload_hash=raw_id.hex,
                         raw_content=title, raw_metadata={"ingested_via": via} if via else {}),
                NormalizedRecord(id=record_id, raw_event_id=raw_id, title=title, cleaned_text=title, normalized_timestamp=NOW),
                EventSourceLink(id=uuid.uuid4(), canonical_event_id=event_id, normalized_record_id=record_id, similarity_score=1.0, bound_by="x"),
            ])
            session.commit()
        return event_id

    ids = {
        "wrong": add("Fire at a factory in Palghar", "MH-07"), "state": add("Budget session begins", "MH-01"),
        "right": add("Pune metro opens", "MH-07"), "sample": add("Nashik sample", "MH-01", via=None),
        "checked": add("Nashik story moved by an officer", "MH-01", state=VerificationStatus.VERIFIED),
    }

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["retag", "--saved", str(tmp_path / "before.json"), *args])
        script.main()
        with factory() as session:
            return {name: session.get(CanonicalEvent, key).district_code for name, key in ids.items()}, session.scalar(select(func.count(OutboxEvent.id)))

    return run, tmp_path / "before.json"


def test_dry_run_apply_and_restore(desk):
    run, saved = desk
    before = {"wrong": "MH-07", "state": "MH-01", "right": "MH-07", "sample": "MH-01", "checked": "MH-01"}
    assert run() == (before, 0) and not saved.exists()
    assert run("--apply") == ({**before, "wrong": "MH-03", "state": None}, 2)
    assert len(json.loads(saved.read_text(encoding="utf-8"))) == 2
    assert run("--restore")[0] == before


def test_an_earlier_undo_file_is_never_overwritten(desk):
    run, saved = desk
    saved.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        run("--apply")
    assert run()[0]["wrong"] == "MH-07"
