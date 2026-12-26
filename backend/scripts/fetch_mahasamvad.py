"""Download official DGIPR releases from the Mahasamvad archive to a JSON Lines file.

Uses only the standard library, so it can run on a host outside the backend containers.

    python fetch_mahasamvad.py releases.jsonl --after 2026-11-01 --before 2026-12-01

Running it again continues after the last page saved for the same dates.
"""

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://mahasamvad.in/wp-json/wp/v2/posts"
FIELDS = "id,date_gmt,link,title,content,categories"
PAGE_SIZE = 100


def fetch_page(page: int, after: str, before: str, attempts: int = 4) -> tuple[list, int]:
    query = urllib.parse.urlencode({
        "per_page": PAGE_SIZE, "page": page, "order": "asc", "orderby": "date", "_fields": FIELDS,
        "after": f"{after}T00:00:00", "before": f"{before}T00:00:00",
    })
    request = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": "Mozilla/5.0 (compatible; archive-import)"})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response), int(response.headers["X-WP-TotalPages"])
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == attempts:
                raise
            time.sleep(10 * attempt)
    raise AssertionError("unreachable")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    parser.add_argument("--after", required=True, help="First day, YYYY-MM-DD")
    parser.add_argument("--before", required=True, help="Day after the last one, YYYY-MM-DD")
    parser.add_argument("--delay", type=float, default=2.0, help="Seconds between requests")
    args = parser.parse_args()

    progress = args.output.with_suffix(".progress")
    window = f"{args.after}..{args.before}"
    page = 1
    if progress.exists():
        saved_window, saved_page = progress.read_text().split()
        if saved_window != window:
            parser.error(f"{args.output} holds {saved_window}. Use another file for {window}.")
        page = int(saved_page) + 1

    total = page
    while page <= total:
        posts, total = fetch_page(page, args.after, args.before)
        with args.output.open("a", encoding="utf-8") as output:
            for post in posts:
                output.write(json.dumps(post, ensure_ascii=False) + "\n")
        progress.write_text(f"{window} {page}")
        print(f"page {page}/{total}", flush=True)
        page += 1
        time.sleep(args.delay)


if __name__ == "__main__":
    main()
