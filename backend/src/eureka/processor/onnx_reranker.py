"""CPU ONNX cross-encoder reranker for Project EUREKA Hybrid RAG.

Supports lazy-loaded local ONNX cross-encoder models (e.g. BAAI/bge-reranker-v2-m3
or multilingual MiniLM/XLM-R cross-encoders) via CPUExecutionProvider, with a
Celery task routed to the ``ml_inference`` queue and automatic graceful fallback
to Reciprocal Rank Fusion (RRF) scores when the model bundle or ``onnxruntime``
is unavailable or exceeds the bounded inference timeout.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import threading
import time
from collections import defaultdict
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import redis
from celery.exceptions import TimeoutError as CeleryTimeout
from redis.backoff import NoBackoff
from redis.retry import Retry

from eureka.core.celery_app import celery_app
from eureka.processor.onnx_runtime import (
    create_cpu_session,
    load_hf_tokenizer,
    read_model_manifest,
    resolve_intra_op_threads,
)

logger = logging.getLogger(__name__)

DEFAULT_RERANKER_MODEL_DIR = "/models/reranker"
DEFAULT_RERANKER_MAX_LENGTH = 512
DEFAULT_RERANKER_TIMEOUT_SECONDS = 2.5
MAX_RERANKER_TIMEOUT_SECONDS = 2.5
ML_DISPATCH_COOLDOWN_SECONDS = 30.0
ML_DISPATCH_MAX_TIMEOUTS = 3
ML_DISPATCH_SLOTS = 8
ML_DISPATCH_SOCKET_SECONDS = 1.0

_ORIGINAL_CREATE_CPU_SESSION = create_cpu_session
_ORIGINAL_LOAD_HF_TOKENIZER = load_hf_tokenizer


def _sigmoid(x: np.ndarray) -> np.ndarray:
    arr = np.clip(np.asarray(x, dtype=np.float64), -50.0, 50.0)
    return 1.0 / (1.0 + np.exp(-arr))


def _softmax(logits: np.ndarray) -> np.ndarray:
    arr = np.asarray(logits, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    shifted = arr - np.max(arr, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


def has_local_onnx_reranker_runtime(model_dir: Optional[str | Path] = None) -> bool:
    """Return True when ONNX reranker artifacts and runtime (or test doubles) are available."""
    resolved_dir = Path(model_dir or os.getenv("RERANKER_MODEL_DIR", DEFAULT_RERANKER_MODEL_DIR))
    if not resolved_dir.is_dir():
        return False

    manifest_path = resolved_dir / "manifest.json"
    model_file = "model.onnx"
    tokenizer_file = "tokenizer.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            model_file = str(manifest.get("model_file") or model_file)
            tokenizer_file = str(manifest.get("tokenizer_file") or tokenizer_file)
        except Exception:
            return False

    if not (resolved_dir / model_file).is_file() or not (resolved_dir / tokenizer_file).is_file():
        return False

    has_patched_loaders = (
        create_cpu_session is not _ORIGINAL_CREATE_CPU_SESSION
        and load_hf_tokenizer is not _ORIGINAL_LOAD_HF_TOKENIZER
    )
    if has_patched_loaders:
        return True

    return (
        importlib.util.find_spec("onnxruntime") is not None
        and importlib.util.find_spec("tokenizers") is not None
    )


class OnnxRerankerEngine:
    """Lazy-loaded CPU ONNX cross-encoder engine for (query, passage) reranking."""

    _instance_lock = threading.Lock()
    _instance: Optional["OnnxRerankerEngine"] = None

    def __init__(
        self,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
        max_length: int = DEFAULT_RERANKER_MAX_LENGTH,
    ) -> None:
        self.model_dir = Path(
            model_dir or os.getenv("RERANKER_MODEL_DIR", DEFAULT_RERANKER_MODEL_DIR)
        )
        self.intra_op_num_threads = resolve_intra_op_threads(intra_op_num_threads)
        self.max_length = max(32, int(max_length))
        self._load_lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None
        self._model_name: str = "bge-reranker-v2-m3-onnx"

    @classmethod
    def get_instance(
        cls,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
    ) -> "OnnxRerankerEngine":
        """Return cached default singleton or a dedicated instance when custom args are given."""
        if model_dir is not None or intra_op_num_threads is not None:
            return cls(model_dir=model_dir, intra_op_num_threads=intra_op_num_threads)
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset cached singleton (intended for isolated unit tests)."""
        with cls._instance_lock:
            cls._instance = None

    def _resolve_artifacts(self) -> Tuple[Path, Path, Dict[str, Any]]:
        if not self.model_dir.exists() or not self.model_dir.is_dir():
            raise FileNotFoundError(
                f"Reranker ONNX model directory does not exist: {self.model_dir}"
            )
        manifest = read_model_manifest(self.model_dir)
        model_file = str(manifest.get("model_file") or "model.onnx")
        tokenizer_file = str(manifest.get("tokenizer_file") or "tokenizer.json")
        model_path = self.model_dir / model_file
        tokenizer_path = self.model_dir / tokenizer_file
        if not model_path.is_file():
            raise FileNotFoundError(f"Reranker ONNX weights missing at {model_path}")
        if not tokenizer_path.is_file():
            raise FileNotFoundError(f"Reranker tokenizer.json missing at {tokenizer_path}")
        return model_path, tokenizer_path, manifest

    def _load_padding_config(self, manifest: Dict[str, Any]) -> Tuple[int, str]:
        if "pad_id" in manifest and "pad_token" in manifest:
            return int(manifest["pad_id"]), str(manifest["pad_token"])
        tok_cfg = self.model_dir / "tokenizer_config.json"
        if tok_cfg.is_file():
            try:
                cfg = json.loads(tok_cfg.read_text(encoding="utf-8"))
                pad_tok = cfg.get("pad_token")
                if isinstance(pad_tok, dict):
                    pad_tok = pad_tok.get("content")
                if pad_tok == "<pad>":
                    return 1, "<pad>"
                if pad_tok == "[PAD]":
                    return 0, "[PAD]"
            except Exception:
                pass
        hint = f"{manifest.get('model_id', '')} {manifest.get('model', '')}".lower()
        if any(tag in hint for tag in ("xlm", "roberta", "bge-reranker-v2-m3", "mmarco", "mminilmv2")):
            return 1, "<pad>"
        return 0, "[PAD]"

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        with self._load_lock:
            if self._session is not None and self._tokenizer is not None:
                return
            model_path, tokenizer_path, manifest = self._resolve_artifacts()
            pad_id, pad_token = self._load_padding_config(manifest)
            tokenizer = load_hf_tokenizer(
                tokenizer_path,
                max_length=self.max_length,
                pad_id=pad_id,
                pad_token=pad_token,
            )
            if hasattr(tokenizer, "enable_truncation"):
                tokenizer.enable_truncation(max_length=self.max_length)
            if hasattr(tokenizer, "enable_padding"):
                tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_token)
            session = create_cpu_session(
                model_path,
                intra_op_num_threads=self.intra_op_num_threads,
            )
            self._model_name = str(
                manifest.get("model") or manifest.get("model_id") or "bge-reranker-v2-m3-onnx"
            )
            self._tokenizer = tokenizer
            self._session = session

    def _encode_pairs(self, query: str, documents: Sequence[str]) -> Dict[str, np.ndarray]:
        pairs: List[Tuple[str, str]] = [(str(query or ""), str(doc or "")) for doc in documents]
        encoded = self._tokenizer.encode_batch(pairs)
        input_ids = np.asarray([item.ids for item in encoded], dtype=np.int64)
        attention_mask = np.asarray([item.attention_mask for item in encoded], dtype=np.int64)
        feed: Dict[str, np.ndarray] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        input_names = {inp.name for inp in self._session.get_inputs()}
        if "token_type_ids" in input_names:
            type_ids = [
                getattr(item, "type_ids", None) or [0] * len(item.ids)
                for item in encoded
            ]
            feed["token_type_ids"] = np.asarray(type_ids, dtype=np.int64)
        return feed

    def score_pairs(self, query: str, documents: Sequence[str]) -> List[float]:
        """Compute cross-encoder relevance scores in [0.0, 1.0] for (query, doc) pairs."""
        doc_list = [str(d or "") for d in documents]
        if not doc_list:
            return []
        self._ensure_loaded()
        feed = self._encode_pairs(query, doc_list)
        outputs = self._session.run(None, feed)
        logits = np.asarray(outputs[0], dtype=np.float64)

        if logits.ndim == 1:
            probs = _sigmoid(logits)
        elif logits.ndim == 2 and logits.shape[1] == 1:
            probs = _sigmoid(logits[:, 0])
        elif logits.ndim == 2 and logits.shape[1] >= 2:
            probs = _softmax(logits)[:, -1]
        else:
            raise ValueError(f"Unexpected reranker output shape: {logits.shape}")
        return [round(float(p), 6) for p in probs.tolist()]

    def rerank(
        self,
        query: str,
        candidates: Sequence[Dict[str, Any]],
        *,
        text_key: str = "text",
        top_k: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Score and re-order candidate dicts using the local ONNX cross-encoder."""
        if not candidates:
            return {
                "results": [],
                "reranker_used": False,
                "provenance": "rrf_fallback",
                "model": None,
                "reason": "empty_candidates",
            }
        docs = [
            str(
                item.get(text_key)
                or item.get("snippet")
                or item.get("title")
                or ""
            )
            for item in candidates
        ]
        scores = self.score_pairs(query, docs)
        reranked: List[Dict[str, Any]] = []
        for item, score in zip(candidates, scores):
            copy = dict(item)
            if "rrf_score" not in copy:
                copy["rrf_score"] = float(copy.get("score", 0.0) or 0.0)
            copy["rerank_score"] = float(score)
            copy["score"] = float(score)
            reranked.append(copy)

        reranked.sort(
            key=lambda row: (
                float(row.get("rerank_score") or 0.0),
                float(row.get("rrf_score") or 0.0),
            ),
            reverse=True,
        )
        if top_k is not None:
            reranked = reranked[: max(1, int(top_k))]
        return {
            "results": reranked,
            "reranker_used": True,
            "provenance": "local_onnx",
            "model": self._model_name,
        }


def _rrf_fallback(
    candidates: Sequence[Dict[str, Any]],
    *,
    top_k: Optional[int] = None,
    reason: str = "reranker_unavailable",
) -> Dict[str, Any]:
    """Return candidates ordered by their RRF combined score without failing."""
    ordered: List[Dict[str, Any]] = []
    for item in candidates:
        copy = dict(item)
        rrf_val = float(copy.get("rrf_score", copy.get("score", 0.0)) or 0.0)
        copy["rrf_score"] = round(rrf_val, 6)
        copy["rerank_score"] = None
        copy["score"] = round(rrf_val, 6)
        ordered.append(copy)
    ordered.sort(key=lambda row: float(row.get("rrf_score") or 0.0), reverse=True)
    if top_k is not None:
        ordered = ordered[: max(1, int(top_k))]
    return {
        "results": ordered,
        "reranker_used": False,
        "provenance": "rrf_fallback",
        "model": None,
        "reason": reason,
    }


def _apply_scores_to_candidates(
    candidates: Sequence[Dict[str, Any]],
    scores: Sequence[float],
    *,
    model_name: Optional[str],
    top_k: Optional[int],
) -> Dict[str, Any]:
    reranked: List[Dict[str, Any]] = []
    for item, score in zip(candidates, scores):
        copy = dict(item)
        if "rrf_score" not in copy:
            copy["rrf_score"] = float(copy.get("score", 0.0) or 0.0)
        copy["rerank_score"] = round(float(score), 6)
        copy["score"] = round(float(score), 6)
        reranked.append(copy)
    reranked.sort(
        key=lambda row: (
            float(row.get("rerank_score") or 0.0),
            float(row.get("rrf_score") or 0.0),
        ),
        reverse=True,
    )
    if top_k is not None:
        reranked = reranked[: max(1, int(top_k))]
    return {
        "results": reranked,
        "reranker_used": True,
        "provenance": "local_onnx",
        "model": model_name,
    }


@celery_app.task(name="eureka.processor.onnx_reranker.rerank_candidates_local_onnx_task")
def rerank_candidates_local_onnx_task(
    query: str,
    documents: List[str],
    model_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Celery task executing CPU ONNX cross-encoder scoring on the ``ml_inference`` queue.

    Gracefully returns ``reranker_used=False`` / ``provenance='rrf_fallback'`` when
    the reranker model bundle or ``onnxruntime`` is not provisioned on the worker.
    """
    if not documents:
        return {
            "scores": [],
            "reranker_used": False,
            "provenance": "rrf_fallback",
            "model": None,
            "reason": "empty_documents",
        }
    if not has_local_onnx_reranker_runtime(model_dir):
        return {
            "scores": [],
            "reranker_used": False,
            "provenance": "rrf_fallback",
            "model": None,
            "reason": "reranker_model_or_runtime_missing",
        }
    try:
        engine = OnnxRerankerEngine.get_instance(model_dir=model_dir)
        scores = engine.score_pairs(query, documents)
        return {
            "scores": [float(s) for s in scores],
            "reranker_used": True,
            "provenance": "local_onnx",
            "model": engine._model_name,
        }
    except Exception as exc:
        logger.warning("Local ONNX reranker task falling back to RRF: %s", exc)
        return {
            "scores": [],
            "reranker_used": False,
            "provenance": "rrf_fallback",
            "model": None,
            "reason": f"reranker_error:{type(exc).__name__}",
        }


class MlDispatchCoolingDown(RuntimeError):
    """The queue was unreachable or unresponsive moments ago, so it is not tried again yet."""


class MlDispatchBusy(RuntimeError):
    """Every dispatch slot of this task is in use."""


@dataclass
class _DispatchLane:
    """Per-task state, so a stuck task cannot starve or cool down another one."""

    slots: threading.BoundedSemaphore = field(
        default_factory=lambda: threading.BoundedSemaphore(ML_DISPATCH_SLOTS)
    )
    timeouts: int = 0
    last_timeout: float = 0.0
    cooldown_until: float = 0.0


_dispatch_lanes: Dict[str, _DispatchLane] = defaultdict(_DispatchLane)


def _require_redis() -> None:
    """Fail within a second when Redis is down; Celery itself retries for about a minute."""
    for url in {celery_app.conf.broker_url, celery_app.conf.result_backend}:
        if not str(url).startswith("redis"):
            continue
        with redis.Redis.from_url(
            url,
            socket_timeout=ML_DISPATCH_SOCKET_SECONDS,
            socket_connect_timeout=ML_DISPATCH_SOCKET_SECONDS,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            client.ping()


def _publish(task: Any, timeout: float, options: Dict[str, Any]) -> Any:
    if not celery_app.conf.task_always_eager:
        _require_redis()
    with celery_app.connection_for_write(
        transport_options={
            **celery_app.conf.broker_transport_options,
            "socket_timeout": ML_DISPATCH_SOCKET_SECONDS,
            "socket_connect_timeout": ML_DISPATCH_SOCKET_SECONDS,
            "max_retries": 0,
        }
    ) as connection:
        return task.apply_async(
            queue="ml_inference", expires=timeout, retry=False, connection=connection, **options
        )


def dispatch_ml_task(task: Any, timeout: float, **options: Any) -> Any:
    """Publish to ``ml_inference`` and wait, bounding both steps together by ``timeout``.

    A failed publish, or ``ML_DISPATCH_MAX_TIMEOUTS`` worker timeouts in a row, skips the
    task for ``ML_DISPATCH_COOLDOWN_SECONDS``. An exception raised by the task does not.
    """
    lane = _dispatch_lanes[task.name]
    if time.monotonic() < lane.cooldown_until:
        raise MlDispatchCoolingDown(task.name)
    if not lane.slots.acquire(blocking=False):
        raise MlDispatchBusy(task.name)

    started = time.perf_counter()
    published: Future = Future()
    outcome: Future = Future()

    def run() -> None:
        try:
            async_res = _publish(task, timeout, options)
            published.set_result(True)
            outcome.set_result(async_res.get(timeout=timeout))
        except BaseException as exc:
            outcome.set_exception(exc)
        finally:
            lane.slots.release()

    threading.Thread(target=run, name=f"ml-dispatch-{task.name}", daemon=True).start()
    try:
        result = outcome.result(timeout=timeout)
    except Exception as exc:
        timed_out = isinstance(exc, CeleryTimeout) or not outcome.done()
        # Requests that were already waiting during the last timeout are the same incident.
        if not timed_out:
            lane.timeouts = 0
        elif started >= lane.last_timeout:
            lane.timeouts += 1
            lane.last_timeout = time.perf_counter()
        if not published.done() or lane.timeouts >= ML_DISPATCH_MAX_TIMEOUTS:
            lane.timeouts = 0
            lane.cooldown_until = time.monotonic() + ML_DISPATCH_COOLDOWN_SECONDS
        raise
    lane.timeouts = 0
    return result


def rerank_candidates(
    query: str,
    candidates: Sequence[Dict[str, Any]],
    *,
    text_key: str = "text",
    top_k: Optional[int] = None,
    model_dir: Optional[str] = None,
    timeout_seconds: float = DEFAULT_RERANKER_TIMEOUT_SECONDS,
    use_celery: bool = True,
) -> Dict[str, Any]:
    """Rerank RRF-fused candidates via local ONNX or ``ml_inference`` Celery queue.

    Always enforces a bounded wait timeout (``<= 2.5s``) and falls back cleanly
    to RRF scores (``reranker_used=False``, ``provenance='rrf_fallback'``) if the
    reranker artifact, ``onnxruntime``, or ``ml_inference`` worker is unavailable.
    """
    if not candidates:
        return _rrf_fallback(candidates, top_k=top_k, reason="empty_candidates")
    if not str(query or "").strip():
        return _rrf_fallback(candidates, top_k=top_k, reason="empty_query")

    enabled_flag = os.getenv("RERANKER_ENABLED", "true").strip().lower()
    if enabled_flag in {"0", "false", "no", "off"}:
        return _rrf_fallback(candidates, top_k=top_k, reason="reranker_disabled")

    # 1. Direct in-process ONNX inference when model + runtime (or test doubles) exist
    if has_local_onnx_reranker_runtime(model_dir):
        try:
            engine = OnnxRerankerEngine.get_instance(model_dir=model_dir)
            return engine.rerank(query, candidates, text_key=text_key, top_k=top_k)
        except Exception as exc:
            logger.warning("In-process ONNX reranker failed; falling back to RRF: %s", exc)
            return _rrf_fallback(candidates, top_k=top_k, reason=f"local_error:{type(exc).__name__}")

    # 2. Bounded Celery dispatch to ml_inference worker (eureka_api has no onnxruntime)
    celery_flag = os.getenv("RERANKER_CELERY_ENABLED", "true").strip().lower()
    if not use_celery or celery_flag in {"0", "false", "no", "off"}:
        return _rrf_fallback(candidates, top_k=top_k, reason="reranker_model_or_runtime_missing")

    bounded_timeout = min(max(float(timeout_seconds), 0.1), MAX_RERANKER_TIMEOUT_SECONDS)
    docs = [
        str(item.get(text_key) or item.get("snippet") or item.get("title") or "")
        for item in candidates
    ]
    try:
        payload = dispatch_ml_task(
            rerank_candidates_local_onnx_task,
            bounded_timeout,
            args=[query, docs],
            kwargs={"model_dir": model_dir} if model_dir is not None else {},
        )
        if (
            isinstance(payload, dict)
            and payload.get("reranker_used")
            and isinstance(payload.get("scores"), list)
            and len(payload["scores"]) == len(candidates)
        ):
            return _apply_scores_to_candidates(
                candidates,
                payload["scores"],
                model_name=payload.get("model"),
                top_k=top_k,
            )
        reason = payload.get("reason", "ml_worker_fallback") if isinstance(payload, dict) else "invalid_worker_payload"
        return _rrf_fallback(candidates, top_k=top_k, reason=str(reason))
    except Exception as exc:
        logger.info("ml_inference reranker unavailable or timed out (<=%.1fs); using RRF fallback: %s", bounded_timeout, exc)
        return _rrf_fallback(candidates, top_k=top_k, reason=f"celery_fallback:{type(exc).__name__}")
