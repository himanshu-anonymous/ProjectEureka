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
from eureka.processor.guardrails import MlPolicyGuardrail, scrub_pii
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
        guardrail = MlPolicyGuardrail()
        scrubbed_summary, summary_pii_flags = scrub_pii(canonical.summary)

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
            guarded = guardrail.apply(onnx_result, source_text=canonical.summary)
            sentiment_label = guarded["label"]
            polarity_score = float(guarded["polarity_score"])
            confidence = float(guarded["score"])
            model_name = guarded["model"]
            provenance = guarded["provenance"]
        else:
            result = MuRILSentimentPipeline.analyze(canonical.summary, lang=lang_code)
            guarded = guardrail.apply(
                {
                    "label": result.label,
                    "score": result.confidence,
                    "polarity_score": result.polarity_score,
                    "model": "muril-lexicon",
                    "provenance": "lexicon_fallback",
                    "language": result.language,
                },
                source_text=canonical.summary,
            )
            sentiment_label = guarded["label"]
            polarity_score = float(guarded["polarity_score"])
            confidence = float(guarded["score"])
            model_name = guarded["model"]
            provenance = guarded["provenance"]

        guardrail_flags = sorted(set(guarded.get("guardrail_flags", []) + summary_pii_flags))
        requires_human_review = bool(guarded.get("requires_human_review", False))
        abstained = bool(guarded.get("abstained", False))
        policy_version = str(guarded.get("policy_version", guardrail.policy_version))
        decision_reason = str(guarded.get("decision_reason", ""))

        canonical.sentiment_label = sentiment_label
        canonical.sentiment_score = polarity_score
        canonical.last_updated_at = datetime.now(timezone.utc)

        # Emit OutboxEvent to update Neo4j node (PII-scrubbed summary)
        outbox = OutboxEvent(
            id=uuid.uuid4(),
            aggregate_type=AggregateType.CANONICAL_EVENT,
            aggregate_id=str(canonical.id),
            event_type="UPDATED",
            payload={
                "title": scrub_pii(canonical.title)[0],
                "summary": scrubbed_summary,
                "sentiment_label": sentiment_label,
                "sentiment_score": polarity_score,
                "status": canonical.status.value if hasattr(canonical.status, "value") else str(canonical.status),
                "last_updated_at": canonical.last_updated_at.isoformat(),
                "model": model_name,
                "provenance": provenance,
                "requires_human_review": requires_human_review,
                "abstained": abstained,
                "policy_version": policy_version,
                "guardrail_flags": guardrail_flags,
            },
            status=OutboxEventStatus.PENDING,
            created_at=datetime.now(timezone.utc),
        )
        session.add(outbox)
        session.commit()

        logger.info(
            "CanonicalEvent %s classified (%s): %s (polarity: %.3f, confidence: %.2f, review=%s)",
            canonical_event_id,
            provenance,
            sentiment_label,
            polarity_score,
            confidence,
            requires_human_review,
        )

        return {
            "status": "success",
            "canonical_id": canonical_event_id,
            "sentiment_label": sentiment_label,
            "sentiment_score": polarity_score,
            "confidence": confidence,
            "model": model_name,
            "provenance": provenance,
            "abstained": abstained,
            "requires_human_review": requires_human_review,
            "policy_version": policy_version,
            "guardrail_flags": guardrail_flags,
            "decision_reason": decision_reason,
        }
