"""Tag the tone of collected news again. Dry run unless --apply; --restore puts the saved tags back.

Run in a container that can reach the database and Redis:
    python scripts/retag_news_tone.py --saved /tmp/tone_before.json --apply
"""

import argparse
import json
import uuid
from pathlib import Path

from sqlalchemy import select

from eureka.core.database import sync_db_context
from eureka.models.orm import MAHASAMVAD_BINDING, CanonicalEvent, EventSourceLink, NormalizedRecord, RawEvent


def current_tags(session) -> dict:
    """Tone of each collected story. Releases and sample events are left alone."""
    rows = session.execute(
        select(CanonicalEvent.id, CanonicalEvent.sentiment_label, CanonicalEvent.sentiment_score)
        .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(
            CanonicalEvent.sentiment_label.is_not(None), EventSourceLink.bound_by != MAHASAMVAD_BINDING,
            RawEvent.raw_metadata["ingested_via"].as_string() == "rss_connector",
        )
    )
    return {str(event_id): [label, score] for event_id, label, score in rows}


def retag(saved: Path) -> int:
    from eureka.processor.muril_tasks import process_muril_sentiment_task

    with sync_db_context() as session:
        tags = current_tags(session)
    with saved.open("x", encoding="utf-8") as file:
        json.dump(tags, file)
    for event_id in tags:
        process_muril_sentiment_task.delay(event_id)
    return len(tags)


def restore(saved: Path) -> int:
    tags = json.loads(saved.read_text(encoding="utf-8"))
    with sync_db_context() as session:
        for event in session.scalars(select(CanonicalEvent).where(CanonicalEvent.id.in_([uuid.UUID(event_id) for event_id in tags]))):
            event.sentiment_label, event.sentiment_score = tags[str(event.id)]
        session.commit()
    return len(tags)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saved", type=Path, required=True, help="File that keeps the old tags")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    if args.restore:
        print(f"Restored {restore(args.saved)} tags.")
    elif args.apply:
        print(f"Queued {retag(args.saved)} stories. Old tags are in {args.saved}.")
    else:
        with sync_db_context() as session:
            print(f"Would tag {len(current_tags(session))} stories again. Add --apply to do it.")


if __name__ == "__main__":
    main()
