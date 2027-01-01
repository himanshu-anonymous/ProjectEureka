"""Focused Phase 4C.3A tests for strict single-page (page 1) 120 DPI rendering & contact sheet."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from newspaper_ocr.tools.build_dataset_catalog import run_inventory
from newspaper_ocr.tools.render_candidate_page1 import (
    render_candidate_page_ones,
    render_selected_pages_for_catalog,
)


def _create_colored_two_page_pdf(path: Path, page1_rgb: tuple[int, int, int], page2_rgb: tuple[int, int, int]) -> None:
    """Create a 2-page PDF where page 1 and page 2 are visually distinct solids."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img1 = Image.new("RGB", (612, 792), color=page1_rgb)
    img2 = Image.new("RGB", (612, 792), color=page2_rgb)
    try:
        img1.save(str(path), "PDF", resolution=72.0, save_all=True, append_images=[img2])
    finally:
        img1.close()
        img2.close()


def test_render_candidate_page_ones_renders_strictly_page1_at_120_dpi(tmp_path: Path) -> None:
    root = tmp_path / "dataset"
    cat = tmp_path / "catalog"
    out = tmp_path / "visual_review" / "page1"

    p_sel = root / "Loksatta" / "Mumbai_City" / "Loksatta-Mumbai 11-12.pdf"
    p_unsel = root / "Divya_Marathi" / "Nashik" / "2026-12-01.pdf"

    # Page 1 is distinctive blue; Page 2 is distinctive red (must NEVER appear in output)
    _create_colored_two_page_pdf(p_sel, page1_rgb=(20, 80, 200), page2_rgb=(220, 20, 20))
    _create_colored_two_page_pdf(p_unsel, page1_rgb=(20, 180, 20), page2_rgb=(220, 220, 20))

    summary_before = run_inventory(root, cat, mode="discovery")
    assert summary_before["totals"]["pdf_count"] == 2

    import sqlite3
    conn = sqlite3.connect(str(cat / "dataset_catalog.sqlite"))
    row_sel = conn.execute("SELECT doc_id FROM documents WHERE original_filename='Loksatta-Mumbai 11-12.pdf'").fetchone()
    conn.close()
    assert row_sel is not None
    sel_doc_id = row_sel[0]

    before_mtime_sel = p_sel.stat().st_mtime_ns
    before_mtime_unsel = p_unsel.stat().st_mtime_ns

    res = render_candidate_page_ones(
        dataset_root=root,
        catalog_dir=cat,
        output_dir=out,
        doc_ids=[sel_doc_id],
        dpi=120,
    )

    assert res["rendered_count"] == 1
    assert res["dpi"] == 120
    item = res["items"][0]
    assert item["doc_id"] == sel_doc_id
    assert item["relative_path"] == "Loksatta/Mumbai_City/Loksatta-Mumbai 11-12.pdf"
    assert item["page_number"] == 1
    assert item["width_px"] == 1020
    assert item["height_px"] == 1320

    img_path = Path(item["image_path"])
    assert img_path.is_file()
    with Image.open(img_path) as im:
        center_px = im.convert("RGB").getpixel((im.width // 2, im.height // 2))
        assert center_px[2] > 150 and center_px[0] < 60  # page 1 blue rendered, NOT page 2 red

    assert Path(res["contact_sheet_path"]).is_file()
    manifest_data = json.loads((out / "page1_render_manifest.json").read_text(encoding="utf-8"))
    assert manifest_data["items"][0]["doc_id"] == sel_doc_id
    assert (out / "page1_render_manifest.csv").is_file()

    # Original files remain unmodified
    assert p_sel.stat().st_mtime_ns == before_mtime_sel
    assert p_unsel.stat().st_mtime_ns == before_mtime_unsel


def test_render_selected_pages_renders_only_requested_pages(tmp_path: Path) -> None:
    root = tmp_path / "dataset"
    cat = tmp_path / "catalog"
    out = tmp_path / "visual_review" / "audit"

    pdf_path = root / "Maharashtra_Times" / "Mumbai_City" / "MT-Mumbai 13-12.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    # Create a 4-page PDF with distinct solid colors per page (page 2 red MUST NOT render)
    imgs = [
        Image.new("RGB", (612, 792), color=(10, 10, 220)),   # p1
        Image.new("RGB", (612, 792), color=(220, 10, 10)),   # p2 (unselected!)
        Image.new("RGB", (1224, 792), color=(10, 200, 10)),  # p3 wide spread
        Image.new("RGB", (612, 792), color=(200, 200, 10)),  # p4
    ]
    try:
        imgs[0].save(str(pdf_path), "PDF", resolution=72.0, save_all=True, append_images=imgs[1:])
    finally:
        for im in imgs:
            im.close()

    run_inventory(root, cat, mode="discovery")
    import sqlite3
    conn = sqlite3.connect(str(cat / "dataset_catalog.sqlite"))
    doc_id = conn.execute("SELECT doc_id FROM documents WHERE original_filename='MT-Mumbai 13-12.pdf'").fetchone()[0]
    conn.close()

    res = render_selected_pages_for_catalog(
        dataset_root=root,
        catalog_dir=cat,
        output_dir=out,
        doc_pages_map={doc_id: [1, 3, 4]},
        dpi=100,
    )
    assert res["rendered_count"] == 3
    assert [it["page_number"] for it in res["items"]] == [1, 3, 4]
    assert not any(out.glob("*_p002_*"))
    p3 = [it for it in res["items"] if it["page_number"] == 3][0]
    assert p3["aspect_ratio"] > 1.5  # physical wide spread preserved as 1 PDF page
    assert (out / "selected_pages_render_manifest.json").is_file()
    assert (out / "selected_pages_render_manifest.csv").is_file()
