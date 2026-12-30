"""Freshness of each ingestion and publishing step, for state administrators."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from eureka.api.auth import TokenData, require_roles
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.copilot.evidence_index import COLLECTION_NAME
from eureka.models.enums import OutboxEventStatus, UserRole
from eureka.models.orm import (
    CanonicalEvent,
    ExtractionCheckpoint,
    OutboxEvent,
    PillarScoreSnapshot,
    RawEvent,
)

router = APIRouter(prefix="/api/v1/ops", tags=["Operations"])

COUNT_CAP = 1000


def _step(last: Optional[datetime], now: datetime, limit: timedelta) -> Dict[str, Any]:
    if last is None:
        return {"last": None, "status": "no_data"}
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return {"last": last.isoformat(), "status": "fresh" if now - last <= limit else "stale"}


def _capped_count(session: Any, status: OutboxEventStatus) -> int:
    rows = select(OutboxEvent.id).where(OutboxEvent.status == status).limit(COUNT_CAP).subquery()
    return session.execute(select(func.count()).select_from(rows)).scalar_one()


@router.get("/pipelines", summary="Pipeline freshness")
def get_pipeline_health(
    user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN])),
) -> Dict[str, Any]:
    """Report when each step last produced something. Counts stop at ``COUNT_CAP``."""
    from eureka.ingestion.feed_health import feed_health

    settings = get_settings()
    now = datetime.now(timezone.utc)
    try:
        with sync_db_context() as session:
            if session.bind.dialect.name == "postgresql":
                session.execute(text("SET LOCAL statement_timeout = '3s'"))
            raw = session.execute(select(func.max(RawEvent.ingested_at))).scalar()
            event = session.execute(select(func.max(CanonicalEvent.first_detected_at))).scalar()
            score = session.execute(select(func.max(PillarScoreSnapshot.window_end))).scalar()
            oldest_pending = session.execute(
                select(func.min(OutboxEvent.created_at)).where(OutboxEvent.status == OutboxEventStatus.PENDING)
            ).scalar()
            pending = _capped_count(session, OutboxEventStatus.PENDING)
            failed = _capped_count(session, OutboxEventStatus.FAILED)
            checkpoint = session.get(ExtractionCheckpoint, COLLECTION_NAME)
            indexed = checkpoint.updated_at if checkpoint else None
            try:
                feeds = feed_health(session, now)
            except ValueError:
                feeds = None  # RSS_FEEDS_JSON cannot be read, so no feed is being polled either.
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Pipeline status is currently unavailable.") from exc

    polls = timedelta(seconds=3 * settings.RSS_POLL_INTERVAL_SECONDS)
    graph = _step(oldest_pending, now, timedelta(minutes=5))
    if oldest_pending is None:
        graph["status"] = "fresh"
    if failed:
        graph["status"] = "failed_rows"
    steps = {
        "ingestion": _step(raw, now, max(polls, timedelta(hours=6))),
        "events": _step(event, now, timedelta(hours=24)),
        "scores": _step(score, now, timedelta(minutes=45)),
        "graph": {**graph, "pending": pending, "failed": failed, "count_cap": COUNT_CAP},
        "evidence_index": _step(indexed, now, timedelta(hours=24)),
    }
    healthy = all(step["status"] == "fresh" for step in steps.values())
    healthy = healthy and feeds is not None and all(feed["status"] != "failing" for feed in feeds)
    return {"as_of": now.isoformat(), "status": "healthy" if healthy else "attention", "steps": steps, "feeds": feeds}
