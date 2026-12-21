"""Celery tasks for MuRIL sentiment classification."""

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.models.entities import CanonicalEvent, OutboxEvent
from eureka.models.enums import AggregateType, OutboxEventStatus
from eureka.processor.muril_head import MuRILSentimentPipeline
from eureka.processor.onnx_muril import OnnxMurilSentimentEngine

logger = logging.getLogger(__name__)


def _is_muril_onnx_enabled() -> bool:
    raw = os.getenv("MURIL_ONNX_ENABLED")
    if raw is not None:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    return bool(getattr(get_settings(), "MURIL_ONNX_ENABLED", False))


@celery_app.task(
    bind=True,
    name="eureka.processor.muril_tasks.process_muril_sentiment_task",
    max_retries=2,
    default_retry_delay=5,
)
def process_muril_sentiment_task(self, canonical_event_id: str) -> Dict[str, Any]:
    """Execute MuRIL multilingual sentiment inference for a CanonicalEvent."""
    canonical_uuid = uuid.UUID(canonical_event_id)
    onnx_enabled = _is_muril_onnx_enabled()

    with sync_db_context() as session:
        canonical = session.get(CanonicalEvent, canonical_uuid)
        if not canonical:
            logger.error("CanonicalEvent %s not found for sentiment analysis", canonical_event_id)
            return {"status": "error", "message": "CanonicalEvent not found"}

        lang_code = canonical.primary_language.value if hasattr(canonical.primary_language, "value") else str(canonical.primary_language)
        if onnx_enabled:
            try:
                engine = OnnxMurilSentimentEngine.get_instance()
                onnx_result = engine.analyze(canonical.summary, lang=lang_code)
            except FileNotFoundError as exc:
                logger.error("MuRIL ONNX enabled but model artifacts are missing: %s", exc)
                return {
                    "status": "error",
                    "error": "MURIL_MODEL_MISSING",
                    "message": str(exc),
                    "canonical_id": canonical_event_id,
                    "provenance": "local_onnx",
                }
            except Exception as exc:
                logger.error("MuRIL ONNX inference failed for %s: %s", canonical_event_id, exc)
                return {
                    "status": "error",
                    "error": "MURIL_ONNX_FAILED",
                    "message": str(exc),
                    "canonical_id": canonical_event_id,
                    "provenance": "local_onnx",
                }
            sentiment_label = onnx_result["label"]
            polarity_score = float(onnx_result["polarity_score"])
            confidence = float(onnx_result["score"])
            model_name = onnx_result["model"]
            provenance = onnx_result["provenance"]
        else:
            result = MuRILSentimentPipeline.analyze(canonical.summary, lang=lang_code)
            sentiment_label = result.label
            polarity_score = result.polarity_score
            confidence = result.confidence
            model_name = "muril-lexicon"
            provenance = "lexicon_fallback"

        canonical.sentiment_label = sentiment_label
        canonical.sentiment_score = polarity_score
        canonical.last_updated_at = datetime.now(timezone.utc)

        # Emit OutboxEvent to update Neo4j node
        outbox = OutboxEvent(
            id=uuid.uuid4(),
            aggregate_type=AggregateType.CANONICAL_EVENT,
            aggregate_id=str(canonical.id),
            event_type="UPDATED",
            payload={
                "title": canonical.title,
                "summary": canonical.summary,
                "sentiment_label": sentiment_label,
                "sentiment_score": polarity_score,
                "status": canonical.status.value if hasattr(canonical.status, "value") else str(canonical.status),
                "last_updated_at": canonical.last_updated_at.isoformat(),
                "model": model_name,
                "provenance": provenance,
            },
            status=OutboxEventStatus.PENDING,
            created_at=datetime.now(timezone.utc),
        )
        session.add(outbox)
        session.commit()

        logger.info(
            "CanonicalEvent %s classified (%s): %s (polarity: %.3f, confidence: %.2f)",
            canonical_event_id,
            provenance,
            sentiment_label,
            polarity_score,
            confidence,
        )

        return {
            "status": "success",
            "canonical_id": canonical_event_id,
            "sentiment_label": sentiment_label,
            "sentiment_score": polarity_score,
            "confidence": confidence,
            "model": model_name,
            "provenance": provenance,
        }
