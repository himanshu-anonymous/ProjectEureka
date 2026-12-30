"""Stores one claim, from a fact-check site or an officer, with the record of where it came from."""

import re
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from eureka.core.reference_data import DISTRICTS
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, VerificationStatus
from eureka.models.orm import CanonicalEvent, EventSourceLink, IngestionRun, NormalizedRecord, RawEvent

_DISTRICT_NAMES = {code: name_en for code, _division, name_en, *_ in DISTRICTS}
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")


def store_claim(
    session: Session, run: IngestionRun, binding: str, title: str, summary: str, now: datetime, *, metadata: dict[str, Any],
    verification_status: VerificationStatus, payload_hash: str, published: Optional[datetime] = None,
    district: Optional[str] = None, event: Optional[CanonicalEvent] = None,
) -> CanonicalEvent:
    """Add the claim, or add a source to an event that already holds it. The caller commits."""
    published = published or now
    devanagari = bool(_DEVANAGARI.search(title))
    known = {"mr": DetectedLanguage.MARATHI, "hi": DetectedLanguage.HINDI, "en": DetectedLanguage.ENGLISH}
    language = known.get(metadata.get("language") or ("mr" if devanagari else "en"), DetectedLanguage.OTHER)
    raw = RawEvent(
        id=uuid.uuid4(), ingestion_run_id=run.id, source_id=run.source_id, lane=run.source.lane, payload_hash=payload_hash,
        raw_content=f"{title}\n\n{summary}",
        raw_metadata={**metadata, "title": title, "published_at": published.isoformat(), "district_code": district}, ingested_at=now,
    )
    record = NormalizedRecord(
        id=uuid.uuid4(), raw_event_id=raw.id, title=title[:500], cleaned_text=summary, detected_language=language,
        script="Devanagari" if devanagari else "Latin", normalized_timestamp=published, entities={"district_code": district}, claims=[],
    )
    rows: list[Any] = [raw, record]
    if event is None:
        event = CanonicalEvent(
            id=uuid.uuid4(), title=title[:500], summary=summary, primary_language=language,
            district_code=district, district_name=_DISTRICT_NAMES.get(district), status=CanonicalEventStatus.PENDING_REVIEW,
            verification_status=verification_status, first_detected_at=now, last_updated_at=now,
        )
        rows.append(event)
    rows.append(EventSourceLink(
        canonical_event_id=event.id, normalized_record_id=record.id, similarity_score=1.0, bound_by=binding,
    ))
    for row in rows:
        session.add(row)
        session.flush()
    return event
