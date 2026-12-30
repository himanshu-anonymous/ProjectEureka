"""Self-Hosted Whisper Speech-to-Text Service for Project EUREKA Broadcast Streams.

Uses `faster-whisper` (`small`, INT8 CPU quantization) from `WHISPER_MODEL_DIR`
(default `/models/whisper`), persisting machine-generated chunks into
`transcript_segments` and dispatching entity/claim extraction + sentiment binding.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.ingestion.district_tagger import extract_district_codes_from_text
from eureka.models.enums import IngestionRunStatus, SourceLane
from eureka.models.orm import IngestionRun, RawEvent, SourceRegistry, TranscriptSegment
from eureka.processor.onnx_muril import detect_text_language

logger = logging.getLogger(__name__)

MAX_AUDIO_CHUNK_BYTES = 25 * 1024 * 1024  # 25 MiB cap per audio segment


class WhisperUnavailableError(RuntimeError):
    """Raised cleanly when faster-whisper or its local INT8 model files are absent."""


def _import_whisper_model_cls():
    from faster_whisper import WhisperModel

    return WhisperModel


def _normalize_whisper_language(raw_lang: Optional[str], text: str) -> str:
    candidate = (raw_lang or "").strip().lower()
    if candidate in {"mr", "hi", "en"}:
        # Refine Devanagari output between Marathi and Hindi via marker check
        if candidate in {"mr", "hi"} and text:
            return detect_text_language(text)
        return candidate
    return detect_text_language(text)


class WhisperSttService:
    """Lazy-loaded, thread-safe faster-whisper INT8 CPU transcription engine."""

    _instance: Optional["WhisperSttService"] = None
    _lock = threading.Lock()

    def __init__(
        self,
        model_dir: Optional[str] = None,
        *,
        model_size: Optional[str] = None,
        compute_type: Optional[str] = None,
        cpu_threads: Optional[int] = None,
    ) -> None:
        settings = get_settings()
        self.model_dir = Path(model_dir or settings.WHISPER_MODEL_DIR)
        self.model_size = model_size or settings.WHISPER_MODEL_SIZE
        self.compute_type = compute_type or settings.WHISPER_COMPUTE_TYPE
        self.cpu_threads = max(1, int(cpu_threads or settings.ONNX_INTRA_OP_THREADS))
        self._model = None
        self._init_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "WhisperSttService":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._lock:
            cls._instance = None

    def _ensure_model_ready(self):
        if not self.model_dir.exists() or not any(self.model_dir.iterdir()):
            raise WhisperUnavailableError(
                f"Whisper model directory is missing or empty: {self.model_dir}"
            )
        try:
            whisper_cls = _import_whisper_model_cls()
        except ImportError as exc:
            raise WhisperUnavailableError(
                f"faster-whisper package is not installed: {exc}"
            ) from exc

        with self._init_lock:
            if self._model is None:
                self._model = whisper_cls(
                    str(self.model_dir),
                    device="cpu",
                    compute_type=self.compute_type,
                    cpu_threads=self.cpu_threads,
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
        """Transcribe an audio file into timestamped segments with language and district tags."""
        model = self._ensure_model_ready()
        raw_segments, info = model.transcribe(
            str(audio_path),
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
                    "model": f"{self.model_size}-{self.compute_type}",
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
        """Write bounded audio bytes to a temp file, transcribe, and clean up."""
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


def _get_or_create_whisper_source(session: Session, stream_id: str) -> SourceRegistry:
    source_name = f"Whisper STT: {stream_id}"
    existing = session.execute(
        select(SourceRegistry).where(SourceRegistry.name == source_name)
    ).scalar_one_or_none()
    if existing:
        return existing

    src = SourceRegistry(
        id=uuid.uuid4(),
        name=source_name,
        lane=SourceLane.LANE_1_API_GOV,
        base_url=f"whisper://local/{stream_id}",
        config_json={"feed_type": "whisper_stt", "stream_id": stream_id},
        is_active=True,
        poll_interval_sec=60,
    )
    session.add(src)
    session.flush()
    return src


def persist_and_dispatch_whisper_segments(
    session: Session,
    *,
    stream_id: str,
    segments: List[Dict[str, Any]],
    dispatch_pipeline: bool = True,
) -> Dict[str, Any]:
    """Persist Whisper chunks into transcript_segments and dispatch extraction + sentiment."""
    persisted_ids: List[str] = []
    combined_texts: List[str] = []
    all_districts: List[str] = []
    seen_districts = set()
    now = datetime.now(timezone.utc)

    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        seg_id = f"TRN-{int(seg.get('start_time', 0))}-{uuid.uuid4().hex[:8]}"
        row = TranscriptSegment(
            id=seg_id,
            stream_id=stream_id,
            start_time=float(seg.get("start_time", 0.0)),
            end_time=float(seg["end_time"]) if seg.get("end_time") is not None else None,
            text=text,
            language=str(seg.get("language") or detect_text_language(text))[:10],
            provider=str(seg.get("provider") or "faster_whisper")[:50],
            model=str(seg.get("model") or "small-int8")[:100],
            machine_generated=True,
            created_at=now,
        )
        session.add(row)
        persisted_ids.append(seg_id)
        combined_texts.append(text)
        for code in seg.get("district_codes") or extract_district_codes_from_text(text):
            if code not in seen_districts:
                seen_districts.add(code)
                all_districts.append(code)

    raw_event_id: Optional[str] = None
    if combined_texts:
        full_text = "\n".join(combined_texts)
        source = _get_or_create_whisper_source(session, stream_id)
        run = IngestionRun(
            id=uuid.uuid4(),
            source_id=source.id,
            status=IngestionRunStatus.COMPLETED,
            items_ingested=len(persisted_ids),
            errors_count=0,
            started_at=now,
            completed_at=now,
        )
        session.add(run)
        session.flush()

        payload_hash = hashlib.sha256(
            f"{stream_id}|{'|'.join(persisted_ids)}|{full_text}".encode("utf-8")
        ).hexdigest()
        raw_event = RawEvent(
            id=uuid.uuid4(),
            ingestion_run_id=run.id,
            source_id=source.id,
            lane=SourceLane.LANE_1_API_GOV,
            payload_hash=payload_hash,
            raw_content=full_text,
            raw_metadata={
                "ingested_via": "whisper_stt",
                "title": f"Broadcast Transcript ({stream_id})",
                "stream_id": stream_id,
                "segment_ids": persisted_ids,
                "district_code": all_districts[0] if all_districts else None,
                "district_codes": all_districts,
            },
            ingested_at=now,
        )
        session.add(raw_event)
        session.flush()
        raw_event_id = str(raw_event.id)

    session.commit()

    dispatched: Dict[str, bool] = {"extraction": False, "sentiment_binding": False}
    if dispatch_pipeline and persisted_ids:
        try:
            from eureka.workers.extraction_tasks import extract_transcript_segments_task

            extract_transcript_segments_task.delay(
                batch_size=max(10, len(persisted_ids)),
                max_records=max(50, len(persisted_ids)),
            )
            dispatched["extraction"] = True
        except Exception as exc:
            logger.warning("Whisper segment extraction dispatch warning: %s", exc)

        if raw_event_id:
            try:
                from eureka.irf_binding.binding_tasks import normalize_and_bind_task

                normalize_and_bind_task.delay(raw_event_id)
                dispatched["sentiment_binding"] = True
            except Exception as exc:
                logger.warning("Whisper IRF/sentiment dispatch warning: %s", exc)

    return {
        "status": "completed",
        "stream_id": stream_id,
        "segments_persisted": len(persisted_ids),
        "segment_ids": persisted_ids,
        "raw_event_id": raw_event_id,
        "district_codes": all_districts,
        "dispatched": dispatched,
    }


@celery_app.task(
    bind=True,
    name="eureka.ingestion.whisper_stt.transcribe_audio_stream_task",
    max_retries=2,
    default_retry_delay=15,
)
def transcribe_audio_stream_task(
    self,
    audio_path: str,
    stream_id: str = "tv_marathi_live",
    language: Optional[str] = None,
    offset_seconds: float = 0.0,
) -> Dict[str, Any]:
    """Transcribe a broadcast audio clip via faster-whisper INT8 and dispatch extraction."""
    service = WhisperSttService.get_instance()
    try:
        segments = service.transcribe_file(
            audio_path,
            stream_id=stream_id,
            language=language,
            offset_seconds=offset_seconds,
        )
    except WhisperUnavailableError as exc:
        logger.warning("Self-hosted Whisper unavailable: %s", exc)
        return {"status": "unavailable", "stream_id": stream_id, "detail": str(exc)}

    with sync_db_context() as session:
        return persist_and_dispatch_whisper_segments(
            session,
            stream_id=stream_id,
            segments=segments,
            dispatch_pipeline=True,
        )
