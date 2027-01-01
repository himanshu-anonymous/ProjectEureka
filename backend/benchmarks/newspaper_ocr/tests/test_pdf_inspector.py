"""Level 1 & Level 2 tests for PyMuPDF PDF inspection, text-layer heuristics, and rendering."""

from __future__ import annotations

from pathlib import Path

import pytest

from newspaper_ocr.pdf.inspector import (
    PDFInspectionError,
    TextLayerVerdict,
    inspect_pdf_page,
    render_pdf_page,
)

from .conftest import (
    make_hybrid_pdf,
    make_scanned_pdf,
    make_synthetic_image,
    make_text_pdf,
)


def test_inspect_pdf_missing_and_corrupt_files_raise_controlled_error(tmp_path: Path) -> None:
    pytest.importorskip("fitz")

    with pytest.raises(PDFInspectionError, match="not found"):
        inspect_pdf_page(tmp_path / "does_not_exist.pdf")

    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"not-a-valid-pdf-stream-at-all")
    with pytest.raises(PDFInspectionError, match="Failed to open PDF"):
        inspect_pdf_page(corrupt)


def test_inspect_text_pdf_classified_as_usable(tmp_path: Path) -> None:
    pytest.importorskip("fitz")
    lines = [
        f"Maharashtra DGIPR daily news bulletin item {i} with sufficient selectable body text coverage."
        for i in range(1, 25)
    ]
    pdf_path = make_text_pdf(tmp_path / "text_based.pdf", lines)

    res = inspect_pdf_page(pdf_path, page_number=1)
    assert res.verdict == TextLayerVerdict.TEXT_USABLE
    assert res.use_embedded_text is True
    assert res.meaningful_word_count >= 20
    assert res.char_count >= 120


def test_inspect_scanned_pdf_classified_as_scanned_no_text(tmp_path: Path) -> None:
    pytest.importorskip("fitz")
    pytest.importorskip("PIL")
    img = make_synthetic_image(tmp_path / "scan_img.png")
    pdf_path = make_scanned_pdf(tmp_path / "scanned.pdf", img)

    res = inspect_pdf_page(pdf_path, page_number=1)
    assert res.verdict == TextLayerVerdict.SCANNED_NO_TEXT
    assert res.use_embedded_text is False
    assert res.image_count == 1
    assert res.char_count == 0


def test_inspect_hybrid_pdf_classified_as_hybrid_incomplete(tmp_path: Path) -> None:
    pytest.importorskip("fitz")
    pytest.importorskip("PIL")
    img = make_synthetic_image(tmp_path / "body_scan.png", width=1200, height=1600)
    header = [
        "LOKSATTA HEADER EDITION 2026 PAGE ONE SELECTABLE MASTHEAD SECTION TITLE",
        "Mumbai Edition Government Media Monitoring Bulletin Number 104 Summary Headline",
        "Daily Dispatch Maharashtra Information Department Official Digest",
    ]
    pdf_path = make_hybrid_pdf(tmp_path / "hybrid.pdf", img, header)

    res = inspect_pdf_page(pdf_path, page_number=1)
    assert res.char_count >= 120
    assert res.meaningful_word_count >= 20
    assert res.verdict == TextLayerVerdict.HYBRID_INCOMPLETE
    assert res.use_embedded_text is False


def test_inspect_and_render_out_of_range_and_valid_dpi(tmp_path: Path) -> None:
    pytest.importorskip("fitz")
    pdf_path = make_text_pdf(tmp_path / "one_page.pdf", ["Single page content test"] * 10)

    with pytest.raises(PDFInspectionError, match="out of range"):
        inspect_pdf_page(pdf_path, page_number=2)

    with pytest.raises(PDFInspectionError, match="Unsupported rendering DPI"):
        render_pdf_page(pdf_path, tmp_path / "out.png", dpi=40)

    rendered = render_pdf_page(pdf_path, tmp_path / "rendered_300.png", page_number=1, dpi=300)
    assert rendered.image_path.is_file()
    assert rendered.dpi == 300
    assert rendered.width_px > 2000
    assert rendered.height_px > 3000
    assert rendered.file_size_bytes > 0
