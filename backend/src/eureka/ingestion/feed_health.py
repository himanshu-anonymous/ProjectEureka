"""Whether each configured news feed is still being read, worked out from its ingestion runs."""

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import httpx
from sqlalchemy import func, select

from eureka.core.config import get_settings
from eureka.ingestion.rss_connector import find_rss_source, resolve_configured_rss_feeds
from eureka.models.enums import IngestionRunStatus
from eureka.models.orm import IngestionRun

FAILING_AFTER = timedelta(hours=1)
NEW_WITHIN = timedelta(hours=24)


def error_kind(exc: Exception) -> str:
    """A short cause that is safe to show: never the error text, which can name internal hosts."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return "refused" if code in (401, 403, 429) else f"http_{code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    # The address check reports a name that will not resolve as a ValueError.
    if isinstance(exc, httpx.HTTPError) or isinstance(exc.__cause__, OSError):
        return "network"
    if isinstance(exc, ET.ParseError):
        return "not_a_feed"
    return "rejected" if isinstance(exc, ValueError) else "other"


def feed_health(session: Any, now: datetime) -> List[Dict[str, Any]]:
    """ok, quiet (reads fine, nothing new for 24 hours) or failing (no success for 1 hour, or two polls if longer) for every feed."""
    found = []
    failing_after = max(FAILING_AFTER, timedelta(seconds=2 * get_settings().RSS_POLL_INTERVAL_SECONDS))
    for number, feed in enumerate(resolve_configured_rss_feeds(session), 1):
        source = find_rss_source(session, feed)
        success = source.last_polled_at if source else None
        if success is not None and success.tzinfo is None:
            success = success.replace(tzinfo=timezone.utc)
        new = error = None
        if source is not None:
            recent = (IngestionRun.source_id == source.id, IngestionRun.started_at >= now - NEW_WITHIN)
            if success is not None:
                new = session.scalar(select(func.coalesce(func.sum(IngestionRun.items_ingested), 0)).where(*recent))
            failure = session.scalar(
                select(IngestionRun).where(*recent, IngestionRun.status == IngestionRunStatus.FAILED.value)
                .order_by(IngestionRun.started_at.desc()).limit(1)
            )
            error = (failure.error_log or {}).get("kind", "other") if failure else None
        if success is None or now - success > failing_after:
            status = "failing"
        else:
            status = "ok" if new else "quiet"
        # A feed set up without a name is stored under its address, which must not be shown.
        name = next((value for value in (feed.get("name"), feed.get("outlet")) if value and "://" not in value), f"Feed {number}")
        found.append({
            "name": name, "status": status,
            "last_success": success.isoformat() if success else None, "last_error": error, "new_24h": new,
        })
    return found
