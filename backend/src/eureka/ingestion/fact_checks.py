"""Rumours reported by public fact-check sites, opened as tickets for the 90-minute desk.

A claim whose headline names one district opens a ticket. A claim about Maharashtra without one clear
district is kept as a disputed event for the verification desk. Everything else is ignored.
"""

import logging
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.ingestion.district_tagger import locate_story
from eureka.ingestion.rss_connector import RSSFeedItem, fetch_rss_xml, parse_rss_feed
from eureka.irf_binding.engine import SemIfOpenJevBindingEngine
from eureka.models.enums import (
    CanonicalEventStatus, DetectedLanguage, FactCheckTicketStatus, IngestionRunStatus, SourceLane, VerificationStatus,
)
from eureka.models.orm import (
    FACT_CHECK_BINDING, CanonicalEvent, EventSourceLink, FactCheckTicket, IngestionRun, NormalizedRecord, RawEvent, SourceRegistry,
)

logger = logging.getLogger(__name__)

# Feeds the sites publish for readers. Factly and PIB Fact Check are left out: neither offers a feed we may read.
FEEDS = [
    ("Fact Crescendo Marathi", "https://marathi.factcrescendo.com/feed/"),
    ("Fact Crescendo Hindi", "https://www.factcrescendo.com/feed/"),
    ("Vishvas News Marathi", "https://www.vishvasnews.com/marathi/feed/"),
    ("Vishvas News Hindi", "https://www.vishvasnews.com/feed/"),
    ("BOOM", "https://www.boomlive.in/feed"),
    ("BOOM Hindi", "https://hindi.boomlive.in/feed"),
    ("Alt News", "https://www.altnews.in/feed/"),
    ("Alt News Hindi", "https://www.altnews.in/hindi/feed/"),
]
MAX_AGE = timedelta(hours=48)
SAME_CLAIM = 0.5
SAME_CLAIM_WINDOW = timedelta(days=7)
_NAMES = {code: name_en for code, _division, name_en, *_ in DISTRICTS}
_CHECKS_A_CLAIM = re.compile(
    r"fact.?check|\bfalse|\bfake|viral|mislead|morphed|doctored|ai.(?:generated|manipulated)|unrelated"
    r"|फॅक्ट|फैक्ट|फेक\b|खोट|असत्य|दिशाभूल|व्हायरल|वायरल|फर्जी|भ्रामक|बनावट|दावा|दाव्या|दावे",
    re.IGNORECASE,
)
_STATE = re.compile(r"\bmaharashtra\b|महाराष्ट्र", re.IGNORECASE)


def published_at(item: RSSFeedItem) -> Optional[datetime]:
    value = (item.published_at or "").strip()
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def place_of_claim(item: RSSFeedItem) -> tuple[bool, Optional[str]]:
    """Whether the claim is about Maharashtra, and its district when the headline names exactly one."""
    codes = locate_story(item.title)
    return bool(codes or _STATE.search(item.title)), codes[0] if len(codes) == 1 else None


def is_wanted(item: RSSFeedItem, now: datetime) -> bool:
    published = published_at(item)
    return (
        published is not None and now - MAX_AGE <= published
        and bool(_CHECKS_A_CLAIM.search(f"{item.title} {item.url}")) and place_of_claim(item)[0]
    )


def _known_claim(session: Session, item: RSSFeedItem, district: Optional[str], now: datetime) -> Optional[CanonicalEvent]:
    """The same claim checked by another site within a week."""
    place = CanonicalEvent.district_code == district if district else CanonicalEvent.district_code.is_(None)
    recent = session.scalars(
        select(CanonicalEvent).join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .where(EventSourceLink.bound_by == FACT_CHECK_BINDING, place, CanonicalEvent.first_detected_at >= now - SAME_CLAIM_WINDOW)
        .distinct()
    )
    return next((event for event in recent if SemIfOpenJevBindingEngine.calculate_semantic_similarity(event.title, item.title) >= SAME_CLAIM), None)


def _store(session: Session, item: RSSFeedItem, run: IngestionRun, now: datetime) -> bool:
    """Save one claim. Returns whether it opened a ticket."""
    district = place_of_claim(item)[1]
    language = DetectedLanguage(item.language) if item.language in ("mr", "hi", "en") else DetectedLanguage.OTHER
    published = published_at(item)
    raw = RawEvent(
        id=uuid.uuid4(), ingestion_run_id=run.id, source_id=run.source_id, lane=SourceLane.LANE_3_SCRAPE_WEB,
        payload_hash=item.url_hash, raw_content=f"{item.title}\n\n{item.summary}",
        raw_metadata={
            "ingested_via": "fact_checks", "title": item.title, "url": item.url, "url_hash": item.url_hash, "outlet": item.outlet,
            "language": item.language, "published_at": published.isoformat(), "district_code": district,
        },
        ingested_at=now,
    )
    record = NormalizedRecord(
        id=uuid.uuid4(), raw_event_id=raw.id, title=item.title[:500], cleaned_text=item.summary, detected_language=language,
        script="Latin" if language == DetectedLanguage.ENGLISH else "Devanagari", normalized_timestamp=published,
        entities={"district_code": district}, claims=[],
    )
    event = _known_claim(session, item, district, now)
    new_claim = event is None
    if new_claim:
        event = CanonicalEvent(
            id=uuid.uuid4(), title=item.title[:500], summary=item.summary, primary_language=language,
            district_code=district, district_name=_NAMES.get(district),
            status=CanonicalEventStatus.PENDING_REVIEW, verification_status=VerificationStatus.DISPUTED,
            first_detected_at=now, last_updated_at=now,
        )
    rows: list[Any] = [raw, record, *([event] if new_claim else []), EventSourceLink(
        canonical_event_id=event.id, normalized_record_id=record.id, similarity_score=1.0, bound_by=FACT_CHECK_BINDING,
    )]
    if new_claim and district:
        # The desk's clock starts when we learn of the rumour, not when the site published its article.
        rows.append(FactCheckTicket(
            canonical_event_id=event.id, claim_text=item.title, is_rumor=True, event_timestamp=now,
            status=FactCheckTicketStatus.OPEN, origin="feed", resolution_notes=f"Reported by {item.outlet}: {item.url}",
        ))
    for row in rows:
        session.add(row)
        session.flush()
    return new_claim and district is not None


def read_feed(session: Session, name: str, url: str, now: Optional[datetime] = None) -> Counter:
    now = now or datetime.now(timezone.utc)
    counts: Counter = Counter()
    source = session.scalar(select(SourceRegistry).where(SourceRegistry.name == f"Fact checks: {name}"))
    if source is None:
        source = SourceRegistry(
            id=uuid.uuid4(), name=f"Fact checks: {name}", lane=SourceLane.LANE_3_SCRAPE_WEB, base_url=url,
            config_json={"feed_type": "fact_check"}, is_active=True,
        )
        session.add(source)
        session.commit()
    try:
        items = parse_rss_feed(fetch_rss_xml(url), outlet=name, feed_url=url)
    except Exception as exc:
        logger.warning("Fact-check feed %s failed: %s", name, exc)
        session.add(IngestionRun(
            id=uuid.uuid4(), source_id=source.id, status=IngestionRunStatus.FAILED, items_ingested=0, errors_count=1,
            error_log={"error": str(exc), "url": url}, started_at=now, completed_at=datetime.now(timezone.utc),
        ))
        session.commit()
        counts["failed feeds"] = 1
        return counts

    wanted = {item.url_hash: item for item in items if is_wanted(item, now)}
    stored = set(session.scalars(select(RawEvent.payload_hash).where(
        RawEvent.source_id == source.id, RawEvent.payload_hash.in_(list(wanted)),
    )))
    source.last_polled_at = now
    fresh = [item for key, item in wanted.items() if key not in stored]
    if fresh:
        run = IngestionRun(
            id=uuid.uuid4(), source_id=source.id, status=IngestionRunStatus.COMPLETED, items_ingested=len(fresh), errors_count=0,
            started_at=now, completed_at=datetime.now(timezone.utc),
        )
        session.add(run)
        session.flush()
        for item in fresh:
            counts["tickets" if _store(session, item, run, now) else "for review"] += 1
    session.commit()
    return counts


@celery_app.task(name="eureka.ingestion.fact_checks.poll_fact_checks_task")
def poll_fact_checks_task() -> dict[str, int]:
    counts: Counter = Counter(feeds=len(FEEDS))
    with sync_db_context() as session:
        for name, url in FEEDS:
            counts += read_feed(session, name, url)
    return dict(counts)
