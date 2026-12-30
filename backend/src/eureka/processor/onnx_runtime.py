"""Shared CPU ONNX Runtime session management and STGNN ONNX inference."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from eureka.core.celery_app import celery_app
from eureka.core.reference_data import DISTRICTS, EXPECTED_DISTRICT_COUNT

logger = logging.getLogger(__name__)

DEFAULT_STGNN_MODEL_DIR = "/models/stgnn"
_SESSION_LOCK = threading.Lock()
_SESSION_CACHE: Dict[Tuple[str, int], Any] = {}


def resolve_intra_op_threads(explicit_threads: Optional[int] = None) -> int:
    """Resolve bounded CPU intra-op thread count from config or environment."""
    if explicit_threads is not None:
        return max(1, int(explicit_threads))
    raw = os.getenv("ONNX_INTRA_OP_THREADS") or os.getenv("OMP_NUM_THREADS") or "4"
    try:
        return max(1, int(raw))
    except ValueError:
        return 4


def create_cpu_session(
    model_path: str | Path,
    intra_op_num_threads: Optional[int] = None,
    use_cache: bool = True,
) -> Any:
    """Create or return a cached CPUExecutionProvider ONNX Runtime InferenceSession."""
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(f"ONNX model artifact missing at {path}")

    threads = resolve_intra_op_threads(intra_op_num_threads)
    cache_key = (str(path.resolve()), threads)
    if use_cache:
        with _SESSION_LOCK:
            cached = _SESSION_CACHE.get(cache_key)
            if cached is not None:
                return cached

    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError(
            "onnxruntime is required for local ONNX inference. Install onnxruntime in the ML worker image."
        ) from exc

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    session = ort.InferenceSession(
        str(path),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )
    if use_cache:
        with _SESSION_LOCK:
            _SESSION_CACHE[cache_key] = session
    logger.info("Loaded ONNX CPU session from %s (intra_op_num_threads=%d)", path, threads)
    return session


def load_hf_tokenizer(
    tokenizer_path: str | Path,
    max_length: Optional[int] = None,
    pad_id: int = 0,
    pad_token: str = "[PAD]",
) -> Any:
    """Load and configure a HuggingFace tokenizers JSON file (supports 0.x and 1.0+ APIs)."""
    path = Path(tokenizer_path)
    if not path.is_file():
        raise FileNotFoundError(f"Tokenizer artifact missing at {path}")
    try:
        import tokenizers
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise RuntimeError(
            "tokenizers package is required for local ONNX tokenization."
        ) from exc

    tok = Tokenizer.from_file(str(path))
    if hasattr(tok, "enable_truncation"):
        if max_length is not None:
            tok.enable_truncation(max_length=max_length)
        if hasattr(tok, "enable_padding"):
            tok.enable_padding(pad_id=pad_id, pad_token=pad_token)
        return tok

    # tokenizers >= 1.0.0 uses declarative Truncation/Padding + compile()
    if hasattr(tok, "compile"):
        trunc_cls = getattr(tokenizers, "Truncation", None)
        pad_cls = getattr(tokenizers, "Padding", None)
        if max_length is not None and trunc_cls is not None:
            tok.truncation = trunc_cls(max_length=max_length)
        if pad_cls is not None:
            tok.padding = pad_cls(pad_id=pad_id, pad_token=pad_token)
        return tok.compile()
    return tok


def read_model_manifest(model_dir: str | Path) -> Dict[str, Any]:
    """Read optional manifest.json metadata alongside an ONNX model bundle."""
    manifest_path = Path(model_dir) / "manifest.json"
    if not manifest_path.is_file():
        return {}
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def clear_session_cache() -> None:
    """Clear cached ONNX Runtime sessions (intended for isolated unit tests)."""
    with _SESSION_LOCK:
        _SESSION_CACHE.clear()


class OnnxStgnnInferenceEngine:
    """CPU ONNX Runtime inference engine for the 36-district A3TGCN rumor forecaster."""

    _instance_lock = threading.Lock()
    _instance: Optional["OnnxStgnnInferenceEngine"] = None

    def __init__(
        self,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
    ) -> None:
        resolved_dir = Path(model_dir or os.getenv("STGNN_MODEL_DIR", DEFAULT_STGNN_MODEL_DIR))
        self.model_dir = resolved_dir
        self.intra_op_num_threads = resolve_intra_op_threads(intra_op_num_threads)
        self._session: Any = None
        self._manifest: Dict[str, Any] = {}
        self._load_lock = threading.Lock()

    @classmethod
    def get_instance(
        cls,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
    ) -> "OnnxStgnnInferenceEngine":
        if model_dir is not None or intra_op_num_threads is not None:
            return cls(model_dir=model_dir, intra_op_num_threads=intra_op_num_threads)
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def _ensure_loaded(self) -> None:
        if self._session is not None:
            return
        with self._load_lock:
            if self._session is not None:
                return
            self._manifest = read_model_manifest(self.model_dir)
            model_file = self._manifest.get("model_file", "stgnn_model.onnx")
            model_path = self.model_dir / model_file
            self._session = create_cpu_session(
                model_path,
                intra_op_num_threads=self.intra_op_num_threads,
            )

    def infer(
        self,
        node_features: np.ndarray,
        edge_index: np.ndarray,
        edge_weight: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """Run STGNN forward pass via ONNX Runtime without PyTorch installed."""
        self._ensure_loaded()
        x = np.asarray(node_features, dtype=np.float32)
        if x.ndim == 4 and x.shape[0] == 1:
            x = x[0]
        if x.shape[0] != EXPECTED_DISTRICT_COUNT:
            raise ValueError(
                f"Expected {EXPECTED_DISTRICT_COUNT} district nodes, got shape {x.shape}."
            )
        ei = np.asarray(edge_index, dtype=np.int64)
        inputs: Dict[str, np.ndarray] = {}
        input_names = [inp.name for inp in self._session.get_inputs()]
        if "x" in input_names:
            inputs["x"] = x
        elif input_names:
            inputs[input_names[0]] = x
        if "edge_index" in input_names:
            inputs["edge_index"] = ei
        elif len(input_names) > 1:
            inputs[input_names[1]] = ei
        if "edge_weight" in input_names:
            ew = (
                np.asarray(edge_weight, dtype=np.float32)
                if edge_weight is not None
                else np.ones(ei.shape[1], dtype=np.float32)
            )
            inputs["edge_weight"] = ew

        outputs = self._session.run(None, inputs)
        preds = np.asarray(outputs[0], dtype=np.float32)
        attention = (
            np.asarray(outputs[1], dtype=np.float32).tolist()
            if len(outputs) > 1
            else [round(1.0 / x.shape[-1], 4)] * x.shape[-1]
        )

        norm_vol = np.clip(preds[:, 0] / 300.0, 0.0, 1.0)
        norm_rumors = np.clip(preds[:, 1] / 15.0, 0.0, 1.0)
        risk_scores = np.clip(0.4 * norm_vol + 0.6 * norm_rumors, 0.0, 1.0)

        district_risks: List[Dict[str, Any]] = []
        for idx, (code, _div, name_en, *_rest) in enumerate(DISTRICTS):
            district_risks.append(
                {
                    "district_code": code,
                    "district_name": name_en,
                    "risk_score": round(float(risk_scores[idx]), 4),
                    "forecasted_volume_6h": max(0.0, round(float(preds[idx, 0]), 1)),
                    "forecasted_rumors_6h": max(0.0, round(float(preds[idx, 1]), 1)),
                }
            )
        return {
            "status": "success",
            "model": self._manifest.get("model", "stgnn-a3tgcn-onnx"),
            "provenance": "local_onnx",
            "attention_weights": [round(float(w), 4) for w in attention],
            "district_risk_matrix": district_risks,
        }


@celery_app.task(name="eureka.processor.onnx_runtime.infer_stgnn_onnx_task")
def infer_stgnn_onnx_task(
    node_features: List[Any],
    edge_index: List[List[int]],
    edge_weight: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """Celery task executing CPU ONNX STGNN inference without PyTorch."""
    engine = OnnxStgnnInferenceEngine.get_instance()
    return engine.infer(
        node_features=np.asarray(node_features, dtype=np.float32),
        edge_index=np.asarray(edge_index, dtype=np.int64),
        edge_weight=np.asarray(edge_weight, dtype=np.float32) if edge_weight is not None else None,
    )
