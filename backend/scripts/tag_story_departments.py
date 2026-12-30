"""Tag older stories with departments and schemes, a small batch at a time. Dry run unless --apply.

Each batch is saved before the next, and tagged stories are skipped, so running it again continues where it stopped.
    python scripts/tag_story_departments.py --since 2026-11-01 --apply
"""

import argparse
import time
from collections import Counter
from datetime import datetime, timezone

from eureka.core.database import sync_db_context
from eureka.departments.tasks import tag_batch


def run(since: datetime, batch: int, apply: bool = False, pause: float = 0.0) -> Counter:
    total: Counter = Counter()
    stories = 0
    while True:
        with sync_db_context() as session:
            result = tag_batch(session, since, batch, offset=0 if apply else stories, dry_run=not apply)
            if apply:
                session.commit()
        if not result["stories"]:
            return total
        stories += result["stories"]
        total["stories"] += result["stories"]
        total.update(result["found"])
        print(f"{stories} stories {'tagged' if apply else 'read'}", flush=True)
        time.sleep(pause)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, type=lambda day: datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc), help="First day, YYYY-MM-DD")
    parser.add_argument("--batch", type=int, default=200, choices=range(1, 1001), metavar="1-1000")
    parser.add_argument("--pause", type=float, default=0.5, help="Seconds between batches")
    parser.add_argument("--apply", action="store_true", help="Save the tags")
    args = parser.parse_args()
    for name, count in run(args.since, args.batch, args.apply, args.pause).most_common():
        print(f"{name}: {count}")


if __name__ == "__main__":
    main()
