"""Focused Phase 4C.1.1 tests for 3-mode (discovery, selective, full) persistent dataset catalog."""

from __future__ import annotations

import csv
import hashlib
import sqlite3
from pathlib import Path

import pytest

from newspaper_ocr.tools.build_dataset_catalog import (
    PDFInspectionMetadata,
    inspect_pdf_with_pypdfium2,
    load_candidate_targets_file,
    run_inventory,
)


def _create_blank_pdf(path: Path, page_count: int, width_pt: float = 800.0, height_pt: float = 1200.0) -> None:
    import pypdfium2 as pdfium

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument.new()
    try:
        for _ in range(page_count):
            doc.new_page(width_pt, height_pt)
        doc.save(str(path))
    finally:
        doc.close()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_discovery_never_opens_pdfs_and_preserves_6_pubs_regions_and_hindi_separation(tmp_path: Path) -> None:
    root = tmp_path / "gdrive_dataset"
    catalog = tmp_path / "EUREKA_DATASET_CATALOG"

    # All 6 Drive publication folders + regional district subfolders + explicit Hindi Lokmat Samachar
    paths = {
        "divya": root / "Divya_Marathi" / "Ahilyanagar" / "divya_2026-12-08.pdf",
        "lokmat_mr": root / "Lokmat" / "Chhatrapati_Sambhajinagar" / "lokmat_2026-12-08.pdf",
        "loksatta": root / "Loksatta" / "Mumbai" / "loksatta_2026-12-08.pdf",
        "mt": root / "Maharashtra_Times" / "Thane" / "mt_2026-12-08.pdf",
        "pudhari": root / "Pudhari" / "Kolhapur" / "pudhari_2026-12-08.pdf",
        "sakal": root / "Sakal" / "Pune" / "sakal_2026-12-08.pdf",
        "hindi_ref": root / "Lokmat_Samachar" / "Nagpur" / "samachar_2026-12-04.pdf",
        "corrupt": root / "Sakal" / "Nashik" / "broken_2026-12-09.pdf",
        "empty": root / "Lokmat" / "Akola" / "empty.pdf",
        "dup": root / "Misc" / "duplicate_edition.pdf",
    }
    for key in ("divya", "lokmat_mr", "loksatta", "mt", "pudhari", "sakal", "hindi_ref"):
        _create_blank_pdf(paths[key], page_count=10 if key in ("loksatta", "mt", "sakal", "lokmat_mr") else 6)
    paths["corrupt"].parent.mkdir(parents=True, exist_ok=True)
    paths["corrupt"].write_bytes(b"%PDF-1.7\nCORRUPT")
    paths["empty"].parent.mkdir(parents=True, exist_ok=True)
    paths["empty"].write_bytes(b"")
    paths["dup"].parent.mkdir(parents=True, exist_ok=True)
    paths["dup"].write_bytes(paths["loksatta"].read_bytes())

    before_hashes = {p: _sha256(p) for p in paths.values()}
    before_mtimes = {p: p.stat().st_mtime_ns for p in paths.values()}

    # --- MODE 1: Discovery (default) MUST NEVER invoke PDF backend ---
    def _forbidden_pdf_backend(pdf_path: Path) -> PDFInspectionMetadata:
        raise AssertionError(f"Default discovery mode opened PDF unexpectedly: {pdf_path}")

    s_disc = run_inventory(root, catalog, pdf_inspector=_forbidden_pdf_backend)
    assert s_disc["mode"] == "discovery"
    assert s_disc["pass1"]["new"] == len(paths)
    assert s_disc["pass2"]["inspected_pdfs"] == 0
    assert s_disc["totals"]["pdf_count"] == len(paths)
    assert s_disc["totals"]["uninspected_pdf_count"] == 9  # excludes 0-byte empty.pdf

    pubs = s_disc["counts_by_publication"]
    assert set(["divya_marathi", "lokmat_marathi", "loksatta", "maharashtra_times", "pudhari", "sakal", "lokmat_samachar_hindi", "UNKNOWN"]).issubset(pubs.keys())
    assert pubs["lokmat_marathi"]["language"] == "mr"
    assert pubs["lokmat_samachar_hindi"]["language"] == "hi"  # never merged with Marathi Lokmat!
    assert pubs["loksatta"]["is_primary_4pub_target"] is True
    assert pubs["divya_marathi"]["is_primary_4pub_target"] is False
    assert pubs["pudhari"]["is_primary_4pub_target"] is False
    assert "Chhatrapati_Sambhajinagar" in pubs["lokmat_marathi"]["regional_editions"]
    assert "Pune" in pubs["sakal"]["regional_editions"]

    # Second discovery scan skips all stats cleanly & still never calls PDF backend
    s_disc2 = run_inventory(root, catalog, pdf_inspector=_forbidden_pdf_backend)
    assert s_disc2["pass1"]["unchanged"] == len(paths)
    assert s_disc2["pass2"]["inspected_pdfs"] == 0

    # --- MODE 2: Selective inspection inspects ONLY requested targets & caches results ---
    with pytest.raises(ValueError, match="requires at least one explicit target"):
        run_inventory(root, catalog, mode="selective")

    opened: list[str] = []

    def _tracking_inspector(p: Path) -> PDFInspectionMetadata:
        opened.append(p.name)
        return inspect_pdf_with_pypdfium2(p)

    s_sel_pub = run_inventory(root, catalog, mode="selective", inspect_publications=["loksatta"], pdf_inspector=_tracking_inspector)
    assert opened == ["loksatta_2026-12-08.pdf"]
    assert s_sel_pub["pass2"]["inspected_pdfs"] == 1
    assert s_sel_pub["totals"]["uninspected_pdf_count"] == 8  # other 8 non-empty PDFs untouched!

    # Repeated selective call reuses cached SQLite metadata without reopening PDF
    opened.clear()
    s_sel_cached = run_inventory(root, catalog, mode="selective", inspect_publications=["loksatta"], pdf_inspector=_tracking_inspector)
    assert opened == []
    assert s_sel_cached["pass2"]["inspected_pdfs"] == 0
    assert s_sel_cached["pass2"]["cached_skipped"] == 1

    # Selective inspection via candidate-list CSV targeting `mt_2026-12-08.pdf`
    cand_file = tmp_path / "pick_mt.csv"
    cand_file.write_text("relative_path\nMaharashtra_Times/Thane/mt_2026-12-08.pdf\n", encoding="utf-8")
    _, rels = load_candidate_targets_file(cand_file)
    opened.clear()
    s_sel_list = run_inventory(root, catalog, mode="selective", inspect_relpaths=sorted(rels), pdf_inspector=_tracking_inspector)
    assert opened == ["mt_2026-12-08.pdf"]
    assert s_sel_list["pass2"]["inspected_pdfs"] == 1

    # Modifying cached `loksatta_2026-12-08.pdf` invalidates cache and reinspects ONLY it
    _create_blank_pdf(paths["loksatta"], page_count=14)
    opened.clear()
    s_sel_mod = run_inventory(root, catalog, mode="selective", inspect_publications=["loksatta"], pdf_inspector=_tracking_inspector)
    assert opened == ["loksatta_2026-12-08.pdf"]
    assert s_sel_mod["pass1"]["changed"] == 1
    assert s_sel_mod["pass2"]["inspected_pdfs"] == 1

    # --- MODE 3: Explicit full inspection inspects remaining uninspected PDFs, skipping cached 2 ---
    opened.clear()
    s_full = run_inventory(root, catalog, mode="full", pdf_inspector=_tracking_inspector)
    assert s_full["mode"] == "full"
    assert s_full["pass2"]["cached_skipped"] == 2  # loksatta & mt reused from SQLite cache
    assert s_full["pass2"]["inspected_pdfs"] == 7  # remaining 6 readable + 1 corrupt PDF
    assert s_full["totals"]["corrupted_pdf_count"] == 1
    assert len(s_full["candidate_full_issues"]) == 4  # all 4 primary Marathi pubs indexed cleanly
    assert len(s_full["pilot_12page_recommendations"]) == 12

    # Verify SQLite regional edition & language columns directly
    conn = sqlite3.connect(str(catalog / "dataset_catalog.sqlite"))
    row_mr = conn.execute("SELECT candidate_publication, candidate_language, candidate_regional_edition FROM documents WHERE original_filename='lokmat_2026-12-08.pdf'").fetchone()
    row_hi = conn.execute("SELECT candidate_publication, candidate_language, candidate_regional_edition FROM documents WHERE original_filename='samachar_2026-12-04.pdf'").fetchone()
    conn.close()
    assert row_mr == ("lokmat_marathi", "mr", "Chhatrapati_Sambhajinagar")
    assert row_hi == ("lokmat_samachar_hindi", "hi", "Nagpur")

    # Verify untouched original files remained unchanged bit-for-bit
    for key, orig_path in paths.items():
        if key == "loksatta":
            continue  # intentionally modified to test invalidation
        assert _sha256(orig_path) == before_hashes[orig_path]
        assert orig_path.stat().st_mtime_ns == before_mtimes[orig_path]
