"""In-memory database helpers shared by the ingestion continuity tests."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from eureka.models.base import Base
from eureka.models.enums import SourceLane
from eureka.models.orm import CanonicalEvent, NormalizedRecord, RawEvent, SourceRegistry


class PipelineDb:
    def __init__(self):
        engine = create_engine(
            "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(engine)
        self.session = sessionmaker(engine, autoflush=False, expire_on_commit=False)

    @contextmanager
    def context(self):
        with self.session() as session:
            yield session
            session.commit()

    def add(self, *rows):
        with self.context() as session:
            session.add_all(rows)
        return rows[0]

    def all(self, statement):
        with self.session() as session:
            return session.execute(statement).scalars().all()


def raw_event(text="Flood relief camp opened in Kolhapur", ingested_at=None, **metadata):
    return RawEvent(
        id=uuid.uuid4(), ingestion_run_id=uuid.uuid4(), source_id=uuid.uuid4(),
        lane=SourceLane.LANE_3_SCRAPE_WEB, payload_hash=uuid.uuid4().hex, raw_content=text,
        raw_metadata=metadata, ingested_at=ingested_at or datetime.now(timezone.utc),
    )


def normalized_record(raw, text=None):
    return NormalizedRecord(
        id=uuid.uuid4(), raw_event_id=raw.id, title="t", cleaned_text=text or raw.raw_content,
        detected_language="en", script="Latin", normalized_timestamp=datetime.now(timezone.utc),
        entities={}, claims=[],
    )


def canonical_event(**values):
    now = datetime.now(timezone.utc)
    return CanonicalEvent(**{
        "id": uuid.uuid4(), "title": "t", "summary": "s", "primary_language": "en",
        "district_code": "MH-01", "district_name": "Mumbai City", "status": "pending_review",
        "verification_status": "UNVERIFIED", "first_detected_at": now, "last_updated_at": now,
        **values,
    })


def source(lane, **config):
    return SourceRegistry(
        id=uuid.uuid4(), name=uuid.uuid4().hex, lane=lane, base_url="https://source.example/a",
        config_json=config, is_active=True,
    )
