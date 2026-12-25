"""A raw event must survive a failed, repeated or never-delivered binding task."""

from datetime import datetime, timedelta, timezone

import pytest
from celery.exceptions import Retry
from sqlalchemy import select

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.models.orm import BindingDecision, CanonicalEvent, NormalizedRecord, OutboxEvent
from eureka.processor.muril_tasks import process_muril_sentiment_task
from eureka.tasks import irf_tasks
from pipeline_db import PipelineDb, normalized_record, raw_event

bind = irf_tasks.normalize_and_bind_task


@pytest.fixture
def db(monkeypatch):
    database = PipelineDb()
    monkeypatch.setattr(irf_tasks, "sync_db_context", database.context)
    return database


@pytest.fixture
def sentiment(monkeypatch):
    sent = []
    monkeypatch.setattr(process_muril_sentiment_task, "delay", sent.append)
    return sent


def test_redelivery_resumes_instead_of_failing(db, sentiment):
    raw = db.add(raw_event())

    first = bind.run(str(raw.id))
    again = bind.run(str(raw.id))

    assert again["canonical_id"] == first["canonical_id"]
    assert sentiment == [first["canonical_id"]] * 2
    for model in (NormalizedRecord, CanonicalEvent, BindingDecision):
        assert len(db.all(select(model))) == 1


def test_redelivery_does_not_repeat_finished_sentiment(db, sentiment):
    raw = db.add(raw_event())
    bind.run(str(raw.id))
    with db.context() as session:
        session.execute(select(CanonicalEvent)).scalar_one().sentiment_label = "neutral"

    bind.run(str(raw.id))

    assert len(sentiment) == 1


def test_failure_after_binding_leaves_nothing_half_written(db, sentiment, monkeypatch):
    raw = db.add(raw_event())
    real_outbox = irf_tasks.OutboxEvent

    def broken(**_):
        raise RuntimeError("worker lost")

    monkeypatch.setattr(irf_tasks, "OutboxEvent", broken)
    with pytest.raises(RuntimeError):
        bind.run(str(raw.id))
    assert db.all(select(NormalizedRecord)) == []
    assert db.all(select(CanonicalEvent)) == []

    monkeypatch.setattr(irf_tasks, "OutboxEvent", real_outbox)
    bind.run(str(raw.id))
    assert sorted(row.aggregate_type for row in db.all(select(OutboxEvent))) == ["CanonicalEvent", "Release"]


def test_transient_failure_is_retried(db, monkeypatch):
    raw = db.add(raw_event())
    monkeypatch.setattr(
        irf_tasks.TextNormalizer, "normalize", lambda *_: (_ for _ in ()).throw(ConnectionError("db restart"))
    )
    retried = []

    def retry(exc=None, **_):
        retried.append(exc)
        return Retry(exc=exc)

    monkeypatch.setattr(bind, "retry", retry)
    with pytest.raises(Retry):
        bind.run(str(raw.id))

    assert isinstance(retried[0], ConnectionError)
    assert bind.max_retries == 3


def test_sweeper_redispatches_only_unbound_events_in_the_window(db, monkeypatch):
    now = datetime.now(timezone.utc)
    orphan, bound, fresh, ancient = (
        raw_event(ingested_at=now - age)
        for age in (timedelta(hours=1), timedelta(hours=1), timedelta(0), timedelta(days=30))
    )
    db.add(orphan, bound, fresh, ancient, normalized_record(bound))
    sent = []
    monkeypatch.setattr(bind, "apply_async", lambda args, **options: sent.append((args, options)))

    result = irf_tasks.redispatch_unbound_events_task.run()

    assert [args for args, _ in sent] == [[str(orphan.id)]]
    assert sent[0][1]["expires"] == get_settings().RAW_EVENT_SWEEP_INTERVAL_SECONDS
    assert result == {"status": "success", "redispatched": 1}


def test_sweeper_is_limited_to_one_batch(db, monkeypatch):
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    db.add(*(raw_event(ingested_at=old) for _ in range(5)))
    monkeypatch.setattr(get_settings(), "RAW_EVENT_SWEEP_BATCH_SIZE", 2)
    sent = []
    monkeypatch.setattr(bind, "apply_async", lambda args, **_: sent.append(args))

    irf_tasks.redispatch_unbound_events_task.run()

    assert len(sent) == 2


def test_sweeper_is_scheduled_with_an_expiry():
    entry = celery_app.conf.beat_schedule["redispatch-unbound-raw-events"]
    assert entry["task"] in celery_app.tasks
    assert entry["options"]["queue"] == "irf_binding"
    assert entry["options"]["expires"] == entry["schedule"]
