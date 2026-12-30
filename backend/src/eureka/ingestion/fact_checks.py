"""Claims checked by public fact-check sites, kept as suggestions for the rumour page.

A feed never opens a ticket or names a district. In a year of headlines from four sites, only 6 of the 14 that
named one district were about a rumour there, and a wrong ticket would lower that district's score.
"""

import logging
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.database import sync_db_context
from eureka.ingestion.claims import store_claim
from eureka.ingestion.district_tagger import locate_story
from eureka.ingestion.rss_connector import RSSFeedItem, fetch_rss_xml, parse_rss_feed
from eureka.irf_binding.engine import SemIfOpenJevBindingEngine
from eureka.models.enums import IngestionRunStatus, SourceLane, VerificationStatus
from eureka.models.orm import FACT_CHECK_BINDING, CanonicalEvent, EventSourceLink, IngestionRun, RawEvent, SourceRegistry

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


def is_about_state(item: RSSFeedItem) -> bool:
    return bool(locate_story(item.title) or _STATE.search(item.title))


def is_wanted(item: RSSFeedItem, now: datetime) -> bool:
    published = published_at(item)
    return (
        published is not None and now - MAX_AGE <= published
        and bool(_CHECKS_A_CLAIM.search(f"{item.title} {item.url}")) and is_about_state(item)
    )


def _known_claim(session: Session, item: RSSFeedItem, now: datetime) -> Optional[CanonicalEvent]:
    """The same claim checked by another site within a week."""
    recent = session.scalars(
        select(CanonicalEvent).join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .where(EventSourceLink.bound_by == FACT_CHECK_BINDING, CanonicalEvent.first_detected_at >= now - SAME_CLAIM_WINDOW)
        .distinct()
    )
    return next((event for event in recent if SemIfOpenJevBindingEngine.calculate_semantic_similarity(event.title, item.title) >= SAME_CLAIM), None)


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
            known = _known_claim(session, item, now)
            store_claim(
                session, run, FACT_CHECK_BINDING, item.title, item.summary, now, event=known, payload_hash=item.url_hash,
                published=published_at(item), verification_status=VerificationStatus.DISPUTED, metadata={
                    "ingested_via": "fact_checks", "url": item.url, "url_hash": item.url_hash, "outlet": item.outlet,
                    "language": item.language,
                },
            )
            counts["repeated" if known else "claims"] += 1
    session.commit()
    return counts


@celery_app.task(name="eureka.ingestion.fact_checks.poll_fact_checks_task")
def poll_fact_checks_task() -> dict[str, int]:
    counts: Counter = Counter(feeds=len(FEEDS))
    with sync_db_context() as session:
        for name, url in FEEDS:
            counts += read_feed(session, name, url)
    return dict(counts)
