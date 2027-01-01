"""Digital News / RSS Multi-Channel Connector for Maharashtra DGIPR Feeds.

Polls configurable Marathi, Hindi, and English RSS/Atom feeds with SSRF checks,
URL + payload-hash deduplication, 36-district tagging, RawEvent persistence, and
downstream handoff into SemIf-OpenJev IRF binding + MuRIL/XLM-R sentiment scoring.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import urljoin

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.ingestion.district_tagger import extract_district_codes_from_text, locate_story
from eureka.models.enums import IngestionRunStatus, SourceLane
from eureka.models.orm import IngestionRun, RawEvent, SourceRegistry
from eureka.processor.onnx_muril import detect_text_language
from eureka.quad_ingestion.url_safety import validate_public_http_url

logger = logging.getLogger(__name__)

_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_XML_DOCTYPE_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_MAX_RSS_BYTES = 5 * 1024 * 1024  # 5 MiB bound per feed fetch
_RETRY_DELAYS_SEC = (2, 8)

DEFAULT_MAHARASHTRA_RSS_FEEDS: List[Dict[str, Any]] = [
    {
        "name": "PIB India - Maharashtra Regional (EN)",
        "url": "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
        "language": "en",
        "outlet": "PIB Mumbai",
    },
    {
        "name": "DD News National & Maharashtra (HI)",
        "url": "https://ddnews.gov.in/en/feed/",
        "language": "hi",
        "outlet": "DD News",
    },
    {
        "name": "Maharashtra Regional Portal Feed (MR)",
        "url": "https://mahainfo.gov.in/rss/marathi.xml",
        "language": "mr",
        "outlet": "MahaInfo",
    },
]


@dataclass(frozen=True)
class RSSFeedItem:
    """Normalized RSS/Atom article candidate extracted before DB persistence."""

    title: str
    url: str
    summary: str
    published_at: Optional[str]
    guid: str
    language: str
    district_codes: List[str]
    primary_district_code: Optional[str]
    outlet: str
    payload_hash: str
    url_hash: str


def _clean_text(value: Optional[str]) -> str:
    if not value:
        return ""
    stripped = _TAG_STRIP_RE.sub(" ", value)
    return " ".join(stripped.split())


def _canonical_url(url: str) -> str:
    return (url or "").strip()


def _compute_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _find_child_text(element: ET.Element, candidate_names: Sequence[str]) -> str:
    """Find first child element matching local tag name (ignoring XML namespaces)."""
    targets = set(candidate_names)
    for child in list(element):
        local_name = child.tag.split("}", 1)[-1]
        if local_name in targets:
            if local_name == "link" and not (child.text or "").strip():
                href = child.attrib.get("href", "").strip()
                if href:
                    return href
            return _clean_text(child.text)
    return ""


def fetch_rss_xml(url: str, *, timeout_sec: float = 20.0) -> str:
    """Fetch a feed, trying again when the site drops the connection or sends a web page instead."""
    for delay in _RETRY_DELAYS_SEC:
        try:
            xml_text = _fetch_rss_once(url, timeout_sec)
            if not _XML_DOCTYPE_RE.search(xml_text):
                return xml_text
        except httpx.NetworkError as exc:
            logger.info("RSS fetch will be tried again for %s: %s", url, exc)
        time.sleep(delay)
    return _fetch_rss_once(url, timeout_sec)


def _fetch_rss_once(url: str, timeout_sec: float) -> str:
    """Fetch RSS/Atom XML safely, validating the initial URL and all redirect hops."""
    headers = {
        "User-Agent": "Project-EUREKA-RSSConnector/1.0",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9",
    }
    current_url = url
    with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
        for _ in range(6):
            current_url = validate_public_http_url(current_url)
            response = client.get(current_url, headers=headers)
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("RSS redirect response omitted Location header.")
                current_url = urljoin(current_url, location)
                continue
            response.raise_for_status()
            if len(response.content) > _MAX_RSS_BYTES:
                raise ValueError(f"RSS feed exceeds maximum allowed size ({_MAX_RSS_BYTES} bytes).")
            return response.text
    raise ValueError("RSS URL exceeded maximum redirect hops.")


def parse_rss_feed(
    xml_text: str,
    *,
    default_language: str = "mr",
    outlet: str = "RSS Feed",
    feed_url: str = "",
) -> List[RSSFeedItem]:
    """Parse RSS 2.0 or Atom XML safely into district-tagged items."""
    if not xml_text or not xml_text.strip():
        return []
    if _XML_DOCTYPE_RE.search(xml_text):
        raise ValueError("RSS XML rejected because DOCTYPE/ENTITY declarations are disallowed.")

    root = ET.fromstring(xml_text.strip())
    root_local = root.tag.split("}", 1)[-1].lower()

    entries: List[ET.Element] = []
    if root_local == "feed":
        entries = [el for el in list(root) if el.tag.split("}", 1)[-1] == "entry"]
    else:
        for child in root.iter():
            if child.tag.split("}", 1)[-1] == "item":
                entries.append(child)

    items: List[RSSFeedItem] = []
    for entry in entries:
        title = _find_child_text(entry, ("title",))
        link = _canonical_url(_find_child_text(entry, ("link",)))
        summary = _find_child_text(entry, ("description", "summary", "content"))
        guid = _find_child_text(entry, ("guid", "id")) or link
        published_at = _find_child_text(entry, ("pubDate", "published", "updated")) or None

        combined_text = f"{title}\n{summary}".strip()
        if not combined_text:
            continue

        detected_lang = detect_text_language(combined_text)
        # Prefer explicit feed default when text is mixed/short English ASCII on regional feeds
        if detected_lang == "en" and default_language in {"hi", "mr"} and not re.search(r"[A-Za-z]", combined_text):
            detected_lang = default_language

        district_codes = extract_district_codes_from_text(combined_text)
        subject = locate_story(title, summary, link)
        primary_district = subject[0] if len(subject) == 1 else None
        payload_basis = f"{link}|{title}|{summary}" if link else f"{guid}|{title}|{summary}"
        payload_hash = _compute_sha256(payload_basis)
        url_hash = _compute_sha256(link or guid or payload_basis)

        items.append(
            RSSFeedItem(
                title=title or summary[:120],
                url=link or feed_url,
                summary=summary or title,
                published_at=published_at,
                guid=guid or payload_hash,
                language=detected_lang,
                district_codes=district_codes,
                primary_district_code=primary_district,
                outlet=outlet,
                payload_hash=payload_hash,
                url_hash=url_hash,
            )
        )
    return items


def resolve_configured_rss_feeds(
    session: Session,
    explicit_feeds: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Resolve feed definitions from call args, settings, DB registry, or defaults."""
    if explicit_feeds is not None:
        return [dict(feed) for feed in explicit_feeds if feed.get("url")]

    settings = get_settings()
    if settings.RSS_FEEDS_JSON:
        raw_cfg = settings.RSS_FEEDS_JSON.strip()
        if raw_cfg.startswith("["):
            parsed = json.loads(raw_cfg)
            return [dict(item) for item in parsed if isinstance(item, dict) and item.get("url")]
        return [
            {"name": f"Configured RSS {idx + 1}", "url": u.strip(), "language": "mr", "outlet": "RSS"}
            for idx, u in enumerate(raw_cfg.split(","))
            if u.strip()
        ]

    db_sources = (
        session.execute(
            select(SourceRegistry).where(
                SourceRegistry.is_active.is_(True),
                SourceRegistry.lane == SourceLane.LANE_3_SCRAPE_WEB,
            )
        )
        .scalars()
        .all()
    )
    rss_sources = [
        {
            "name": src.name,
            "url": src.base_url,
            "language": (src.config_json or {}).get("language", "mr"),
            "outlet": (src.config_json or {}).get("outlet", src.name),
            "source_id": str(src.id),
        }
        for src in db_sources
        if (src.config_json or {}).get("feed_type") == "rss"
    ]
    if rss_sources:
        return rss_sources

    return [dict(feed) for feed in DEFAULT_MAHARASHTRA_RSS_FEEDS]


def find_rss_source(session: Session, feed_config: Dict[str, Any]) -> Optional[SourceRegistry]:
    url = str(feed_config["url"]).strip()
    name = str(feed_config.get("name") or f"RSS: {url[:180]}")
    return (
        session.execute(select(SourceRegistry).where(SourceRegistry.base_url == url).limit(1)).scalar_one_or_none()
        or session.execute(select(SourceRegistry).where(SourceRegistry.name == name)).scalar_one_or_none()
    )


def _get_or_create_rss_source(session: Session, feed_config: Dict[str, Any]) -> SourceRegistry:
    existing = find_rss_source(session, feed_config)
    if existing:
        return existing

    url = str(feed_config["url"]).strip()
    name = str(feed_config.get("name") or f"RSS: {url[:180]}")
    source = SourceRegistry(
        id=uuid.uuid4(),
        name=name,
        lane=SourceLane.LANE_3_SCRAPE_WEB,
        base_url=url,
        config_json={
            "feed_type": "rss",
            "language": feed_config.get("language", "mr"),
            "outlet": feed_config.get("outlet", name),
        },
        is_active=True,
        poll_interval_sec=get_settings().RSS_POLL_INTERVAL_SECONDS,
    )
    session.add(source)
    session.flush()
    return source


def _load_existing_rss_dedup_keys(session: Session) -> tuple[set[str], set[str]]:
    rows = session.execute(
        select(RawEvent.payload_hash, RawEvent.raw_metadata).where(
            RawEvent.lane == SourceLane.LANE_3_SCRAPE_WEB
        )
    ).all()
    seen_hashes: set[str] = set()
    seen_urls: set[str] = set()
    for payload_hash, metadata in rows:
        if payload_hash:
            seen_hashes.add(payload_hash)
        if isinstance(metadata, dict):
            url_val = _canonical_url(str(metadata.get("url") or ""))
            url_hash = str(metadata.get("url_hash") or "")
            if url_val:
                seen_urls.add(url_val)
            if url_hash:
                seen_urls.add(url_hash)
    return seen_hashes, seen_urls


def _new_run(source: SourceRegistry) -> IngestionRun:
    return IngestionRun(
        id=uuid.uuid4(),
        source_id=source.id,
        status=IngestionRunStatus.STARTED,
        items_ingested=0,
        errors_count=0,
        started_at=datetime.now(timezone.utc),
    )


def _fail_run(session: Session, run: IngestionRun, url: str, exc: Exception) -> None:
    """Record a failed poll, warning only when the feed was not already failing."""
    from eureka.ingestion.feed_health import error_kind

    previous = session.scalar(
        select(IngestionRun.status)
        .where(IngestionRun.source_id == run.source_id, IngestionRun.id != run.id)
        .order_by(IngestionRun.started_at.desc())
        .limit(1)
    )
    kind = error_kind(exc)
    run.status = IngestionRunStatus.FAILED
    run.errors_count = 1
    run.error_log = {"error": str(exc), "kind": kind, "url": url}
    run.completed_at = datetime.now(timezone.utc)
    session.add(run)
    session.commit()
    level = logging.DEBUG if previous == IngestionRunStatus.FAILED else logging.WARNING
    logger.log(level, "RSS feed started failing (%s): %s: %s", kind, url, exc)


def ingest_rss_feed(
    session: Session,
    feed_config: Dict[str, Any],
    *,
    dispatch_pipeline: bool = True,
) -> Dict[str, Any]:
    """Fetch, parse, deduplicate, district-tag, and persist one RSS/Atom feed."""
    feed_url = str(feed_config["url"]).strip()
    source = _get_or_create_rss_source(session, feed_config)
    run = _new_run(source)
    session.add(run)
    session.flush()

    try:
        xml_text = fetch_rss_xml(feed_url)
        items = parse_rss_feed(
            xml_text,
            default_language=str(feed_config.get("language", "mr")),
            outlet=str(feed_config.get("outlet", source.name)),
            feed_url=feed_url,
        )
    except Exception as exc:
        _fail_run(session, run, feed_url, exc)
        return {
            "feed": source.name,
            "url": feed_url,
            "status": "failed",
            "error": str(exc),
            "ingested": 0,
            "duplicates_skipped": 0,
        }

    seen_hashes, seen_urls = _load_existing_rss_dedup_keys(session)
    persisted_ids: List[str] = []
    duplicates_skipped = 0

    for item in items:
        if (
            item.payload_hash in seen_hashes
            or item.url in seen_urls
            or item.url_hash in seen_urls
        ):
            duplicates_skipped += 1
            continue

        seen_hashes.add(item.payload_hash)
        if item.url:
            seen_urls.add(item.url)
        seen_urls.add(item.url_hash)

        raw_content = f"{item.title}\n\n{item.summary}".strip()
        raw_event = RawEvent(
            id=uuid.uuid4(),
            ingestion_run_id=run.id,
            source_id=source.id,
            lane=SourceLane.LANE_3_SCRAPE_WEB,
            payload_hash=item.payload_hash,
            raw_content=raw_content,
            raw_metadata={
                "ingested_via": "rss_connector",
                "title": item.title,
                "url": item.url,
                "url_hash": item.url_hash,
                "guid": item.guid,
                "outlet": item.outlet,
                "language": item.language,
                "published_at": item.published_at,
                "district_code": item.primary_district_code,
                "district_codes": item.district_codes,
            },
            ingested_at=datetime.now(timezone.utc),
        )
        session.add(raw_event)
        session.flush()
        persisted_ids.append(str(raw_event.id))

    run.status = IngestionRunStatus.COMPLETED
    run.items_ingested = len(persisted_ids)
    run.completed_at = datetime.now(timezone.utc)
    source.last_polled_at = datetime.now(timezone.utc)
    session.commit()

    dispatched_ids: List[str] = []
    if dispatch_pipeline and persisted_ids:
        from eureka.irf_binding.binding_tasks import normalize_and_bind_task

        for raw_id in persisted_ids:
            try:
                normalize_and_bind_task.delay(raw_id)
                dispatched_ids.append(raw_id)
            except Exception as exc:
                logger.warning("RSS downstream IRF dispatch failed for %s: %s", raw_id, exc)

    return {
        "feed": source.name,
        "url": feed_url,
        "status": "completed",
        "ingested": len(persisted_ids),
        "duplicates_skipped": duplicates_skipped,
        "raw_event_ids": persisted_ids,
        "dispatched_to_irf": len(dispatched_ids),
    }


def _ingest_or_record(session: Session, feed_config: Dict[str, Any]) -> Dict[str, Any]:
    """One feed that breaks while being saved must not stop the others."""
    try:
        return ingest_rss_feed(session, feed_config)
    except Exception as exc:
        session.rollback()
        url = str(feed_config["url"]).strip()
        try:
            _fail_run(session, _new_run(_get_or_create_rss_source(session, feed_config)), url, exc)
        except Exception as record_exc:
            session.rollback()
            logger.warning("RSS feed failure could not be recorded for %s: %s; %s", url, exc, record_exc)
        return {"url": url, "status": "failed", "error": str(exc), "ingested": 0, "duplicates_skipped": 0}


@celery_app.task(
    bind=True,
    name="eureka.ingestion.rss_connector.poll_rss_feeds_task",
    max_retries=3,
    default_retry_delay=15,
)
def poll_rss_feeds_task(
    self,
    feeds: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Scheduled Celery task polling configured Maharashtra RSS/Atom feeds."""
    with sync_db_context() as session:
        feed_list = resolve_configured_rss_feeds(session, explicit_feeds=feeds)
        results = [_ingest_or_record(session, feed_cfg) for feed_cfg in feed_list]

    total_ingested = sum(item.get("ingested", 0) for item in results)
    total_skipped = sum(item.get("duplicates_skipped", 0) for item in results)
    return {
        "status": "completed",
        "feeds_polled": len(results),
        "total_ingested": total_ingested,
        "duplicates_skipped": total_skipped,
        "results": results,
    }
