from contextlib import contextmanager
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import uuid

import pytest
from fastapi import Response, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eureka.api.auth import TokenData
from eureka.copilot.config import CopilotSettings, DEFAULT_COPILOT_SECRET_SALT
from eureka.copilot.tools import ActiveRumorsArgs, CopilotPrincipal, tool_active_rumors
from eureka.models.enums import UserRole
from eureka.models.orm import ExtractionCheckpoint, TranscriptSegment
from eureka.workers import extraction_tasks


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def scalars(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, rows):
        self.rows = rows
        self.statements = []
        self.added = []
        self.committed = False

    def execute(self, statement):
        self.statements.append(statement)
        if self.rows and isinstance(self.rows[0], list):
            return _Rows(self.rows[len(self.statements) - 1])
        return _Rows(self.rows)

    def add(self, item):
        self.added.append(item)

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _session_context(session):
    @contextmanager
    def context():
        yield session
    return context


def test_dm_pipelines_reads_database_with_district_scoping(monkeypatch):
    from eureka.api.routers import hermes_router

    ticket_id = uuid.uuid4()
    event_time = datetime.now(timezone.utc)
    ticket = SimpleNamespace(
        id=ticket_id, event_timestamp=event_time, status="OPEN",
        claim_text="Verified claim under review", resolution_notes=None,
    )
    event = SimpleNamespace(district_code="MH-01", district_name="Mumbai City")
    session = _FakeSession([[(ticket, event)], []])
    monkeypatch.setattr(hermes_router, "sync_db_context", _session_context(session))
    user = TokenData(
        username="collector", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-01"
    )

    result = asyncio.run(hermes_router.list_dm_pipelines(Response(), None, user))

    assert len(result) == 1
    assert result[0]["id"] == str(ticket_id)
    assert result[0]["source_status"] == "live"
    assert "canonical_events.district_code" in str(session.statements[0])
    with pytest.raises(HTTPException) as error:
        asyncio.run(hermes_router.list_dm_pipelines(Response(), "MH-02", user))
    assert error.value.status_code == 403


def test_active_rumors_queries_db_and_scopes_district(monkeypatch):
    from eureka.copilot import tools

    ticket = SimpleNamespace(
        id=uuid.uuid4(), event_timestamp=datetime.now(timezone.utc), claim_text="A live rumor",
        status="OPEN", is_rumor=True,
    )
    event = SimpleNamespace(district_code="MH-01")
    session = _FakeSession([(ticket, event)])
    monkeypatch.setattr(tools, "sync_db_context", _session_context(session))
    principal = CopilotPrincipal(
        username="collector", role="ROLE_DISTRICT_COLLECTOR", district_code="MH-01"
    )

    response = tool_active_rumors(principal, ActiveRumorsArgs())

    assert response["source_status"] == "live"
    assert response["data"]["tickets"][0]["district_code"] == "MH-01"
    assert "canonical_events.district_code IN" in str(session.statements[0])
    denied = tool_active_rumors(principal, ActiveRumorsArgs(district_code="MH-02"))
    assert denied["error"] == "PERMISSION_DENIED"


def test_dm_pipeline_action_requires_exact_ticket_and_authorized_district(monkeypatch):
    from eureka.api.routers import hermes_router

    ticket = SimpleNamespace(
        id=uuid.uuid4(), status="OPEN", resolution_notes=None
    )
    event = SimpleNamespace(district_code="MH-01")
    session = _FakeSession([(ticket, event)])
    monkeypatch.setattr(hermes_router, "sync_db_context", _session_context(session))
    user = TokenData(
        username="collector", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-01"
    )
    result = asyncio.run(
        hermes_router.execute_dm_action(
            str(ticket.id),
            hermes_router.DMActionRequest(action="request_edits", notes="Need clarification"),
            user,
        )
    )
    assert result["source_status"] == "live"
    assert ticket.status == "IN_PROGRESS"
    assert session.committed is True
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            hermes_router.execute_dm_action(
                "not-a-ticket-id",
                hermes_router.DMActionRequest(action="reject"),
                user,
            )
        )
    assert error.value.status_code == 404


def test_transcript_extraction_is_bounded_and_media_backfill_is_opt_in(monkeypatch):
    engine = create_engine("sqlite://")
    TranscriptSegment.__table__.create(engine)
    ExtractionCheckpoint.__table__.create(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as connection:
        connection.execute(
            TranscriptSegment.__table__.insert(),
            [
                {
                    "id": f"segment-{i:03d}", "stream_id": "stream-1",
                    "start_time": float(i), "end_time": float(i + 1),
                    "text": "district update", "language": "mr", "provider": "test",
                    "model": "test", "machine_generated": True, "created_at": now,
                }
                for i in range(110)
            ],
        )
    processed = []
    monkeypatch.setattr(
        extraction_tasks,
        "process_record_text_extraction",
        lambda **kwargs: processed.append(kwargs["source_id"]) or {},
    )
    monkeypatch.setenv("ALLOW_MEDIA_EVENTS_BACKFILL", "false")
    with Session(engine) as session:
        assert extraction_tasks.run_table_extraction(
            session, "transcript_segments", batch_size=500, max_records=1000
        ) == 100
        assert extraction_tasks.run_table_extraction(
            session, "media_events", batch_size=500, max_records=1000
        ) == 0
    assert len(processed) == 100
    engine.dispose()


def test_production_memory_disables_default_placeholder_salt(monkeypatch):
    settings = CopilotSettings(
        COPILOT_MEMORY_ENABLED=True,
        ENVIRONMENT="production",
        COPILOT_SECRET_SALT=DEFAULT_COPILOT_SECRET_SALT,
    )
    assert settings.COPILOT_MEMORY_ENABLED is False
    assert settings.has_safe_memory_salt() is False
    safe = CopilotSettings(
        COPILOT_MEMORY_ENABLED=True,
        ENVIRONMENT="staging",
        COPILOT_SECRET_SALT="deployment-specific-salt",
    )
    assert safe.COPILOT_MEMORY_ENABLED is True
    assert safe.has_safe_memory_salt() is True
    unsafe_staging = CopilotSettings(
        COPILOT_MEMORY_ENABLED=True,
        ENVIRONMENT="staging",
        COPILOT_SECRET_SALT=DEFAULT_COPILOT_SECRET_SALT,
    )
    assert unsafe_staging.COPILOT_MEMORY_ENABLED is False


def test_evidence_upsert_is_idempotent_and_search_filter_is_district_scoped(monkeypatch):
    from eureka.copilot import evidence_index

    settings = CopilotSettings(
        COPILOT_EVIDENCE_INDEX_ENABLED=True,
        QDRANT_URL="http://qdrant.local",
    )
    monkeypatch.setattr(evidence_index, "get_copilot_settings", lambda: settings)
    row = (
        "canonical_events", "event-1", "MH-01", "Approved verified evidence",
        datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    cursor_calls = []
    monkeypatch.setattr(
        evidence_index,
        "_approved_records",
        lambda session, limit, cursor=None: cursor_calls.append(cursor) or ([] if cursor else [row]),
    )
    monkeypatch.setattr(
        evidence_index,
        "_embed_many",
        lambda texts: [[0.1, 0.2, 0.3] for _ in texts],
    )
    monkeypatch.setattr(evidence_index, "_ensure_collection", lambda dimension: dimension == 3)
    monkeypatch.setattr(evidence_index, "sync_db_context", lambda: _session_context(object())())
    calls = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"result": []}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def put(self, url, **kwargs):
            calls.append((url, kwargs.get("json")))
            return FakeResponse()

        def post(self, url, **kwargs):
            calls.append((url, kwargs.get("json")))
            return FakeResponse()

    monkeypatch.setattr(evidence_index.httpx, "Client", FakeClient)
    first = evidence_index.index_approved_evidence_batch()
    second = evidence_index.index_approved_evidence_batch()
    next_page = evidence_index.index_approved_evidence_batch(cursor=first["next_cursor"])
    assert first["indexed"] == second["indexed"] == 1
    assert next_page["indexed"] == 0
    assert first["next_cursor"]["source_id"] == "event-1"
    assert cursor_calls == [None, None, first["next_cursor"]]
    point_one = calls[0][1]["points"][0]
    point_two = calls[1][1]["points"][0]
    assert point_one["id"] == point_two["id"]
    assert point_one["payload"]["district_code"] == "MH-01"

    evidence_index.search_verified_evidence("query", ["MH-01"], 5)
    filter_payload = calls[-1][1]["filter"]
    assert {"key": "district_code", "match": {"any": ["MH-01"]}} in filter_payload["must"]
    assert {"key": "verification_status", "match": {"value": "VERIFIED"}} in filter_payload["must"]


def test_qdrant_results_are_revalidated_against_postgres(monkeypatch):
    from eureka.copilot import evidence_index

    event = SimpleNamespace(
        id="event-1", district_code="MH-01", status="approved",
        verification_status="VERIFIED", title="t", last_updated_at=None,
    )
    session = _FakeSession([[event], []])
    monkeypatch.setattr(evidence_index, "sync_db_context", _session_context(session))
    hits = [
        {"source_type": "canonical_events", "source_id": "event-1", "district_code": "MH-01"},
        {"source_type": "canonical_events", "source_id": "deleted", "district_code": "MH-01"},
    ]

    valid = evidence_index.revalidate_evidence_hits(hits, ["MH-01"])

    assert [item["source_id"] for item in valid] == ["event-1"]
    assert len(session.statements) == 2


def test_statewide_hit_needs_statewide_scope_and_keeps_its_own_date(monkeypatch):
    from eureka.copilot import evidence_index

    published = datetime(2020, 3, 4, tzinfo=timezone.utc)
    event = SimpleNamespace(
        id="event-1", district_code=None, status="approved", verification_status="VERIFIED",
        title="old release", last_updated_at=published,
    )

    def check(scope):
        monkeypatch.setattr(evidence_index, "sync_db_context", _session_context(_FakeSession([[event], []])))
        hit = {"source_type": "canonical_events", "source_id": "event-1", "district_code": "STATEWIDE"}
        return evidence_index.revalidate_evidence_hits([hit], scope)

    assert check(["MH-01"]) == []
    [hit] = check(["MH-01", evidence_index.STATEWIDE])
    assert (hit["district_code"], hit["title"], hit["as_of"]) == (None, "old release", published)


def test_qdrant_collection_dimension_must_match_embedder(monkeypatch):
    from eureka.copilot import evidence_index

    monkeypatch.setattr(
        evidence_index,
        "get_copilot_settings",
        lambda: CopilotSettings(QDRANT_URL="http://qdrant.local"),
    )

    class ExistingCollection:
        status_code = 200

        def json(self):
            return {"result": {"config": {"params": {"vectors": {"size": 1536}}}}}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, *_args, **_kwargs):
            return ExistingCollection()

    monkeypatch.setattr(evidence_index.httpx, "Client", FakeClient)
    with pytest.raises(ValueError, match="vector dimension"):
        evidence_index._ensure_collection(768)
