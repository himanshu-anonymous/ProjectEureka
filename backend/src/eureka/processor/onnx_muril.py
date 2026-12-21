"""Self-hosted INT8 ONNX MuRIL sentiment inference engine for Marathi, Hindi, and English."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from eureka.processor.guardrails import MlPolicyGuardrail
from eureka.processor.onnx_runtime import (
    create_cpu_session,
    load_hf_tokenizer,
    read_model_manifest,
    resolve_intra_op_threads,
)

logger = logging.getLogger(__name__)

DEFAULT_MURIL_MODEL_DIR = "/models/muril"
DEFAULT_MAX_LENGTH = 256
CANONICAL_LABELS = ("negative", "neutral", "positive")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_MARATHI_CHARS = ("ळ", "ऱ", "ऑ", "ॲ")
_MARATHI_WORDS = {
    "आहे", "आहेत", "नाही", "नाहीत", "झाले", "झाली", "झाला", "करण्यात",
    "शासन", "जिल्ह्यातील", "जिल्हा", "येथील", "मध्ये", "मुळे", "आणि", "सर्व",
}
_HINDI_WORDS = {
    "है", "हैं", "नहीं", "और", "के", "की", "को", "में", "लिए", "गई", "गया", "किसानों",
}


def detect_text_language(text: str) -> str:
    """Detect Marathi ('mr'), Hindi ('hi'), or English ('en') from script and lexicon cues."""
    cleaned = str(text or "").strip()
    if not cleaned or not _DEVANAGARI_RE.search(cleaned):
        return "en"
    if any(ch in cleaned for ch in _MARATHI_CHARS):
        return "mr"
    tokens = set(re.findall(r"[\u0900-\u097F]+", cleaned))
    mr_hits = len(tokens & _MARATHI_WORDS)
    hi_hits = len(tokens & _HINDI_WORDS)
    if mr_hits > hi_hits:
        return "mr"
    if hi_hits > mr_hits:
        return "hi"
    return "mr"


def _softmax(logits: np.ndarray) -> np.ndarray:
    """Compute numerically stable row-wise softmax over class logits."""
    arr = np.asarray(logits, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    shifted = arr - np.max(arr, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


def _normalize_label(raw_label: str) -> str:
    lowered = str(raw_label).strip().lower()
    if lowered in {"pos", "positive", "label_2"}:
        return "positive"
    if lowered in {"neg", "negative", "label_0"}:
        return "negative"
    if lowered in {"neu", "neutral", "label_1"}:
        return "neutral"
    return lowered


class OnnxMurilSentimentEngine:
    """Lazy-loaded CPU ONNX sentiment classifier for Indic governance text."""

    _instance_lock = threading.Lock()
    _instance: Optional["OnnxMurilSentimentEngine"] = None

    def __init__(
        self,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
        max_length: int = DEFAULT_MAX_LENGTH,
    ) -> None:
        self.model_dir = Path(model_dir or os.getenv("MURIL_MODEL_DIR", DEFAULT_MURIL_MODEL_DIR))
        self.intra_op_num_threads = resolve_intra_op_threads(intra_op_num_threads)
        self.max_length = max(16, int(max_length))
        self._load_lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None
        self._id2label: Dict[int, str] = {0: "negative", 1: "neutral", 2: "positive"}
        self._model_name: str = "muril-onnx-int8"
        self._temperature: float = 1.0
        self._guardrail = MlPolicyGuardrail()

    @classmethod
    def get_instance(
        cls,
        model_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
    ) -> "OnnxMurilSentimentEngine":
        """Return cached default singleton or a dedicated instance when custom args are given."""
        if model_dir is not None or intra_op_num_threads is not None:
            return cls(model_dir=model_dir, intra_op_num_threads=intra_op_num_threads)
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset cached singleton (for isolated unit tests)."""
        with cls._instance_lock:
            cls._instance = None

    def _resolve_artifacts(self) -> tuple[Path, Path, Dict[str, Any]]:
        if not self.model_dir.exists() or not self.model_dir.is_dir():
            raise FileNotFoundError(
                f"MuRIL ONNX model directory does not exist: {self.model_dir}"
            )
        manifest = read_model_manifest(self.model_dir)
        model_filename = manifest.get("model_file", "model.onnx")
        tokenizer_filename = manifest.get("tokenizer_file", "tokenizer.json")
        model_path = self.model_dir / model_filename
        tokenizer_path = self.model_dir / tokenizer_filename
        if not model_path.is_file():
            raise FileNotFoundError(f"MuRIL ONNX weights missing at {model_path}")
        if not tokenizer_path.is_file():
            raise FileNotFoundError(f"MuRIL tokenizer.json missing at {tokenizer_path}")
        return model_path, tokenizer_path, manifest

    def _load_label_map(self, manifest: Dict[str, Any]) -> Dict[int, str]:
        raw_map = manifest.get("id2label")
        if not raw_map:
            config_path = self.model_dir / "config.json"
            if config_path.is_file():
                cfg = json.loads(config_path.read_text(encoding="utf-8"))
                raw_map = cfg.get("id2label")
        if isinstance(raw_map, dict) and raw_map:
            return {int(idx): _normalize_label(label) for idx, label in raw_map.items()}
        return {0: "negative", 1: "neutral", 2: "positive"}

    def _load_padding_config(self, manifest: Dict[str, Any]) -> tuple[int, str]:
        if "pad_id" in manifest and "pad_token" in manifest:
            return int(manifest["pad_id"]), str(manifest["pad_token"])
        tok_cfg = self.model_dir / "tokenizer_config.json"
        if tok_cfg.is_file():
            cfg = json.loads(tok_cfg.read_text(encoding="utf-8"))
            pad_tok = cfg.get("pad_token")
            if isinstance(pad_tok, dict):
                pad_tok = pad_tok.get("content")
            if pad_tok == "<pad>":
                return 1, "<pad>"
            if pad_tok == "[PAD]":
                return 0, "[PAD]"
        if "xlm" in str(manifest.get("model_id", "")).lower() or "roberta" in str(manifest.get("model", "")).lower():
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
            self._id2label = self._load_label_map(manifest)
            self._model_name = str(manifest.get("model", "muril-onnx-int8"))
            raw_temp = manifest.get("temperature", 1.0)
            try:
                parsed_temp = float(raw_temp)
            except (TypeError, ValueError):
                parsed_temp = 1.0
            self._temperature = parsed_temp if parsed_temp > 0.0 else 1.0
            self._tokenizer = tokenizer
            self._session = session

    def _encode_batch(self, texts: Sequence[str]) -> Dict[str, np.ndarray]:
        encoded = self._tokenizer.encode_batch(list(texts))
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

    def _format_prediction(self, probs: np.ndarray, lang: str) -> Dict[str, Any]:
        scores: Dict[str, float] = {label: 0.0 for label in CANONICAL_LABELS}
        for idx, prob in enumerate(probs.tolist()):
            label_name = self._id2label.get(idx, f"class_{idx}")
            scores[label_name] = scores.get(label_name, 0.0) + float(prob)

        # Round individual scores cleanly while choosing argmax on raw distribution.
        top_idx = int(np.argmax(probs))
        top_label = self._id2label.get(top_idx, "neutral")
        if top_label not in CANONICAL_LABELS:
            top_label = max(CANONICAL_LABELS, key=lambda key: scores.get(key, 0.0))

        rounded_scores = {k: round(float(v), 4) for k, v in scores.items()}
        polarity = round(float(scores.get("positive", 0.0) - scores.get("negative", 0.0)), 4)
        return self._guardrail.apply(
            {
                "label": top_label,
                "score": round(float(probs[top_idx]), 4),
                "scores": rounded_scores,
                "polarity_score": polarity,
                "model": self._model_name,
                "provenance": "local_onnx",
                "language": lang,
            }
        )

    def analyze_batch(self, texts: Sequence[str], lang: Optional[str] = None) -> List[Dict[str, Any]]:
        """Run batched ONNX sentiment inference across Marathi, Hindi, and English texts."""
        text_list = [str(t or "").strip() for t in texts]
        if not text_list:
            return []
        self._ensure_loaded()

        explicit_lang = lang.strip().lower() if lang and lang.strip().lower() not in {"", "auto"} else None
        resolved_langs = [explicit_lang or detect_text_language(text) for text in text_list]

        results: List[Optional[Dict[str, Any]]] = [None] * len(text_list)
        non_empty_indices = [idx for idx, text in enumerate(text_list) if text]
        for idx, text in enumerate(text_list):
            if not text:
                results[idx] = self._guardrail.apply(
                    {
                        "label": "neutral",
                        "score": 1.0,
                        "scores": {"positive": 0.0, "negative": 0.0, "neutral": 1.0},
                        "polarity_score": 0.0,
                        "model": self._model_name,
                        "provenance": "local_onnx",
                        "language": resolved_langs[idx],
                    }
                )

        if non_empty_indices:
            batch_texts = [text_list[idx] for idx in non_empty_indices]
            feed = self._encode_batch(batch_texts)
            raw_outputs = self._session.run(None, feed)
            logits = np.asarray(raw_outputs[0], dtype=np.float64)
            if self._temperature != 1.0:
                logits = logits / self._temperature
            probs_batch = _softmax(logits)
            for out_pos, orig_idx in enumerate(non_empty_indices):
                results[orig_idx] = self._format_prediction(probs_batch[out_pos], lang=resolved_langs[orig_idx])

        return [item for item in results if item is not None]

    def analyze(self, text: str, lang: Optional[str] = None) -> Dict[str, Any]:
        """Run single-text ONNX sentiment inference."""
        return self.analyze_batch([text], lang=lang)[0]
