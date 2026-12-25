"""Bounded reranker dispatch, cached Qdrant collection check and concurrent retrieval channels."""

import threading
import time
from types import SimpleNamespace

import pytest

from eureka.copilot import evidence_index, hybrid_retriever
from eureka.copilot.config import CopilotSettings
from eureka.copilot.tools import CopilotPrincipal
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


def test_collection_check_is_cached_until_reindex(monkeypatch):
    gets = []

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, url, **_kwargs):
            gets.append(url)
            body = {"result": {"config": {"params": {"vectors": {"size": 3}}}}}
            return SimpleNamespace(status_code=200, json=lambda: body)

    monkeypatch.setattr(evidence_index, "_collection_checked_at", {})
    monkeypatch.setattr(
        evidence_index, "get_copilot_settings", lambda: CopilotSettings(QDRANT_URL="http://qdrant.local")
    )
    monkeypatch.setattr(evidence_index.httpx, "Client", FakeClient)

    evidence_index._ensure_collection(3)
    evidence_index._ensure_collection(3)
    assert len(gets) == 1
    with pytest.raises(ValueError, match="vector dimension"):
        evidence_index._ensure_collection(4)
    evidence_index._collection_checked_at[("http://qdrant.local/collections/eureka_verified_evidence", 3)] -= 301
    evidence_index._ensure_collection(3)
    assert len(gets) == 3


def test_channels_run_concurrently_with_the_same_scope(monkeypatch):
    all_started = threading.Barrier(3, timeout=5)
    scopes = []

    def channel(result):
        def run(*args, **_kwargs):
            scopes.append(next(arg for arg in args if isinstance(arg, set)))
            all_started.wait()
            return result

        return run

    monkeypatch.setattr(hybrid_retriever, "_retrieve_channel_dense", channel(([], "ok")))
    monkeypatch.setattr(hybrid_retriever, "_retrieve_channel_lexical", channel(([], "ok")))
    monkeypatch.setattr(hybrid_retriever, "_retrieve_channel_graph", channel(([], [], "ok")))
    collector = CopilotPrincipal(username="dc", role="district_collector", district_code="MH-03")

    result = hybrid_retriever.hybrid_retrieve(collector, "पाणी")

    assert result["channel_status"] == {"dense": "ok", "lexical": "ok", "graph": "ok"}
    assert scopes == [{"MH-03"}] * 3
