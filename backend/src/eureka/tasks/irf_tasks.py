"""Celery tasks for SemIf-OpenJev IRF Binding Subsystem."""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from sqlalchemy import func, select

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.irf_binding.engine import SemIfOpenJevBindingEngine, TextNormalizer
from eureka.models.orm import BindingDecision, CanonicalEvent, NormalizedRecord, OutboxEvent, RawEvent
from eureka.models.enums import AggregateType, OutboxEventStatus

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True,
    name="eureka.irf_binding.binding_tasks.normalize_and_bind_task",
    max_retries=3,
    default_retry_delay=5,
)
def normalize_and_bind_task(self, raw_event_id: str) -> Dict[str, Any]:
    """Normalize raw event content, identify language, and semantically bind via SemIf-OpenJev."""
    raw_uuid = uuid.UUID(raw_event_id)
    try:
        return _normalize_and_bind(raw_uuid)
    except Exception as exc:
        logger.error("Binding failed for RawEvent %s: %s", raw_event_id, exc)
        raise self.retry(exc=exc)


def _normalize_and_bind(raw_uuid: uuid.UUID) -> Dict[str, Any]:
    from eureka.processor.muril_tasks import process_muril_sentiment_task

    with sync_db_context() as session:
        raw_event = session.get(RawEvent, raw_uuid)
        if not raw_event:
            logger.error("RawEvent %s not found for normalization", raw_uuid)
            return {"status": "error", "message": "RawEvent not found"}

        existing = session.execute(
            select(NormalizedRecord.id).where(NormalizedRecord.raw_event_id == raw_uuid)
        ).scalar_one_or_none()
        if existing:
            canonical = session.execute(
                select(CanonicalEvent)
                .join(BindingDecision, BindingDecision.canonical_event_id == CanonicalEvent.id)
                .where(BindingDecision.normalized_record_id == existing)
            ).scalars().first()
            if canonical and canonical.sentiment_label is None:
                process_muril_sentiment_task.delay(str(canonical.id))
            return {
                "status": "already_bound",
                "normalized_id": str(existing),
                "canonical_id": str(canonical.id) if canonical else None,
            }

        # 1. Text normalization & entity extraction
        norm_result = TextNormalizer.normalize(raw_event.raw_content, raw_event.raw_metadata)

        normalized_rec = NormalizedRecord(
            id=uuid.uuid4(),
            raw_event_id=raw_event.id,
            title=norm_result.title,
            cleaned_text=norm_result.cleaned_text,
            detected_language=norm_result.language,
            script=norm_result.script,
            normalized_timestamp=norm_result.normalized_timestamp,
            entities=norm_result.entities,
            claims=norm_result.claims,
        )
        session.add(normalized_rec)
        session.flush()

        # 2. Bind with SemIf-OpenJev decision logic
        canonical, decision = SemIfOpenJevBindingEngine.bind_record(session, normalized_rec)

        # 3. Emit Release node outbox event for Neo4j projection
        release_outbox = OutboxEvent(
            id=uuid.uuid4(),
            aggregate_type=AggregateType.RELEASE,
            aggregate_id=str(normalized_rec.id),
            event_type="CREATED",
            payload={
                "title": normalized_rec.title,
                "source": raw_event.raw_metadata.get("ingested_via", "QUAD"),
                "url": raw_event.raw_metadata.get("url", ""),
                "timestamp": normalized_rec.normalized_timestamp.isoformat(),
                "canonical_event_id": str(canonical.id),
            },
            status=OutboxEventStatus.PENDING,
            created_at=datetime.now(timezone.utc),
        )
        session.add(release_outbox)
        session.commit()

        canonical_id = str(canonical.id)
        decision_type = decision.decision_type.value if hasattr(decision.decision_type, "value") else str(decision.decision_type)
        logic_primitive = decision.logic_primitive

    logger.info(
        "Normalized record %s bound to CanonicalEvent %s via Open-Jev %s (%s)",
        normalized_rec.id,
        canonical_id,
        logic_primitive,
        decision_type,
    )

    # Dispatch to downstream processor for MuRIL sentiment analysis
    process_muril_sentiment_task.delay(canonical_id)

    return {
        "status": "success",
        "normalized_id": str(normalized_rec.id),
        "canonical_id": canonical_id,
        "decision": decision_type,
        "logic_primitive": logic_primitive,
    }


@celery_app.task(name="eureka.irf_binding.binding_tasks.redispatch_unbound_events_task")
def redispatch_unbound_events_task() -> Dict[str, Any]:
    """Send recent raw events that never got a normalized record back to binding."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    with sync_db_context() as session:
        # Random order, so events that always fail cannot keep the others out of the batch.
        raw_ids = session.execute(
            select(RawEvent.id)
            .outerjoin(NormalizedRecord, NormalizedRecord.raw_event_id == RawEvent.id)
            .where(
                RawEvent.ingested_at >= now - timedelta(hours=settings.RAW_EVENT_SWEEP_MAX_AGE_HOURS),
                RawEvent.ingested_at <= now - timedelta(minutes=settings.RAW_EVENT_SWEEP_MIN_AGE_MINUTES),
                NormalizedRecord.id.is_(None),
            )
            .order_by(func.random())
            .limit(settings.RAW_EVENT_SWEEP_BATCH_SIZE)
        ).scalars().all()

    for raw_id in raw_ids:
        normalize_and_bind_task.apply_async(
            args=[str(raw_id)], expires=settings.RAW_EVENT_SWEEP_INTERVAL_SECONDS
        )
    if raw_ids:
        logger.warning("Redispatched %d raw events without a normalized record", len(raw_ids))
    return {"status": "success", "redispatched": len(raw_ids)}
