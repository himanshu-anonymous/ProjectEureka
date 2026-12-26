"""Load releases saved by fetch_mahasamvad.py as source-approved events.

    python import_mahasamvad.py releases.jsonl            report only
    python import_mahasamvad.py releases.jsonl --apply    write to the configured database
    python import_mahasamvad.py --remove RUN_ID           check rollback eligibility
    python import_mahasamvad.py --remove RUN_ID --apply   undo one import
"""

import argparse
import logging
import uuid
from pathlib import Path

from eureka.ingestion.mahasamvad import import_file, remove_run


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("releases", type=Path, nargs="?")
    parser.add_argument("--remove", type=uuid.UUID, metavar="RUN_ID")
    parser.add_argument("--apply", action="store_true", help="Write the changes")
    args = parser.parse_args()
    if bool(args.releases) == bool(args.remove):
        parser.error("Give either a releases file or --remove RUN_ID.")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.remove:
        try:
            count = remove_run(args.remove, args.apply)
        except ValueError as exc:
            parser.error(str(exc))
        print(f"{count} events {'removed' if args.apply else 'would be removed'}")
        return
    for name, count in sorted(import_file(args.releases, args.apply).items()):
        print(f"{name}: {count}")
    print("Saved." if args.apply else "Nothing was written. Add --apply to save.")


if __name__ == "__main__":
    main()
