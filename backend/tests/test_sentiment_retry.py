"""A failed inference must be retried, not recorded as a finished task."""

import pytest
from celery.exceptions import Retry
from sqlalchemy import select

from eureka.models.orm import CanonicalEvent
from eureka.processor import muril_tasks
from pipeline_db import PipelineDb, canonical_event


def test_inference_failure_is_retried(monkeypatch):
    db = PipelineDb()
    event = db.add(canonical_event())
    failure = RuntimeError("onnxruntime crashed")

    class Engine:
        def analyze(self, *_, **__):
            raise failure

    monkeypatch.setenv("MURIL_ONNX_ENABLED", "true")
    monkeypatch.setattr(muril_tasks, "sync_db_context", db.context)
    monkeypatch.setattr(muril_tasks.OnnxMurilSentimentEngine, "get_instance", lambda: Engine())
    task = muril_tasks.process_muril_sentiment_task
    causes = []
    monkeypatch.setattr(task, "retry", lambda exc=None, **_: causes.append(exc) or Retry(exc=exc))

    with pytest.raises(Retry):
        task.run(str(event.id))

    assert causes == [failure]
    assert task.max_retries == 2
    assert db.all(select(CanonicalEvent))[0].sentiment_label is None


def test_the_headline_decides_the_tone(monkeypatch):
    db = PipelineDb()
    event = db.add(canonical_event())
    read = []

    class Engine:
        def analyze(self, text, **_):
            read.append(text)
            raise FileNotFoundError("stop here")

    monkeypatch.setenv("MURIL_ONNX_ENABLED", "true")
    monkeypatch.setattr(muril_tasks, "sync_db_context", db.context)
    monkeypatch.setattr(muril_tasks.OnnxMurilSentimentEngine, "get_instance", lambda: Engine())
    muril_tasks.process_muril_sentiment_task.run(str(event.id))

    assert read == [event.title] != [event.summary]
