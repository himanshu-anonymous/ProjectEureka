"""Fill media_event_totals from media_events once, then keep it current with triggers.

This reads all of media_events and blocks writes to it until it commits, so on production it needs
approval and a quiet period. Run without --apply to see the row estimate and change nothing.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import text  # noqa: E402

from eureka.core.database import sync_engine  # noqa: E402

BACKFILL = """
INSERT INTO media_event_totals (district, event_type, records, fast, resolved, sentiment_sum, sentiment_rows)
SELECT coalesce(district, ''), coalesce(event_type, ''), count(*),
       count(*) FILTER (WHERE turnaround_time_mins <= 60),
       count(*) FILTER (WHERE crisis_resolved),
       coalesce(sum(sentiment_score), 0), count(sentiment_score)
FROM media_events GROUP BY 1, 2
"""

TRIGGERS = {
    "INSERT": "REFERENCING NEW TABLE AS new_rows",
    "UPDATE": "REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows",
    "DELETE": "REFERENCING OLD TABLE AS old_rows",
    "TRUNCATE": "",
}


def backfill(connection) -> int:
    """Rebuild the totals and attach the triggers inside the caller's transaction."""
    connection.execute(text("SET LOCAL lock_timeout = '10s'"))
    connection.execute(text("LOCK TABLE media_events IN SHARE ROW EXCLUSIVE MODE"))
    connection.execute(text("DELETE FROM media_event_totals"))
    connection.execute(text(BACKFILL))
    for operation, tables in TRIGGERS.items():
        name = f"media_event_totals_{operation.lower()}"
        connection.execute(text(f"DROP TRIGGER IF EXISTS {name} ON media_events"))
        connection.execute(
            text(
                f"CREATE TRIGGER {name} AFTER {operation} ON media_events {tables} "
                "FOR EACH STATEMENT EXECUTE FUNCTION apply_media_event_totals()"
            )
        )
    return connection.scalar(text("SELECT coalesce(sum(records), 0) FROM media_event_totals"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="read media_events and write the totals")
    args = parser.parse_args()
    if sync_engine.dialect.name != "postgresql":
        print("This script needs PostgreSQL.")
        return 1
    if not args.apply:
        with sync_engine.connect() as connection:
            estimate = connection.scalar(
                text("SELECT reltuples::bigint FROM pg_class WHERE oid = to_regclass('media_events')")
            )
        print(f"media_events holds about {estimate} rows. Nothing was changed. Use --apply to backfill.")
        return 0
    started = time.monotonic()
    with sync_engine.begin() as connection:
        rows = backfill(connection)
    print(f"Totals cover {rows} rows ({time.monotonic() - started:.1f}s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
