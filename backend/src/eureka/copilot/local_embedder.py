"""Local ONNX multilingual-e5-base embedder for zero-API Qdrant evidence indexing."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from eureka.processor.onnx_runtime import (
    create_cpu_session,
    load_hf_tokenizer,
    read_model_manifest,
    resolve_intra_op_threads,
)

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDINGS_MODEL_DIR = "/models/embeddings"
DEFAULT_EMBEDDING_DIMENSION = 768
DEFAULT_MAX_LENGTH = 512
# ONNX Runtime keeps its largest buffer, and 100 long texts at once held about 7 GB per worker process.
EMBED_BATCH_SIZE = 8


def format_e5_inputs(texts: Sequence[str], input_type: str = "passage") -> List[str]:
    """Prefix texts with E5 'query: ' or 'passage: ' instructions without double-prefixing."""
    mode = input_type.strip().lower()
    if mode not in {"query", "passage"}:
        raise ValueError(f"Unsupported E5 input_type: {input_type!r}")
    prefix = f"{mode}: "
    formatted: List[str] = []
    for raw in texts:
        cleaned = str(raw or "").strip()
        lowered = cleaned.lower()
        if lowered.startswith("query: ") or lowered.startswith("passage: "):
            formatted.append(cleaned)
        else:
            formatted.append(f"{prefix}{cleaned}")
    return formatted


def mean_pool_and_normalize(
    token_embeddings: np.ndarray,
    attention_mask: np.ndarray,
) -> np.ndarray:
    """Apply attention-masked mean pooling and L2 normalization across token embeddings."""
    embeddings = np.asarray(token_embeddings, dtype=np.float32)
    mask = np.asarray(attention_mask, dtype=np.float32)
    if embeddings.ndim != 3:
        raise ValueError(
            f"Expected 3D token embeddings (batch, seq_len, dim), got shape {embeddings.shape}"
        )
    expanded_mask = np.broadcast_to(mask[..., np.newaxis], embeddings.shape)
    summed = np.sum(embeddings * expanded_mask, axis=1)
    counts = np.clip(np.sum(expanded_mask, axis=1), a_min=1e-9, a_max=None)
    pooled = summed / counts
    norms = np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), a_min=1e-12, a_max=None)
    return pooled / norms


class LocalOnnxEmbedder:
    """CPU ONNX Runtime embedder for intfloat/multilingual-e5-base (768-dim)."""

    _instance_lock = threading.Lock()
    _instance: Optional["LocalOnnxEmbedder"] = None

    def __init__(
        self,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
        max_length: int = DEFAULT_MAX_LENGTH,
    ) -> None:
        self.model_dir = Path(
            model_dir or os.getenv("EMBEDDINGS_MODEL_DIR", DEFAULT_EMBEDDINGS_MODEL_DIR)
        )
        self.intra_op_num_threads = resolve_intra_op_threads(intra_op_num_threads)
        self.max_length = max(16, int(max_length))
        self._load_lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None
        self.dimension: int = DEFAULT_EMBEDDING_DIMENSION
        self.model_name: str = "intfloat/multilingual-e5-base"

    @classmethod
    def get_instance(
        cls,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
    ) -> "LocalOnnxEmbedder":
        """Return the loaded embedder. Another folder replaces it; a thread count gets its own copy."""
        if intra_op_num_threads is not None:
            return cls(model_dir=model_dir, intra_op_num_threads=intra_op_num_threads)
        with cls._instance_lock:
            if cls._instance is None or (model_dir and cls._instance.model_dir != Path(model_dir)):
                cls._instance = cls(model_dir=model_dir)
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset cached embedder singleton (for isolated unit tests)."""
        with cls._instance_lock:
            cls._instance = None

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        with self._load_lock:
            if self._session is not None and self._tokenizer is not None:
                return
            if not self.model_dir.exists() or not self.model_dir.is_dir():
                raise FileNotFoundError(
                    f"Embeddings ONNX model directory does not exist: {self.model_dir}"
                )
            manifest = read_model_manifest(self.model_dir)
            model_path = self.model_dir / manifest.get("model_file", "model.onnx")
            tokenizer_path = self.model_dir / manifest.get("tokenizer_file", "tokenizer.json")
            tokenizer = load_hf_tokenizer(
                tokenizer_path,
                max_length=self.max_length,
                pad_id=1,
                pad_token="<pad>",
            )
            if hasattr(tokenizer, "enable_truncation"):
                tokenizer.enable_truncation(max_length=self.max_length)
            if hasattr(tokenizer, "enable_padding"):
                tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
            session = create_cpu_session(
                model_path,
                intra_op_num_threads=self.intra_op_num_threads,
            )
            self.dimension = int(manifest.get("dimension", DEFAULT_EMBEDDING_DIMENSION))
            self.model_name = str(manifest.get("model_id", "intfloat/multilingual-e5-base"))
            self._tokenizer = tokenizer
            self._session = session

    def embed_many(
        self,
        texts: Sequence[str],
        input_type: str = "passage",
    ) -> List[List[float]]:
        """Encode and L2-normalize passages or queries to fixed-dimension float vectors."""
        text_list = list(texts)
        if not text_list:
            return []
        self._ensure_loaded()

        formatted = format_e5_inputs(text_list, input_type=input_type)
        vectors: List[List[float]] = []
        for start in range(0, len(formatted), EMBED_BATCH_SIZE):
            vectors.extend(self._embed_batch(formatted[start:start + EMBED_BATCH_SIZE]))
        return vectors

    def _embed_batch(self, formatted: List[str]) -> List[List[float]]:
        encoded = self._tokenizer.encode_batch(formatted)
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

        outputs = self._session.run(None, feed)
        first_out = np.asarray(outputs[0], dtype=np.float32)
        if first_out.ndim == 3:
            vectors = mean_pool_and_normalize(first_out, attention_mask)
        elif first_out.ndim == 2:
            norms = np.clip(np.linalg.norm(first_out, axis=1, keepdims=True), a_min=1e-12, a_max=None)
            vectors = first_out / norms
        else:
            raise ValueError(f"Unexpected embedder output tensor shape: {first_out.shape}")

        if vectors.shape[1] != self.dimension:
            raise ValueError(
                f"Expected {self.dimension}-dim embeddings, got {vectors.shape[1]}-dim output."
            )
        return vectors.tolist()

    def embed_passages(self, texts: Sequence[str]) -> List[List[float]]:
        return self.embed_many(texts, input_type="passage")

    def embed_query(self, query: str) -> List[float]:
        return self.embed_many([query], input_type="query")[0]
