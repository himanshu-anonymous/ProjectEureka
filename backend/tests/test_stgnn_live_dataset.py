from datetime import datetime, timedelta, timezone
import uuid

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eureka.core.reference_data import BORDERS, DISTRICTS
from eureka.processor.stgnn_dataset import (
    EurekaTemporalDatasetBuilder,
    build_static_district_edge_index,
)


def _session_with_temporal_rows(now, periods=2, snapshots=3):
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE canonical_events (id TEXT PRIMARY KEY, district_code TEXT, "
            "district_name TEXT, first_detected_at DATETIME, sentiment_label TEXT, sentiment_score FLOAT)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE fact_check_tickets (id TEXT PRIMARY KEY, canonical_event_id TEXT, "
            "event_timestamp DATETIME, is_rumor BOOLEAN, refuted_at DATETIME)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE pillar_score_snapshots (district_id INTEGER, district_name TEXT, "
            "window_start DATETIME, window_end DATETIME, sentiment_score FLOAT)"
        )

        bucket_seconds = 6 * 3600
        latest_bucket = int(now.timestamp()) // bucket_seconds - 1
        bucket_count = periods + 1 + snapshots - 1
        first_bucket = latest_bucket - bucket_count + 1
        for offset in range(bucket_count):
            bucket_start = datetime.fromtimestamp(
                (first_bucket + offset) * bucket_seconds, timezone.utc
            )
            timestamp = (bucket_start + timedelta(minutes=5)).replace(tzinfo=None).isoformat(sep=" ")
            event_id = str(uuid.uuid4())
            for event_index in range(offset + 1):
                row_id = event_id if event_index == 0 else str(uuid.uuid4())
                connection.exec_driver_sql(
                    "INSERT INTO canonical_events VALUES (?, ?, ?, ?, ?, ?)",
                    (row_id, "MH-01", "Mumbai City", timestamp, "Positive", 0.6),
                )
            connection.exec_driver_sql(
                "INSERT INTO fact_check_tickets VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), event_id, timestamp, True, None),
            )
            connection.exec_driver_sql(
                "INSERT INTO pillar_score_snapshots VALUES (?, ?, ?, ?, ?)",
                (1, "Mumbai City", timestamp, timestamp, 12.5),
            )
    return engine


def test_live_dataset_uses_canonical_order_and_symmetric_canonical_topology():
    now = datetime(2026, 1, 3, 0, tzinfo=timezone.utc)
    engine = _session_with_temporal_rows(now)
    with Session(engine) as session:
        dataset = EurekaTemporalDatasetBuilder(periods=2).build_dataset_from_postgres(
            num_snapshots=3, now=now, session=session
        )

    assert [district[0] for district in DISTRICTS] == [
        f"MH-{index:02d}" for index in range(1, 37)
    ]
    edge_index, _ = build_static_district_edge_index()
    actual_edges = set(zip(edge_index[0].tolist(), edge_index[1].tolist()))
    canonical_indices = {district[0]: index for index, district in enumerate(DISTRICTS)}
    expected_edges = {(index, index) for index in range(36)}
    for source, target in BORDERS:
        left, right = canonical_indices[source], canonical_indices[target]
        expected_edges.update(((left, right), (right, left)))
    assert actual_edges == expected_edges
    assert dataset.snapshot_count == 3
    assert dataset.provenance == "live_temporal_db"
    engine.dispose()


def test_live_dataset_labels_only_observed_subsequent_bucket():
    now = datetime(2026, 1, 3, 0, tzinfo=timezone.utc)
    engine = _session_with_temporal_rows(now)
    with Session(engine) as session:
        dataset = EurekaTemporalDatasetBuilder(periods=2).build_dataset_from_postgres(
            num_snapshots=3, now=now, session=session
        )
    first = dataset[0]
    np.testing.assert_array_equal(first.x[0, 0], np.array([1.0, 2.0], dtype=np.float32))
    assert first.y[0, 0] == 3.0
    assert first.y[0, 1] == 1.0
    # The events score 0.6; the snapshot column of the same name is evidence grounding.
    assert first.x[0, 1, 0] == pytest.approx(0.6)
    engine.dispose()


def test_live_dataset_fails_closed_when_history_is_insufficient():
    now = datetime(2026, 1, 3, 0, tzinfo=timezone.utc)
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE canonical_events (id TEXT PRIMARY KEY, district_code TEXT, "
            "district_name TEXT, first_detected_at DATETIME, sentiment_label TEXT, sentiment_score FLOAT)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE fact_check_tickets (id TEXT PRIMARY KEY, canonical_event_id TEXT, "
            "event_timestamp DATETIME, is_rumor BOOLEAN, refuted_at DATETIME)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE pillar_score_snapshots (district_id INTEGER, district_name TEXT, "
            "window_start DATETIME, window_end DATETIME, sentiment_score FLOAT)"
        )
    with Session(engine) as session:
        with pytest.raises(ValueError, match="Insufficient observed temporal history"):
            EurekaTemporalDatasetBuilder(periods=2).build_dataset_from_postgres(
                num_snapshots=3, now=now, session=session
            )
    engine.dispose()
