"""Render strictly PDF page 1 at fixed DPI for visual verification (Phase 4C.3A).

Uses existing `pypdfium2` + Pillow and reads target document records from the
persistent SQLite dataset catalog without running OCR, extracting PDF text,
or opening/rendering pages beyond index 0 (PDF page 1).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

from .build_dataset_catalog import get_default_catalog_dir, resolve_dataset_root


def _sanitize_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_") or "doc"


def render_pdf_selected_pages_pypdfium2(
    pdf_path: Path,
    output_dir: Path,
    *,
    page_numbers: Sequence[int],
    filename_prefix: str,
    dpi: int = 120,
) -> List[Dict[str, Any]]:
    """Render strictly the explicitly requested 1-based `page_numbers` via `pypdfium2` at `dpi`."""
    import pypdfium2 as pdfium

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")
    unique_pages = sorted({int(p) for p in page_numbers})
    if not unique_pages or any(p < 1 for p in unique_pages):
        raise ValueError(f"Page numbers must be positive 1-based integers: {page_numbers}")

    scale = float(dpi) / 72.0
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered: List[Dict[str, Any]] = []
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        total_pages = len(doc)
        for pno in unique_pages:
            if pno > total_pages:
                raise ValueError(f"Requested page {pno} exceeds total pages ({total_pages}) for {pdf_path.name}")
            page = doc[pno - 1]
            try:
                width_pt, height_pt = page.get_size()
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
                try:
                    img_name = f"{filename_prefix}__p{pno:03d}_{dpi}dpi.png"
                    img_path = output_dir / img_name
                    pil_img.save(str(img_path), format="PNG")
                    width_px, height_px = pil_img.size
                finally:
                    pil_img.close()
            finally:
                page.close()

            rendered.append(
                {
                    "dpi": dpi,
                    "page_number": pno,
                    "pdf_page_count": total_pages,
                    "width_pt": round(float(width_pt), 2),
                    "height_pt": round(float(height_pt), 2),
                    "aspect_ratio": round(float(width_pt) / float(height_pt), 4) if height_pt else None,
                    "width_px": int(width_px),
                    "height_px": int(height_px),
                    "image_filename": img_name,
                    "image_path": str(img_path),
                    "file_size_bytes": int(img_path.stat().st_size),
                }
            )
    finally:
        doc.close()

    return rendered


def render_pdf_page_one_pypdfium2(
    pdf_path: Path,
    output_image_path: Path,
    *,
    dpi: int = 120,
) -> Dict[str, Any]:
    """Render strictly PDF page 1 (0-based index 0) using `pypdfium2` at `dpi`."""
    import pypdfium2 as pdfium

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    scale = float(dpi) / 72.0
    output_image_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        if len(doc) < 1:
            raise ValueError(f"PDF has 0 pages: {pdf_path}")
        page = doc[0]
        try:
            width_pt, height_pt = page.get_size()
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil()
            try:
                pil_img.save(str(output_image_path), format="PNG")
                width_px, height_px = pil_img.size
            finally:
                pil_img.close()
        finally:
            page.close()
    finally:
        doc.close()

    return {
        "dpi": dpi,
        "page_number": 1,
        "width_pt": round(float(width_pt), 2),
        "height_pt": round(float(height_pt), 2),
        "width_px": int(width_px),
        "height_px": int(height_px),
        "file_size_bytes": int(output_image_path.stat().st_size),
    }


def build_contact_sheet(
    items: Sequence[Dict[str, Any]],
    contact_sheet_path: Path,
    *,
    columns: int = 5,
    thumb_width: int = 440,
    thumb_height: int = 680,
) -> Path:
    """Create a labeled grid contact sheet PNG from rendered page-1 images."""
    if not items:
        raise ValueError("Cannot create contact sheet from zero rendered items.")

    cols = max(1, min(columns, len(items)))
    rows = (len(items) + cols - 1) // cols
    pad = 24
    header_h = 68
    cell_w = thumb_width + pad
    cell_h = thumb_height + header_h + pad

    sheet = Image.new("RGB", (cols * cell_w + pad, rows * cell_h + pad), color=(248, 249, 251))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    for idx, item in enumerate(items):
        r_idx = idx // cols
        c_idx = idx % cols
        x0 = pad + c_idx * cell_w
        y0 = pad + r_idx * cell_h

        pub = item["candidate_publication"]
        fname = item["original_filename"]
        short_id = item["doc_id"][:8]
        dim_lbl = f"{item['width_px']}x{item['height_px']}px ({item.get('page_count') or '?'}p)"

        draw.rectangle([x0 - 2, y0 - 2, x0 + thumb_width + 2, y0 + header_h + thumb_height + 2], outline=(200, 206, 214), width=1, fill=(255, 255, 255))
        draw.text((x0 + 6, y0 + 6), f"{pub} | {fname}", fill=(20, 24, 31), font=font)
        draw.text((x0 + 6, y0 + 26), f"id={short_id} | {dim_lbl}", fill=(75, 85, 99), font=font)
        draw.text((x0 + 6, y0 + 44), f"{item['image_filename']}", fill=(107, 114, 128), font=font)

        with Image.open(item["image_path"]) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((thumb_width, thumb_height), Image.Resampling.LANCZOS)
            offset_x = x0 + (thumb_width - rgb.width) // 2
            offset_y = y0 + header_h + (thumb_height - rgb.height) // 2
            sheet.paste(rgb, (offset_x, offset_y))

    contact_sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(contact_sheet_path), format="PNG")
    sheet.close()
    return contact_sheet_path


def render_candidate_page_ones(
    *,
    dataset_root: Path,
    catalog_dir: Path,
    output_dir: Path,
    doc_ids: Sequence[str],
    dpi: int = 120,
) -> Dict[str, Any]:
    """Resolve `doc_ids` from SQLite, render page 1 for each at `dpi`, and build mapping + contact sheet."""
    cleaned_ids = [str(d).strip() for d in doc_ids if str(d).strip()]
    if not cleaned_ids:
        raise ValueError("At least one target --doc-id is required.")

    db_path = catalog_dir / "dataset_catalog.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite catalog not found: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        placeholders = ",".join("?" for _ in cleaned_ids)
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT doc_id, relative_path, original_filename, candidate_publication,
                       candidate_regional_edition, candidate_edition_date, page_count, inventory_status
                FROM documents
                WHERE doc_id IN ({placeholders}) AND inventory_status != 'REMOVED'
                """,
                cleaned_ids,
            ).fetchall()
        ]
    finally:
        conn.close()

    by_id = {r["doc_id"]: r for r in rows}
    missing = [did for did in cleaned_ids if did not in by_id]
    if missing:
        raise ValueError(f"Document IDs not found in SQLite catalog: {missing}")

    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    rendered_items: List[Dict[str, Any]] = []
    for did in cleaned_ids:
        rec = by_id[did]
        rel_posix = rec["relative_path"]
        pdf_path = dataset_root / Path(*PurePosixPath(rel_posix).parts)
        stem = _sanitize_token(Path(rec["original_filename"]).stem)
        pub = _sanitize_token(rec["candidate_publication"])
        img_name = f"{pub}__{stem}__{did[:8]}__p001_{dpi}dpi.png"
        img_path = output_dir / img_name

        render_meta = render_pdf_page_one_pypdfium2(pdf_path, img_path, dpi=dpi)
        rendered_items.append(
            {
                "doc_id": did,
                "candidate_publication": rec["candidate_publication"],
                "candidate_regional_edition": rec["candidate_regional_edition"],
                "original_filename": rec["original_filename"],
                "relative_path": rel_posix,
                "candidate_edition_date": rec["candidate_edition_date"],
                "page_count": rec["page_count"],
                "image_filename": img_name,
                "image_path": str(img_path),
                **render_meta,
            }
        )

    contact_sheet_path = output_dir / f"contact_sheet_page1_{dpi}dpi.png"
    build_contact_sheet(rendered_items, contact_sheet_path)

    manifest_json = output_dir / "page1_render_manifest.json"
    manifest_csv = output_dir / "page1_render_manifest.csv"
    payload = {
        "dpi": dpi,
        "dataset_root": str(dataset_root),
        "sqlite_path": str(db_path),
        "output_dir": str(output_dir),
        "contact_sheet_path": str(contact_sheet_path),
        "rendered_count": len(rendered_items),
        "items": rendered_items,
    }
    manifest_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    with open(manifest_csv, "w", encoding="utf-8", newline="") as f:
        fieldnames = list(rendered_items[0].keys())
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rendered_items)

    return payload


def render_selected_pages_for_catalog(
    *,
    dataset_root: Path,
    catalog_dir: Path,
    output_dir: Path,
    doc_pages_map: Dict[str, Sequence[int]],
    dpi: int = 120,
    manifest_stem: str = "selected_pages_render_manifest",
) -> Dict[str, Any]:
    """Resolve `doc_pages_map` IDs from SQLite and render ONLY requested page numbers per PDF."""
    cleaned_map: Dict[str, List[int]] = {}
    for did, pnos in doc_pages_map.items():
        clean_id = str(did).strip()
        if not clean_id:
            continue
        nums = sorted({int(p) for p in pnos})
        if nums:
            cleaned_map[clean_id] = nums
    if not cleaned_map:
        raise ValueError("At least one doc_id -> page_numbers mapping is required.")

    db_path = catalog_dir / "dataset_catalog.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite catalog not found: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        target_ids = list(cleaned_map.keys())
        placeholders = ",".join("?" for _ in target_ids)
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT doc_id, relative_path, original_filename, candidate_publication,
                       candidate_regional_edition, candidate_edition_date, page_count, inventory_status
                FROM documents
                WHERE doc_id IN ({placeholders}) AND inventory_status != 'REMOVED'
                """,
                target_ids,
            ).fetchall()
        ]
    finally:
        conn.close()

    by_id = {r["doc_id"]: r for r in rows}
    missing = [did for did in cleaned_map if did not in by_id]
    if missing:
        raise ValueError(f"Document IDs not found in SQLite catalog: {missing}")

    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    rendered_items: List[Dict[str, Any]] = []
    for did, pnos in cleaned_map.items():
        rec = by_id[did]
        rel_posix = rec["relative_path"]
        pdf_path = dataset_root / Path(*PurePosixPath(rel_posix).parts)
        stem = _sanitize_token(Path(rec["original_filename"]).stem)
        pub = _sanitize_token(rec["candidate_publication"])
        prefix = f"{pub}__{stem}__{did[:8]}"
        page_results = render_pdf_selected_pages_pypdfium2(
            pdf_path,
            output_dir,
            page_numbers=pnos,
            filename_prefix=prefix,
            dpi=dpi,
        )
        for pr in page_results:
            rendered_items.append(
                {
                    "doc_id": did,
                    "candidate_publication": rec["candidate_publication"],
                    "candidate_regional_edition": rec["candidate_regional_edition"],
                    "original_filename": rec["original_filename"],
                    "relative_path": rel_posix,
                    "candidate_edition_date": rec["candidate_edition_date"],
                    **pr,
                }
            )

    payload = {
        "dpi": dpi,
        "dataset_root": str(dataset_root),
        "sqlite_path": str(db_path),
        "output_dir": str(output_dir),
        "rendered_count": len(rendered_items),
        "requested_pages_by_doc": cleaned_map,
        "items": rendered_items,
    }
    (output_dir / f"{manifest_stem}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    with open(output_dir / f"{manifest_stem}.csv", "w", encoding="utf-8", newline="") as f:
        fieldnames = list(rendered_items[0].keys())
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rendered_items)
    return payload


def _parse_doc_pages_specs(specs: Sequence[str]) -> Dict[str, List[int]]:
    parsed: Dict[str, List[int]] = {}
    for spec in specs:
        if ":" not in spec:
            raise ValueError(f"Expected DOC_ID:p1,p2 format, got {spec!r}")
        did, raw_pages = spec.split(":", 1)
        pages = [int(x.strip()) for x in raw_pages.split(",") if x.strip()]
        if not pages:
            raise ValueError(f"No page numbers supplied in {spec!r}")
        parsed[did.strip()] = sorted(set(parsed.get(did.strip(), []) + pages))
    return parsed


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Render strictly requested PDF pages at fixed DPI for SQLite doc IDs.")
    parser.add_argument("--dataset-root", type=Path, help="Authoritative read-only Windows dataset path.")
    parser.add_argument("--catalog-dir", type=Path, help="External catalog directory.")
    parser.add_argument("--output-dir", type=Path, help="External visual review directory.")
    parser.add_argument("--doc-id", action="append", default=[], help="Target doc_id for page-1 mode (repeatable).")
    parser.add_argument("--doc-pages", action="append", default=[], help="Targeted audit spec DOC_ID:p1,p2,... (repeatable).")
    parser.add_argument("--dpi", type=int, default=120, help="Target rendering DPI (default: 120).")
    args = parser.parse_args(argv)

    root = resolve_dataset_root(args.dataset_root)
    cat_dir = args.catalog_dir.resolve() if args.catalog_dir else get_default_catalog_dir()

    if args.doc_pages:
        out_dir = args.output_dir.resolve() if args.output_dir else (cat_dir / "visual_review" / "pagination_audit")
        doc_pages_map = _parse_doc_pages_specs(args.doc_pages)
        res = render_selected_pages_for_catalog(
            dataset_root=root,
            catalog_dir=cat_dir,
            output_dir=out_dir,
            doc_pages_map=doc_pages_map,
            dpi=args.dpi,
        )
        print(json.dumps({"rendered_count": res["rendered_count"], "dpi": res["dpi"], "output_dir": res["output_dir"]}, indent=2))
        return 0

    if not args.doc_id:
        parser.error("One of --doc-id or --doc-pages is required.")

    out_dir = args.output_dir.resolve() if args.output_dir else (cat_dir / "visual_review" / "page1")
    res = render_candidate_page_ones(
        dataset_root=root,
        catalog_dir=cat_dir,
        output_dir=out_dir,
        doc_ids=args.doc_id,
        dpi=args.dpi,
    )
    print(json.dumps({"rendered_count": res["rendered_count"], "dpi": res["dpi"], "output_dir": res["output_dir"], "contact_sheet_path": res["contact_sheet_path"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
