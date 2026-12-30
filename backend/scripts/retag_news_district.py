"""Set the district of collected news again. Dry run unless --apply; --restore puts the saved districts back.

Run in a container that can reach the database:
    python scripts/retag_news_district.py --saved /tmp/district_before.json --apply
"""

import argparse
import json
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from sqlalchemy import select

from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.ingestion.district_tagger import locate_story
from eureka.models.enums import AggregateType, OutboxEventStatus, VerificationStatus
from eureka.models.orm import MAHASAMVAD_BINDING, CanonicalEvent, EventSourceLink, NormalizedRecord, OutboxEvent, RawEvent

NAMES = {row[0]: row[2] for row in DISTRICTS}
Places = Dict[str, List[Optional[str]]]


def changes(session) -> Places:
    """Story id to its new district and name, where it differs. Verified stories keep the officer's choice."""
    rows = session.execute(
        select(CanonicalEvent.id, CanonicalEvent.title, CanonicalEvent.summary, CanonicalEvent.district_code, RawEvent.raw_metadata)
        .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(
            RawEvent.raw_metadata["ingested_via"].as_string() == "rss_connector", EventSourceLink.bound_by != MAHASAMVAD_BINDING,
            CanonicalEvent.verification_status == VerificationStatus.UNVERIFIED.value,
        )
        .order_by(NormalizedRecord.normalized_timestamp, NormalizedRecord.id)
    )
    found: Places = {}
    seen = set()
    for event_id, title, summary, current, metadata in rows:
        if event_id in seen:
            continue
        seen.add(event_id)
        codes = locate_story(title, summary or "", metadata.get("url") or "")
        code = codes[0] if len(codes) == 1 else None
        if code != current:
            found[str(event_id)] = [code, NAMES[code] if code else "Maharashtra"]
    return found


def write(session, places: Places) -> None:
    """Store the districts and tell the graph."""
    now = datetime.now(timezone.utc)
    for event in session.scalars(select(CanonicalEvent).where(CanonicalEvent.id.in_([uuid.UUID(key) for key in places]))):
        event.district_code, event.district_name = places[str(event.id)]
        session.add(OutboxEvent(
            id=uuid.uuid4(), aggregate_type=AggregateType.CANONICAL_EVENT, aggregate_id=str(event.id), event_type="UPDATED",
            payload={"district_code": event.district_code, "district_name": event.district_name, "replace_district": True},
            status=OutboxEventStatus.PENDING, created_at=now,
        ))
    session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saved", type=Path, required=True, help="File that keeps the old districts")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    with sync_db_context() as session:
        if args.restore:
            places = json.loads(args.saved.read_text(encoding="utf-8"))
            write(session, places)
            print(f"Restored {len(places)} districts.")
            return
        places = changes(session)
        before = {
            str(event_id): [code, name]
            for event_id, code, name in session.execute(
                select(CanonicalEvent.id, CanonicalEvent.district_code, CanonicalEvent.district_name)
                .where(CanonicalEvent.id.in_([uuid.UUID(key) for key in places]))
            )
        }
        kinds = Counter(
            "gets a district" if before[key][0] is None else "becomes statewide" if place[0] is None else "moves to another district"
            for key, place in places.items()
        )
        print(f"{len(places)} stories change: {dict(kinds)}")
        if args.apply:
            with args.saved.open("x", encoding="utf-8") as file:
                json.dump(before, file)
            write(session, places)
            print(f"Done. Old districts are in {args.saved}.")
        else:
            print("Nothing was written. Add --apply to do it.")


if __name__ == "__main__":
    main()
