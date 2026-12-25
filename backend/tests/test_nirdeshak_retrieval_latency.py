"""Bounded ml_inference dispatch when the broker is down or slow."""

import threading
import time
from types import SimpleNamespace

import pytest

from eureka.processor import onnx_reranker

CANDIDATES = [{"text": "पाणी पुरवठा", "score": 0.1}, {"text": "रस्ते", "score": 0.05}]


@pytest.fixture
def remote_reranker(monkeypatch):
    monkeypatch.setattr(onnx_reranker, "_cooldown_until", {})
    monkeypatch.setattr(onnx_reranker, "has_local_onnx_reranker_runtime", lambda *_: False)
    monkeypatch.delenv("RERANKER_ENABLED", raising=False)
    monkeypatch.delenv("RERANKER_CELERY_ENABLED", raising=False)

    def install(apply_async):
        monkeypatch.setattr(
            onnx_reranker.rerank_candidates_local_onnx_task, "apply_async", apply_async
        )

    return install


def test_blocked_publish_is_bounded_and_starts_cooldown(remote_reranker):
    release = threading.Event()
    calls = []

    def blocked_publish(**kwargs):
        calls.append(kwargs)
        release.wait(5)
        raise ConnectionError("broker down")

    remote_reranker(blocked_publish)
    try:
        started = time.perf_counter()
        first = onnx_reranker.rerank_candidates("पाणी", CANDIDATES, timeout_seconds=0.2)
        assert time.perf_counter() - started < 1.0
        second = onnx_reranker.rerank_candidates("पाणी", CANDIDATES, timeout_seconds=0.2)
    finally:
        release.set()

    assert first["reason"] == "celery_fallback:TimeoutError"
    assert second["reason"] == "celery_fallback:MlDispatchCoolingDown"
    assert [row["text"] for row in second["results"]] == [row["text"] for row in CANDIDATES]
    assert len(calls) == 1
    assert calls[0]["expires"] == 0.2
    assert calls[0]["retry"] is False


def test_dispatch_resumes_after_cooldown(remote_reranker, monkeypatch):
    payload = {"scores": [0.1, 0.9], "reranker_used": True, "model": "stub"}
    remote_reranker(lambda **_: SimpleNamespace(get=lambda timeout: payload))
    monkeypatch.setattr(onnx_reranker, "_cooldown_until", {onnx_reranker.rerank_candidates_local_onnx_task.name: time.monotonic() - 1})

    result = onnx_reranker.rerank_candidates("रस्ते", CANDIDATES)

    assert result["reranker_used"] is True
    assert result["results"][0]["text"] == "रस्ते"
