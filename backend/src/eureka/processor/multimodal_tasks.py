"""Multimodal ML Worker Tasks (Print OCR + Offline INT8 faster-whisper) on `ml_inference`."""

from __future__ import annotations

import base64
import importlib.util
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.ingestion.district_tagger import extract_district_codes_from_text
from eureka.ingestion.whisper_stt import (
    MAX_AUDIO_CHUNK_BYTES,
    _normalize_whisper_language,
)

logger = logging.getLogger(__name__)

DEFAULT_WHISPER_MODEL_DIR = "/models/whisper"
DEFAULT_OCR_LANGUAGES = "mar+hin+eng"


class WhisperModelNotReadyError(FileNotFoundError):
    """Raised when local offline CTranslate2 Whisper artifacts are missing or invalid."""


def _resolve_whisper_model_dir(model_dir: Optional[str | Path] = None) -> Path:
    if model_dir is not None and str(model_dir).strip():
        return Path(str(model_dir).strip())
    env_dir = os.getenv("WHISPER_MODEL_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    settings_dir = (getattr(get_settings(), "WHISPER_MODEL_DIR", "") or "").strip()
    return Path(settings_dir or DEFAULT_WHISPER_MODEL_DIR)


def _import_whisper_model_cls():
    from faster_whisper import WhisperModel

    return WhisperModel


def check_whisper_offline_ready(model_dir: Optional[str | Path] = None) -> Dict[str, Any]:
    """Verify offline CTranslate2 INT8 Whisper model artifacts and runtime availability."""
    resolved_dir = _resolve_whisper_model_dir(model_dir)
    model_bin = resolved_dir / "model.bin"
    dir_exists = resolved_dir.is_dir()
    model_file_ok = model_bin.is_file() and model_bin.stat().st_size > 0
    package_installed = importlib.util.find_spec("faster_whisper") is not None

    detail = "ok"
    if not dir_exists:
        detail = f"Whisper model directory does not exist: {resolved_dir}"
    elif not model_file_ok:
        detail = f"Whisper model artifact 'model.bin' is missing or empty in {resolved_dir}"
    elif not package_installed:
        detail = "faster-whisper package is not installed in this runtime."

    return {
        "ready": bool(dir_exists and model_file_ok and package_installed),
        "model_dir": str(resolved_dir),
        "model_files_present": bool(dir_exists and model_file_ok),
        "package_installed": package_installed,
        "compute_type": "int8",
        "local_files_only": True,
        "detail": detail,
    }


class OfflineWhisperEngine:
    """Thread-safe offline CPU INT8 faster-whisper engine with zero runtime downloads."""

    _instance: Optional["OfflineWhisperEngine"] = None
    _singleton_lock = threading.Lock()

    def __init__(
        self,
        model_dir: Optional[str | Path] = None,
        *,
        model_size: Optional[str] = None,
        cpu_threads: Optional[int] = None,
    ) -> None:
        settings = get_settings()
        self.model_dir = _resolve_whisper_model_dir(model_dir)
        self.model_size = model_size or settings.WHISPER_MODEL_SIZE or "small"
        self.compute_type = "int8"
        self.local_files_only = True
        self.cpu_threads = max(1, int(cpu_threads or settings.ONNX_INTRA_OP_THREADS or 4))
        self._model = None
        self._init_lock = threading.Lock()

    @classmethod
    def get_instance(cls, model_dir: Optional[str | Path] = None) -> "OfflineWhisperEngine":
        resolved = _resolve_whisper_model_dir(model_dir)
        with cls._singleton_lock:
            if cls._instance is None or cls._instance.model_dir != resolved:
                cls._instance = cls(model_dir=resolved)
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._singleton_lock:
            cls._instance = None

    def _validate_local_model_files(self) -> None:
        if not self.model_dir.is_dir():
            raise WhisperModelNotReadyError(
                f"Offline Whisper model directory missing: {self.model_dir}"
            )
        model_bin = self.model_dir / "model.bin"
        if not model_bin.is_file() or model_bin.stat().st_size <= 0:
            raise WhisperModelNotReadyError(
                f"Offline Whisper CTranslate2 weights 'model.bin' missing or empty in {self.model_dir}"
            )

    def _ensure_model(self):
        self._validate_local_model_files()
        with self._init_lock:
            if self._model is not None:
                return self._model
            try:
                whisper_cls = _import_whisper_model_cls()
            except ImportError as exc:
                raise RuntimeError(
                    "faster-whisper is required for offline Whisper inference. Install it in Dockerfile.ml."
                ) from exc

            self._model = whisper_cls(
                str(self.model_dir),
                device="cpu",
                compute_type="int8",
                cpu_threads=self.cpu_threads,
                local_files_only=True,
            )
            logger.info(
                "Loaded offline Whisper INT8 model from %s (local_files_only=True, cpu_threads=%d)",
                self.model_dir,
                self.cpu_threads,
            )
            return self._model

    def transcribe_file(
        self,
        audio_path: str | Path,
        *,
        stream_id: str = "tv_marathi_live",
        language: Optional[str] = None,
        offset_seconds: float = 0.0,
    ) -> List[Dict[str, Any]]:
        """Transcribe an audio file offline using local INT8 CTranslate2 Whisper weights."""
        path = Path(audio_path)
        if not path.is_file():
            raise FileNotFoundError(f"Audio file not found: {path}")

        model = self._ensure_model()
        raw_segments, info = model.transcribe(
            str(path),
            language=language,
            vad_filter=True,
        )
        detected_global = getattr(info, "language", None)
        chunks: List[Dict[str, Any]] = []
        for seg in raw_segments:
            text = (getattr(seg, "text", "") or "").strip()
            if not text:
                continue
            start_time = round(float(offset_seconds) + float(getattr(seg, "start", 0.0)), 3)
            end_time = round(float(offset_seconds) + float(getattr(seg, "end", start_time)), 3)
            seg_lang = _normalize_whisper_language(language or detected_global, text)
            district_codes = extract_district_codes_from_text(text)
            chunks.append(
                {
                    "stream_id": stream_id,
                    "start_time": start_time,
                    "end_time": end_time,
                    "text": text,
                    "language": seg_lang,
                    "district_codes": district_codes,
                    "primary_district_code": district_codes[0] if district_codes else None,
                    "provider": "faster_whisper",
                    "model": f"{self.model_size}-int8",
                    "compute_type": "int8",
                    "local_files_only": True,
                    "machine_generated": True,
                }
            )
        return chunks

    def transcribe_audio_bytes(
        self,
        audio_bytes: bytes,
        *,
        stream_id: str = "tv_marathi_live",
        suffix: str = ".wav",
        language: Optional[str] = None,
        offset_seconds: float = 0.0,
    ) -> List[Dict[str, Any]]:
        """Validate bounded audio bytes, write a temporary file, transcribe offline, and clean up."""
        if not audio_bytes:
            raise ValueError("Audio payload cannot be empty.")
        if len(audio_bytes) > MAX_AUDIO_CHUNK_BYTES:
            raise ValueError(
                f"Audio payload exceeds maximum allowed size ({MAX_AUDIO_CHUNK_BYTES} bytes)."
            )
        safe_suffix = suffix if suffix.startswith(".") else f".{suffix}"
        tmp_path: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(suffix=safe_suffix, delete=False) as handle:
                handle.write(audio_bytes)
                tmp_path = handle.name
            return self.transcribe_file(
                tmp_path,
                stream_id=stream_id,
                language=language,
                offset_seconds=offset_seconds,
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


@celery_app.task(name="eureka.processor.multimodal_tasks.extract_print_ocr_task")
def extract_print_ocr_task(
    image_base64: str,
    mime_type: str = "image/png",
    languages: Optional[str] = None,
) -> Dict[str, Any]:
    """Run bounded Tesseract OCR (mar+hin+eng) on ml_inference for decoded image bytes."""
    from eureka.ingestion.print_ocr import PrintOcrExtractor

    configured_langs = (
        languages or os.getenv("OCR_LANGUAGES") or DEFAULT_OCR_LANGUAGES
    ).strip() or DEFAULT_OCR_LANGUAGES

    try:
        raw_b64 = (image_base64 or "").split(",", 1)[-1].strip()
        image_bytes = base64.b64decode(raw_b64, validate=True)
        res = PrintOcrExtractor().extract_text(
            image_bytes,
            mime_type=mime_type,
            languages=configured_langs,
        )
    except Exception as exc:
        logger.warning("ml_inference print OCR failed cleanly: %s", exc)
        return {
            "ocr_available": False,
            "ocr_status": "unavailable",
            "text": "",
            "language": None,
            "district_codes": [],
            "detail": f"ml_inference OCR degraded cleanly: {exc}",
            "provenance": "print_clipping_degraded",
        }

    return {
        "ocr_available": res.ocr_available,
        "ocr_status": res.ocr_status,
        "text": res.text,
        "language": res.language,
        "district_codes": list(res.district_codes),
        "detail": res.detail,
        "provenance": "print_clipping_ocr" if res.ocr_status == "ok" else "print_clipping_degraded",
    }


@celery_app.task(name="eureka.processor.multimodal_tasks.transcribe_audio_local_task")
def transcribe_audio_local_task(
    audio_path: Optional[str] = None,
    audio_base64: Optional[str] = None,
    stream_id: str = "tv_marathi_live",
    language: Optional[str] = None,
    suffix: str = ".wav",
    offset_seconds: float = 0.0,
    model_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Transcribe audio offline using INT8 faster-whisper on the ml_inference worker."""
    try:
        engine = OfflineWhisperEngine.get_instance(model_dir=model_dir)
        if audio_base64:
            raw_b64 = audio_base64.split(",", 1)[-1].strip()
            audio_bytes = base64.b64decode(raw_b64, validate=True)
            segments = engine.transcribe_audio_bytes(
                audio_bytes,
                stream_id=stream_id,
                suffix=suffix,
                language=language,
                offset_seconds=offset_seconds,
            )
        elif audio_path:
            segments = engine.transcribe_file(
                audio_path,
                stream_id=stream_id,
                language=language,
                offset_seconds=offset_seconds,
            )
        else:
            raise ValueError("Either audio_base64 or audio_path must be supplied.")
    except Exception as exc:
        logger.warning("Offline Whisper task unavailable/failed cleanly: %s", exc)
        return {
            "status": "unavailable",
            "stream_id": stream_id,
            "provider": "faster_whisper",
            "compute_type": "int8",
            "local_files_only": True,
            "segments": [],
            "detail": str(exc),
        }

    return {
        "status": "completed",
        "stream_id": stream_id,
        "provider": "faster_whisper",
        "compute_type": "int8",
        "local_files_only": True,
        "segments": segments,
        "text": " ".join(seg["text"] for seg in segments if seg.get("text")),
    }
