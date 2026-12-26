"""Load releases saved by fetch_mahasamvad.py as source-approved events.

    python import_mahasamvad.py releases.jsonl            report only
    python import_mahasamvad.py releases.jsonl --apply    write to the configured database
    python import_mahasamvad.py --remove RUN_ID --apply   undo one import

Releases already stored are skipped, so a second run adds nothing. Scores are not affected.
"""

import argparse
import hashlib
import html
import json
import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from sqlalchemy import delete, select

from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, IngestionRunStatus, SourceLane, VerificationStatus
from eureka.models.orm import CanonicalEvent, EventSourceLink, IngestionRun, NormalizedRecord, RawEvent, SourceRegistry
from eureka.processor.onnx_muril import detect_text_language

SOURCE_NAME = "Mahasamvad archive (DGIPR)"
APPROVED_BY = "source-approved:mahasamvad"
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
            "ingested_via": "import_mahasamvad", "title": release["title"], "url": release["url"],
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


def import_releases(path: Path, apply: bool) -> Counter:
    counts: Counter = Counter()
    with sync_db_context() as session:
        source = session.scalar(select(SourceRegistry).where(SourceRegistry.name == SOURCE_NAME))
        stored = set(session.scalars(select(RawEvent.payload_hash).where(RawEvent.source_id == source.id))) if source else set()
        run = None
        if apply:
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
            print(f"run {run.id}")

        for release in read_releases(path, counts):
            if release["hash"] in stored:
                counts["already stored"] += 1
                continue
            counts["new"] += 1
            counts[f"district {release['district'] or 'none'}"] += 1
            if run is None:
                continue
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


def remove_run(run_id: uuid.UUID, apply: bool) -> int:
    """Delete what one import added, and nothing else."""
    with sync_db_context() as session:
        source_id = session.scalar(select(SourceRegistry.id).where(SourceRegistry.name == SOURCE_NAME))
        run = session.get(IngestionRun, run_id)
        if run is None or run.source_id != source_id:
            raise SystemExit(f"{run_id} is not a Mahasamvad import.")
        records = select(NormalizedRecord.id).join(RawEvent).where(RawEvent.ingestion_run_id == run_id)
        events = select(EventSourceLink.canonical_event_id).where(
            EventSourceLink.normalized_record_id.in_(records), EventSourceLink.bound_by == APPROVED_BY
        )
        ids = list(session.scalars(events))
        if apply:
            for start in range(0, len(ids), BATCH_SIZE):
                batch = ids[start:start + BATCH_SIZE]
                session.execute(delete(EventSourceLink).where(EventSourceLink.canonical_event_id.in_(batch)))
                session.execute(delete(CanonicalEvent).where(CanonicalEvent.id.in_(batch)))
            raw_ids = select(RawEvent.id).where(RawEvent.ingestion_run_id == run_id)
            session.execute(delete(NormalizedRecord).where(NormalizedRecord.raw_event_id.in_(raw_ids)))
            session.execute(delete(RawEvent).where(RawEvent.ingestion_run_id == run_id))
            session.execute(delete(IngestionRun).where(IngestionRun.id == run_id))
            session.commit()
        return len(ids)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("releases", type=Path, nargs="?")
    parser.add_argument("--remove", type=uuid.UUID, metavar="RUN_ID")
    parser.add_argument("--apply", action="store_true", help="Write the changes")
    args = parser.parse_args()
    if bool(args.releases) == bool(args.remove):
        parser.error("Give either a releases file or --remove RUN_ID.")
    if args.remove:
        print(f"{remove_run(args.remove, args.apply)} events {'removed' if args.apply else 'would be removed'}")
        return
    for name, count in sorted(import_releases(args.releases, args.apply).items()):
        print(f"{name}: {count}")
    print("Saved." if args.apply else "Nothing was written. Add --apply to save.")


if __name__ == "__main__":
    main()
