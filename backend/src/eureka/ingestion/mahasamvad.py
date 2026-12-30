"""DGIPR's official releases from the Mahasamvad portal, stored as source-approved events.

A release already stored is skipped. Scores are not affected.
"""

import hashlib
import html
import json
import logging
import re
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

import httpx
from sqlalchemy import String, cast, delete, func, or_, select, text
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, IngestionRunStatus, SourceLane, VerificationStatus
from eureka.models.orm import (
    MAHASAMVAD_BINDING, BindingDecision, CanonicalEvent, EntityMention, EventSourceLink, ExtractedRelation,
    FactCheckTicket, HumanReviewAction, IngestionRun, NormalizedRecord, OutboxEvent, RawEvent, SourceRegistry,
)
from eureka.processor.onnx_muril import detect_text_language

logger = logging.getLogger(__name__)

API_URL = "https://mahasamvad.in/wp-json/wp/v2/posts"
SOURCE_NAME = "Mahasamvad archive (DGIPR)"
APPROVED_BY = MAHASAMVAD_BINDING
BATCH_SIZE = 200
SUMMARY_LENGTH = 4000

# District desks on the portal. Division desks share some of these names, so ids are used.
CATEGORY_DISTRICTS = {
    224: "MH-04", 225: "MH-03", 226: "MH-05", 227: "MH-06", 230: "MH-10", 231: "MH-12", 232: "MH-11",
    234: "MH-08", 235: "MH-07", 236: "MH-09", 238: "MH-17", 240: "MH-18", 241: "MH-20", 243: "MH-21",
    244: "MH-25", 245: "MH-23", 246: "MH-22", 247: "MH-24", 249: "MH-13", 250: "MH-15", 251: "MH-14",
    252: "MH-19", 254: "MH-26", 255: "MH-29", 256: "MH-30", 257: "MH-28", 258: "MH-27", 261: "MH-31",
    262: "MH-32", 263: "MH-36", 264: "MH-35", 265: "MH-33", 266: "MH-34", 275: "MH-16",
}
_NAMES = {code: name_en for code, _division, name_en, *_ in DISTRICTS}
_MR_SUFFIX = "(?:ातील|मधील|मध्ये|च्या|साठी|येथील|येथे|ात|चे|चा|ची|ला|ने)?"
# "कोल्हापूर विभाग" is a division and "मुंबई-पुणे" is two places, so neither names one district.
# Mumbai in a headline usually means the state government, so it does not decide the district.
_TITLE_PATTERNS = [
    (code, re.compile(rf"(?<![\u0900-\u097F-]){re.escape(name_mr)}{_MR_SUFFIX}(?![\u0900-\u097F-]|\s+विभाग)"))
    for code, _division, _name_en, name_mr, *_ in DISTRICTS if code not in ("MH-01", "MH-02")
]


def plain_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|h\d)>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup)).replace("\xa0", " ").replace("\x00", "")
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def release_district(categories: list[int], title: str) -> Optional[str]:
    """The desk that published it, or else the only district its headline names. Never a guess."""
    codes = {CATEGORY_DISTRICTS[c] for c in categories if c in CATEGORY_DISTRICTS}
    if not codes:
        codes = {code for code, pattern in _TITLE_PATTERNS if pattern.search(title)}
    return codes.pop() if len(codes) == 1 else None


def parse_release(post: dict[str, Any]) -> Optional[dict[str, Any]]:
    title = plain_text(post["title"]["rendered"]).replace("\n", " ")
    body = plain_text(post["content"]["rendered"])
    if not title or not body:
        return None
    return {
        "post_id": post["id"],
        "url": post["link"],
        "title": title[:500],
        "body": body,
        "published": datetime.fromisoformat(post["date_gmt"]).replace(tzinfo=timezone.utc),
        "district": release_district(post["categories"], title),
        "categories": post["categories"],
        "hash": hashlib.sha256(f"{title}\n{body}".encode()).hexdigest(),
    }


def read_releases(path: Path, counts: Counter) -> Iterator[dict[str, Any]]:
    seen: set[str] = set()
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            counts["read"] += 1
            release = parse_release(json.loads(line))
            if release is None:
                counts["empty"] += 1
            elif release["hash"] in seen:
                counts["duplicate"] += 1
            else:
                seen.add(release["hash"])
                yield release


def _records(release: dict[str, Any], run: IngestionRun) -> list[Any]:
    detected = detect_text_language(f"{release['title']} {release['body'][:500]}")
    language = DetectedLanguage(detected) if detected in ("mr", "hi", "en") else DetectedLanguage.OTHER
    published = release["published"]
    raw = RawEvent(
        id=uuid.uuid4(), ingestion_run_id=run.id, source_id=run.source_id, lane=SourceLane.LANE_2_API_PORTAL,
        payload_hash=release["hash"], raw_content=f"{release['title']}\n\n{release['body']}",
        raw_metadata={
            "ingested_via": "mahasamvad", "title": release["title"], "url": release["url"],
            "outlet": "Mahasamvad", "post_id": release["post_id"], "categories": release["categories"],
            "published_at": published.isoformat(), "district_code": release["district"], "language": language.value,
        },
    )
    normalized = NormalizedRecord(
        id=uuid.uuid4(), raw_event_id=raw.id, title=release["title"], cleaned_text=release["body"],
        detected_language=language, script="Latin" if language == DetectedLanguage.ENGLISH else "Devanagari",
        normalized_timestamp=published, entities={"district_code": release["district"]}, claims=[],
    )
    event = CanonicalEvent(
        id=uuid.uuid4(), title=release["title"], summary=release["body"][:SUMMARY_LENGTH], primary_language=language,
        district_code=release["district"], district_name=_NAMES.get(release["district"]),
        status=CanonicalEventStatus.APPROVED, verification_status=VerificationStatus.VERIFIED,
        # Copilot shows this as the evidence date, so an old release must not look new.
        first_detected_at=published, last_updated_at=published,
    )
    link = EventSourceLink(
        canonical_event_id=event.id, normalized_record_id=normalized.id, similarity_score=1.0, bound_by=APPROVED_BY,
    )
    return [raw, normalized, event, link]


def store_releases(releases: Iterable[dict[str, Any]], counts: Counter, apply: bool = True) -> Counter:
    """Add releases not stored yet. An edited release keeps the version stored first."""
    with sync_db_context() as session:
        source = session.scalar(select(SourceRegistry).where(SourceRegistry.name == SOURCE_NAME))
        stored: set[str] = set()
        if source:
            rows = session.execute(select(RawEvent.payload_hash, RawEvent.raw_metadata).where(RawEvent.source_id == source.id))
            stored = {key for payload_hash, metadata in rows for key in (payload_hash, metadata["url"])}
        run = None
        for release in releases:
            if release["hash"] in stored or release["url"] in stored:
                counts["already stored"] += 1
                continue
            stored.update((release["hash"], release["url"]))
            counts["new"] += 1
            counts[f"district {release['district'] or 'none'}"] += 1
            if not apply:
                continue
            if run is None:
                run = _start_run(session, source)
            for record in _records(release, run):
                session.add(record)
                session.flush()
            if counts["new"] % BATCH_SIZE == 0:
                session.commit()
        if run is not None:
            run.status = IngestionRunStatus.COMPLETED
            run.items_ingested = counts["new"]
            run.completed_at = datetime.now(timezone.utc)
            session.commit()
    return counts


def _start_run(session: Session, source: Optional[SourceRegistry]) -> IngestionRun:
    if source is None:
        source = SourceRegistry(
            id=uuid.uuid4(), name=SOURCE_NAME, lane=SourceLane.LANE_2_API_PORTAL,
            base_url="https://mahasamvad.in/", config_json={}, is_active=False,
        )
        session.add(source)
        session.flush()
    run = IngestionRun(id=uuid.uuid4(), source_id=source.id, status=IngestionRunStatus.IN_PROGRESS)
    session.add(run)
    session.commit()
    logger.info("Mahasamvad import run %s", run.id)
    return run


def import_file(path: Path, apply: bool) -> Counter:
    counts: Counter = Counter()
    return store_releases(read_releases(path, counts), counts, apply)


def _check_dependencies(session: Session, records, events) -> None:
    """Reject both FK dependencies and source references stored without foreign keys."""
    ids = records.union_all(events).subquery()
    source_ids = select(cast(ids.c.id, String))

    def references(column):
        # SQLite stores UUIDs without hyphens, whereas extraction stores str(uuid).
        if session.get_bind().dialect.name == "sqlite":
            column = func.replace(column, "-", "")
        return column.in_(source_ids)

    for model, condition in (
        (FactCheckTicket, FactCheckTicket.canonical_event_id.in_(events)),
        (BindingDecision, or_(BindingDecision.normalized_record_id.in_(records),
                              BindingDecision.canonical_event_id.in_(events))),
        (HumanReviewAction, HumanReviewAction.entity_id.in_(select(ids.c.id))),
        (OutboxEvent, references(OutboxEvent.aggregate_id)),
        (EntityMention, references(EntityMention.source_id)),
        (ExtractedRelation, references(ExtractedRelation.source_id)),
    ):
        if session.scalar(select(model.id).where(condition).limit(1)) is not None:
            raise ValueError(f"Rollback refused: dependent rows in {model.__tablename__}.")


def remove_run(run_id: uuid.UUID, apply: bool) -> int:
    """Remove only a complete, exclusively owned import in a single transaction."""
    with sync_db_context() as session:
        if apply and session.get_bind().dialect.name == "sqlite":
            connection = session.connection()
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
        source_id = session.scalar(select(SourceRegistry.id).where(SourceRegistry.name == SOURCE_NAME))
        run = session.get(IngestionRun, run_id, with_for_update=apply)
        if source_id is None or run is None or run.source_id != source_id:
            raise ValueError(f"{run_id} is not a Mahasamvad import.")
        if run.status != IngestionRunStatus.COMPLETED or run.items_ingested <= 0:
            raise ValueError("Rollback refused: import is incomplete.")

        # Lock both endpoints and the original links before checking for additional FK references.
        owned = (
            select(RawEvent.id, NormalizedRecord.id, EventSourceLink.id, CanonicalEvent.id)
            .join(NormalizedRecord, NormalizedRecord.raw_event_id == RawEvent.id)
            .join(EventSourceLink, EventSourceLink.normalized_record_id == NormalizedRecord.id)
            .join(CanonicalEvent, CanonicalEvent.id == EventSourceLink.canonical_event_id)
            .where(RawEvent.ingestion_run_id == run_id, RawEvent.source_id == source_id,
                   RawEvent.raw_metadata["ingested_via"].as_string() == "mahasamvad",
                   EventSourceLink.bound_by == APPROVED_BY)
        )
        rows = session.execute(owned.with_for_update() if apply else owned).all()
        expected = run.items_ingested
        raw_ids = select(RawEvent.id).where(RawEvent.ingestion_run_id == run_id)
        if (len(rows) != expected or any(len(set(column)) != expected for column in zip(*rows))
                or session.scalar(select(func.count()).select_from(raw_ids.subquery())) != expected):
            raise ValueError("Rollback refused: missing, changed or ambiguous import records.")

        records = select(NormalizedRecord.id).join(RawEvent).where(RawEvent.ingestion_run_id == run_id)
        events = select(EventSourceLink.canonical_event_id.label("id")).where(
            EventSourceLink.normalized_record_id.in_(records), EventSourceLink.bound_by == APPROVED_BY
        )
        linked = or_(EventSourceLink.normalized_record_id.in_(records), EventSourceLink.canonical_event_id.in_(events))
        if session.scalar(select(func.count()).select_from(EventSourceLink).where(linked)) != expected:
            raise ValueError("Rollback refused: additional source links exist.")

        if apply and session.get_bind().dialect.name == "postgresql":
            # These references lack FK locks. Refuse a busy table instead of racing a writer.
            session.execute(text("LOCK TABLE human_review_actions, outbox_events, entity_mentions, "
                                 "extracted_relations IN SHARE MODE NOWAIT"))
        _check_dependencies(session, records, events)
        if apply:
            for start in range(0, expected, BATCH_SIZE):
                raw, normalized, links, canonical = zip(*rows[start:start + BATCH_SIZE])
                for model, keys in ((EventSourceLink, links), (CanonicalEvent, canonical),
                                    (NormalizedRecord, normalized), (RawEvent, raw)):
                    result = session.execute(delete(model).where(model.id.in_(keys)))
                    if result.rowcount != len(keys):
                        raise ValueError("Rollback refused: import changed during removal.")
            session.execute(delete(IngestionRun).where(IngestionRun.id == run_id))
            session.commit()
        return expected


def fetch_recent(days: int) -> list[dict[str, Any]]:
    """Releases the portal published in the last few days, oldest first."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    params = {
        "per_page": 100, "order": "asc", "orderby": "date", "after": since.strftime("%Y-%m-%dT%H:%M:%S"),
        "_fields": "id,date_gmt,link,title,content,categories",
    }
    posts: list[dict[str, Any]] = []
    with httpx.Client(timeout=60.0, headers={"User-Agent": "Mozilla/5.0 (compatible; archive-import)"}) as client:
        page = pages = 1
        while page <= pages:
            response = client.get(API_URL, params={**params, "page": page})
            response.raise_for_status()
            posts += response.json()
            pages = int(response.headers["X-WP-TotalPages"])
            page += 1
    return posts


@celery_app.task(
    name="eureka.ingestion.mahasamvad.poll_mahasamvad_task",
    autoretry_for=(httpx.HTTPError,), max_retries=3, default_retry_delay=300,
)
def poll_mahasamvad_task(days: int = 7) -> dict[str, int]:
    """Add releases published since the last poll. The overlap covers missed days."""
    posts = fetch_recent(days)
    releases = [release for release in map(parse_release, posts) if release]
    counts = store_releases(releases, Counter(read=len(posts)))
    return {key: counts[key] for key in ("read", "new", "already stored")}
