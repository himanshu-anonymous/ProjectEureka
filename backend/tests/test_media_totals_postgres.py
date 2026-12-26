"""Trigger-maintained media totals. Needs a disposable PostgreSQL database in EUREKA_TEST_POSTGRES_URL."""

import importlib.util
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from eureka.db.models import MediaEvent
from eureka.scoring import media_totals

URL = os.getenv("EUREKA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="EUREKA_TEST_POSTGRES_URL is not set")
BACKEND = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, BACKEND / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ALL_ROWS = """
SELECT coalesce(district, '') AS district, coalesce(event_type, '') AS event_type, count(*) AS records,
       count(*) FILTER (WHERE turnaround_time_mins <= 60) AS fast, count(*) FILTER (WHERE crisis_resolved) AS resolved,
       coalesce(sum(sentiment_score), 0) AS sentiment_sum, count(sentiment_score) AS sentiment_rows
FROM media_events GROUP BY district, event_type
"""


def row(key, district="Pune", event_type="Press Release", minutes=10.0, sentiment=0.5, resolved=None):
    return MediaEvent(
        record_id=key,
        district=district,
        event_type=event_type,
        event_timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        turnaround_time_mins=minutes,
        sentiment_score=sentiment,
        crisis_resolved=resolved,
    )


@pytest.fixture
def connection():
    engine = create_engine(URL)
    schema = "media_totals_test"
    with engine.connect() as conn:
        outer = conn.begin()
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        MediaEvent.__table__.create(conn)
        migration = load("totals_migration", "alembic/versions/007_media_event_totals.py")
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            yield conn
        outer.rollback()
    engine.dispose()


def live_and_stored(connection):
    with Session(connection, join_transaction_mode="create_savepoint") as session:
        stored = media_totals.district_media_totals(session)
        live = {}
        for item in session.execute(text(ALL_ROWS)):
            live[(item.district, item.event_type)] = tuple(item[2:])
        table = {
            (item.district, item.event_type): tuple(item[2:])
            for item in session.execute(text("SELECT * FROM media_event_totals WHERE records > 0"))
        }
    assert table.keys() == live.keys()
    for key in live:
        assert table[key] == pytest.approx(live[key])
    return stored


def test_totals_follow_every_kind_of_write(connection):
    backfill = load("backfill_media_totals", "scripts/backfill_media_totals.py").backfill
    with Session(connection, join_transaction_mode="create_savepoint") as session:
        session.add_all([row("a"), row("b", minutes=90.0, sentiment=None), row("c", None, None)])
        session.commit()
    assert backfill(connection) == 3
    assert live_and_stored(connection)["Pune"].fast_releases == 1

    with Session(connection, join_transaction_mode="create_savepoint") as session:
        session.add_all([row("d", event_type="Fact-Check Ticket", resolved=True), row("e", "Nagpur")])
        session.commit()
    assert live_and_stored(connection)["Pune"].resolved_crises == 1

    connection.execute(text("UPDATE media_events SET district = 'Thane', sentiment_score = -1 WHERE record_id IN ('a', 'd')"))
    totals = live_and_stored(connection)
    assert (totals["Pune"].records, totals["Thane"].records) == (1, 2)

    connection.execute(text("DELETE FROM media_events WHERE district = 'Nagpur'"))
    assert "Nagpur" not in live_and_stored(connection)

    connection.execute(text("INSERT INTO media_events SELECT * FROM media_events ON CONFLICT DO NOTHING"))
    live_and_stored(connection)
    assert backfill(connection) == 4
    connection.execute(text("TRUNCATE media_events"))
    assert live_and_stored(connection) == {}


def test_reader_leaves_media_events_alone_once_filled(connection):
    backfill = load("backfill_media_totals", "scripts/backfill_media_totals.py").backfill
    with Session(connection, join_transaction_mode="create_savepoint") as session:
        session.add(row("a"))
        session.commit()
    executed = []
    event.listen(connection, "before_cursor_execute", lambda c, cur, sql, *rest: executed.append(sql))
    with Session(connection, join_transaction_mode="create_savepoint") as session:
        before = media_totals.district_media_totals(session, ["Pune"])
        assert any("FROM media_events" in sql for sql in executed)
        backfill(connection)
        executed.clear()
        assert media_totals.district_media_totals(session, ["Pune"]) == before
        assert media_totals.district_media_totals(session, ["Nagpur"]) == {}
    assert executed and not any("FROM media_events" in sql for sql in executed)
