"""Selective, bounded Newspaper preview maintenance utility (Phase 5C.2).

Recovers missing or invalid display previews from already-verified original page images
without enqueueing OCR jobs, rerendering PDFs, altering page status/OCR text, or
performing unrestricted whole-corpus backfill.

Usage:
    python -m eureka.newspaper.previews generate-previews --edition <edition_id> [--page <n>] [--limit 12] [--dry-run] [--overwrite]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from dataclasses import asdict, dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.core.database import sync_db_context
from eureka.newspaper.models import NewspaperEdition, NewspaperPage
from eureka.newspaper.rendering import (
    PREVIEW_DEFAULT_MAX_SIDE_PX,
    PREVIEW_DEFAULT_QUALITY,
    PREVIEW_MIN_SOURCE_SIDE_PX,
    generate_and_store_page_preview,
    is_valid_webp_preview_bytes,
)
from eureka.newspaper.repositories import require_newspaper_pipeline_enabled
from eureka.newspaper.storage import (
    LocalNewspaperStorage,
    NewspaperStorageError,
    build_page_preview_key,
)

logger = logging.getLogger("eureka.newspaper.previews")

MAX_BACKFILL_LIMIT = 100


@dataclass(frozen=True)
class PreviewBackfillItem:
    """Sanitized per-page outcome reported by selective preview backfill."""

    page_id: str
    physical_page_number: int
    action: str  # "generated" | "skipped_valid" | "would_generate" | "would_regenerate_invalid" | "skipped_below_threshold" | "skipped_missing_original_meta" | "failed"
    reason: Optional[str] = None
    preview_bytes: Optional[int] = None
    preview_width_px: Optional[int] = None
    preview_height_px: Optional[int] = None


@dataclass(frozen=True)
class PreviewBackfillSummary:
    """Bounded summary returned by `backfill_edition_previews`."""

    edition_id: str
    dry_run: bool
    inspected: int
    generated: int
    skipped_valid: int
    skipped_below_threshold: int
    skipped_missing_original_meta: int
    failed: int
    would_generate: int
    items: Tuple[PreviewBackfillItem, ...] = ()


def backfill_edition_previews(
    session: Session,
    storage: LocalNewspaperStorage,
    *,
    edition_id: uuid.UUID,
    page_number: Optional[int] = None,
    limit: int = 12,
    max_side_px: int = PREVIEW_DEFAULT_MAX_SIDE_PX,
    quality: int = PREVIEW_DEFAULT_QUALITY,
    min_source_side_px: int = PREVIEW_MIN_SOURCE_SIDE_PX,
    overwrite: bool = False,
    dry_run: bool = False,
    settings: Optional[Settings] = None,
) -> PreviewBackfillSummary:
    """Sequentially inspect/generate missing or invalid previews for one edition cleanly.

    Guarantees:
    - Explicit edition selection required (`edition_id`).
    - Strictly bounded page count (`1 <= limit <= MAX_BACKFILL_LIMIT`).
    - Verifies original asset existence and SHA-256 before generating a preview.
    - Never modifies `newspaper_pages.status`, `ocr_text`, or `newspaper_job_outbox`.
    """
    require_newspaper_pipeline_enabled(settings)
    if limit < 1 or limit > MAX_BACKFILL_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_BACKFILL_LIMIT}, got {limit}.")
    if page_number is not None and page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}.")

    edition = session.get(NewspaperEdition, edition_id)
    if edition is None:
        raise ValueError(f"NewspaperEdition {edition_id} not found.")

    stmt = (
        select(NewspaperPage)
        .where(NewspaperPage.edition_id == edition_id)
        .order_by(NewspaperPage.page_number.asc())
    )
    if page_number is not None:
        stmt = stmt.where(NewspaperPage.page_number == page_number)
    stmt = stmt.limit(limit)
    pages: List[NewspaperPage] = list(session.execute(stmt).scalars().all())

    items: List[PreviewBackfillItem] = []
    generated = 0
    skipped_valid = 0
    skipped_below_threshold = 0
    skipped_missing_meta = 0
    failed = 0
    would_generate = 0

    for page in pages:
        if not page.rendered_image_key or not page.rendered_image_sha256:
            skipped_missing_meta += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="skipped_missing_original_meta",
                    reason="missing_rendered_image_metadata",
                )
            )
            continue

        # Verify authoritative original exists and passes SHA-256 before any preview action.
        try:
            orig_ok = storage.exists(page.rendered_image_key) and storage.verify_integrity(
                page.rendered_image_key, page.rendered_image_sha256
            )
        except NewspaperStorageError as exc:
            orig_ok = False
            orig_err = exc.__class__.__name__
        else:
            orig_err = "missing_or_corrupt_original"

        if not orig_ok:
            failed += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="failed",
                    reason=orig_err,
                )
            )
            continue

        preview_key = build_page_preview_key(
            original_image_key=page.rendered_image_key,
            original_sha256=page.rendered_image_sha256,
            max_side_px=max_side_px,
        )
        has_valid_existing = False
        has_corrupt_existing = False
        if not overwrite and storage.exists(preview_key):
            try:
                existing_bytes = storage.read_bytes(preview_key)
                if is_valid_webp_preview_bytes(existing_bytes, verify_decode=True):
                    has_valid_existing = True
                else:
                    has_corrupt_existing = True
            except Exception:
                has_corrupt_existing = True

        if has_valid_existing:
            skipped_valid += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="skipped_valid",
                    reason="valid_preview_exists",
                )
            )
            continue

        if dry_run:
            would_generate += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="would_regenerate_invalid" if has_corrupt_existing else "would_generate",
                    reason="corrupt_preview_on_disk" if has_corrupt_existing else "missing_preview",
                )
            )
            continue

        try:
            rec = generate_and_store_page_preview(
                storage,
                original_image_key=page.rendered_image_key,
                original_sha256=page.rendered_image_sha256,
                max_side_px=max_side_px,
                quality=quality,
                min_source_side_px=min_source_side_px,
                overwrite=overwrite,
                best_effort=False,
            )
        except Exception as exc:
            failed += 1
            logger.warning(
                "Selective preview backfill failed: edition=%s page=%s err=%s",
                edition_id,
                page.page_number,
                exc.__class__.__name__,
            )
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="failed",
                    reason=exc.__class__.__name__,
                )
            )
            continue

        if rec is None:
            skipped_below_threshold += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="skipped_below_threshold",
                    reason="original_within_preview_bounds",
                )
            )
        elif rec.reused_existing:
            skipped_valid += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="skipped_valid",
                    reason="valid_preview_exists",
                    preview_bytes=rec.size_bytes,
                    preview_width_px=rec.width_px,
                    preview_height_px=rec.height_px,
                )
            )
        else:
            generated += 1
            items.append(
                PreviewBackfillItem(
                    page_id=str(page.id),
                    physical_page_number=page.page_number,
                    action="generated",
                    preview_bytes=rec.size_bytes,
                    preview_width_px=rec.width_px,
                    preview_height_px=rec.height_px,
                )
            )

    return PreviewBackfillSummary(
        edition_id=str(edition_id),
        dry_run=dry_run,
        inspected=len(pages),
        generated=generated,
        skipped_valid=skipped_valid,
        skipped_below_threshold=skipped_below_threshold,
        skipped_missing_original_meta=skipped_missing_meta,
        failed=failed,
        would_generate=would_generate,
        items=tuple(items),
    )


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    session_factory: Callable[[], Session] = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    settings: Optional[Settings] = None,
) -> int:
    """CLI entrypoint for bounded Newspaper preview maintenance."""
    parser = argparse.ArgumentParser(
        prog="python -m eureka.newspaper.previews",
        description="Selective bounded preview maintenance for processed Newspaper editions.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gp = sub.add_parser(
        "generate-previews",
        help="Generate missing/invalid previews for an existing edition without invoking OCR.",
    )
    gp.add_argument("--edition", required=True, help="Target edition UUID.")
    gp.add_argument("--page", type=int, default=None, help="Optional physical page number (>= 1).")
    gp.add_argument("--limit", type=int, default=12, help="Max pages to inspect (1..100).")
    gp.add_argument("--max-side", type=int, default=PREVIEW_DEFAULT_MAX_SIDE_PX)
    gp.add_argument("--quality", type=int, default=PREVIEW_DEFAULT_QUALITY)
    gp.add_argument("--dry-run", action="store_true", help="Inspect without writing preview files.")
    gp.add_argument("--overwrite", action="store_true", help="Regenerate even if a valid preview exists.")

    args = parser.parse_args(list(argv) if argv is not None else None)
    cfg = settings or get_settings()
    try:
        edition_uuid = uuid.UUID(str(args.edition).strip())
        store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
        with session_factory() as session:
            summary = backfill_edition_previews(
                session,
                store,
                edition_id=edition_uuid,
                page_number=args.page,
                limit=args.limit,
                max_side_px=args.max_side,
                quality=args.quality,
                overwrite=bool(args.overwrite),
                dry_run=bool(args.dry_run),
                settings=cfg,
            )
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 2

    print(json.dumps({"status": "ok", **asdict(summary)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
