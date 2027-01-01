"""Targeted Phase 5C.2 L1/L2 tests for automatic preview pipeline integration,
preview integrity/corruption recovery, lease isolation, and selective CLI backfill.
"""

from __future__ import annotations

import json
import struct
import uuid
import zlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from eureka.core.config import Settings
from eureka.newspaper.api_service import NewspaperReadService, NewspaperServiceError
from eureka.newspaper.enums import NewspaperEditionStatus, NewspaperExtractionMethod, NewspaperPageStatus
from eureka.newspaper.ocr.base import BaseOCREngine, OCRPageResult, PageProcessingRequest
from eureka.newspaper.ocr.mock import DeterministicMockOCREngine
from eureka.newspaper.pdf_text import NativePDFTextExtractor, TextUsabilityReasonCode, UsabilityDecision
from eureka.newspaper.previews import backfill_edition_previews, main as previews_main
from eureka.newspaper.processing import NewspaperPageProcessor, StaleClaimError
from eureka.newspaper.rendering import (
    NewspaperPageRenderer,
    PDFRenderConfig,
    RenderedBitmap,
    StaleRenderClaimError,
    generate_and_store_page_preview,
    is_valid_webp_preview_bytes,
)
from eureka.newspaper.storage import (
    LocalNewspaperStorage,
    build_page_preview_key,
    compute_sha256_bytes,
)


def _make_png(width: int, height: int) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + b"\xf5\xf5\xf5" * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _make_valid_vp8l_webp(width: int, height: int) -> bytes:
    w1 = width - 1
    h1 = height - 1
    b0 = w1 & 0xFF
    b1 = ((w1 >> 8) & 0x3F) | ((h1 & 0x03) << 6)
    b2 = (h1 >> 2) & 0xFF
    b3 = (h1 >> 10) & 0x0F
    vp8l_body = bytes([0x2F, b0, b1, b2, b3, 0, 0, 0])
    riff_size = 4 + 8 + len(vp8l_body)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + b"VP8L" + struct.pack("<I", len(vp8l_body)) + vp8l_body


def _make_request(
    *,
    orig_key: str,
    orig_sha: str,
    rendered_key: str | None = None,
    rendered_sha: str | None = None,
) -> PageProcessingRequest:
    return PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_number=1,
        publication_code="lokmat",
        edition_code="mumbai-city",
        publish_date=date(2026, 12, 21),
        original_asset_key=orig_key,
        original_sha256=orig_sha,
        rendered_image_key=rendered_key,
        rendered_image_sha256=rendered_sha,
        attempt_number=1,
        language="mr",
    )


def test_l1_01_execute_page_extraction_invokes_preview_for_pdf_image_native_and_ocr(tmp_path) -> None:
    storage = LocalNewspaperStorage(root_dir=tmp_path)
    pdf_bytes = b"%PDF-1.4\n%%EOF\n"
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    pdf_key = "originals/lokmat/2026/12/21/mumbai-city/source_1234567890abcdef_0001.pdf"
    storage.store_bytes(pdf_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    rendered_png = _make_png(200, 300)
    rendered_sha = compute_sha256_bytes(rendered_png)

    class StubBackend:
        renderer_name = "stub"
        renderer_version = "1.0"

        def render_page(self, _pdf: bytes, page_num: int, _cfg: PDFRenderConfig) -> RenderedBitmap:
            return RenderedBitmap(
                png_bytes=rendered_png,
                width_px=200,
                height_px=300,
                page_number=page_num,
                page_count=1,
                effective_dpi=300.0,
                downscaled=False,
                renderer_name="stub",
                renderer_version="1.0",
            )

    renderer = NewspaperPageRenderer(backend=StubBackend())
    processor = NewspaperPageProcessor()
    req = _make_request(orig_key=pdf_key, orig_sha=pdf_sha)

    called_with: list[tuple[str, str]] = []

    def _spy_preview(store, *, original_image_key: str, original_sha256: str, **_kw):
        called_with.append((original_image_key, original_sha256))
        return None

    class StubNativePDF(NativePDFTextExtractor):
        def extract_and_evaluate(self, _pdf: bytes, *, page_number: int, language: str = "mr"):
            dec = UsabilityDecision(
                usable=True,
                reason_code=TextUsabilityReasonCode.USABLE,
                reason_detail="stub usable native PDF text",
            )
            res = OCRPageResult(
                extracted_text="मराठी मूळ मजकूर २०२६",
                extraction_method=NewspaperExtractionMethod.PDF_TEXT,
                engine_name="pypdfium2",
                engine_version="5.0",
                confidence=None,
            )
            return res, dec, None

    # 1) PDF render + Native PDF early return path still triggers automatic preview hook.
    with patch("eureka.newspaper.processing.generate_and_store_page_preview", side_effect=_spy_preview):
        out_pdf = processor.execute_page_extraction(
            storage,
            req,
            DeterministicMockOCREngine(),
            pdf_extractor=StubNativePDF(),
            renderer=renderer,
            on_rendered_asset=lambda _asset: True,
        )
    assert out_pdf.extraction_method == NewspaperExtractionMethod.PDF_TEXT
    assert len(called_with) == 1
    assert called_with[0][1] == rendered_sha

    # 2) Pre-existing rendered image (e.g., ZIP image-origin or retry with renderer=None) ALSO triggers preview hook.
    called_with.clear()
    req_img = _make_request(
        orig_key=pdf_key,
        orig_sha=pdf_sha,
        rendered_key=called_with and "" or "pages/lokmat/2026/12/21/mumbai-city/page_0001_imgorigin01.png",
        rendered_sha=rendered_sha,
    )
    storage.store_bytes(req_img.rendered_image_key, rendered_png, expected_sha256=rendered_sha, content_type="image/png")

    class StubOCREngine(BaseOCREngine):
        engine_name = "stub_ocr"
        engine_version = "1.0"

        def process_page(self, request: PageProcessingRequest) -> OCRPageResult:
            return OCRPageResult(
                extracted_text="ओसीआर मजकूर",
                extraction_method=NewspaperExtractionMethod.OCR,
                engine_name="stub_ocr",
                engine_version="1.0",
                confidence=0.9,
            )

    with patch("eureka.newspaper.processing.generate_and_store_page_preview", side_effect=_spy_preview):
        out_ocr = processor.execute_page_extraction(
            storage,
            req_img,
            StubOCREngine(),
            pdf_extractor=None,
            renderer=None,
        )
    assert out_ocr.extraction_method == NewspaperExtractionMethod.OCR
    assert len(called_with) == 1
    assert called_with[0] == (req_img.rendered_image_key, rendered_sha)


def test_l1_04_and_l1_07_preview_failure_isolated_and_stale_claim_aborts_before_preview(tmp_path) -> None:
    storage = LocalNewspaperStorage(root_dir=tmp_path)
    orig_png = _make_png(200, 300)
    orig_sha = compute_sha256_bytes(orig_png)
    img_key = "pages/lokmat/2026/12/21/mumbai-city/page_0001_isolated0001.png"
    storage.store_bytes(img_key, orig_png, expected_sha256=orig_sha, content_type="image/png")

    processor = NewspaperPageProcessor()
    req = _make_request(orig_key="originals/x.pdf", orig_sha=orig_sha, rendered_key=img_key, rendered_sha=orig_sha)

    # Preview failure (even unexpected encoder error) is isolated when real generate_and_store_page_preview runs with best_effort=True.
    with patch("eureka.newspaper.rendering.parse_webp_dimensions", side_effect=RuntimeError("corrupt encoder")):
        res = processor.execute_page_extraction(storage, req, DeterministicMockOCREngine())
    assert res.extracted_text  # OCR completed despite preview internal failure!
    assert storage.verify_integrity(img_key, orig_sha) is True

    # L1-07: Stale claim on render rejects BEFORE preview generation ever runs.
    pdf_bytes = b"%PDF-1.4\n%%EOF\n"
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    pdf_key = "originals/lokmat/2026/12/21/mumbai-city/source_stale0000000001_0001.pdf"
    storage.store_bytes(pdf_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    class StubBackend:
        renderer_name = "stub"
        renderer_version = "1.0"

        def render_page(self, _pdf: bytes, page_num: int, _cfg: PDFRenderConfig) -> RenderedBitmap:
            return RenderedBitmap(
                png_bytes=orig_png,
                width_px=200,
                height_px=300,
                page_number=page_num,
                page_count=1,
                effective_dpi=300.0,
                downscaled=False,
                renderer_name="stub",
                renderer_version="1.0",
            )

    req_stale = _make_request(orig_key=pdf_key, orig_sha=pdf_sha)
    preview_called = []
    with patch("eureka.newspaper.processing.generate_and_store_page_preview", side_effect=lambda *a, **kw: preview_called.append(True)):
        with pytest.raises(StaleRenderClaimError):
            processor.execute_page_extraction(
                storage,
                req_stale,
                DeterministicMockOCREngine(),
                renderer=NewspaperPageRenderer(backend=StubBackend()),
                on_rendered_asset=lambda _asset: False,
            )
    assert preview_called == []


def test_l1_06_corrupt_truncated_webp_rejected_by_validator_and_api_service(tmp_path) -> None:
    good = _make_valid_vp8l_webp(1879, 3000)
    assert is_valid_webp_preview_bytes(good, verify_decode=False) is True

    # Truncated by 2 bytes -> rejected cleanly
    assert is_valid_webp_preview_bytes(good[:-2], verify_decode=False) is False
    # Corrupt non-WebP header -> rejected cleanly
    assert is_valid_webp_preview_bytes(b"NOT_A_WEBP_PAYLOAD_AT_ALL_0000", verify_decode=False) is False

    storage = LocalNewspaperStorage(root_dir=tmp_path)
    orig_bytes = _make_png(400, 600)
    orig_sha = compute_sha256_bytes(orig_bytes)
    orig_key = "pages/lokmat/2026/12/21/mumbai-city/page_0001_corrupttest1.png"
    storage.store_bytes(orig_key, orig_bytes, expected_sha256=orig_sha, content_type="image/png")

    prev_key = build_page_preview_key(original_image_key=orig_key, original_sha256=orig_sha, max_side_px=3000)
    storage.store_bytes(prev_key, good[:-2], content_type="image/webp")

    pub = SimpleNamespace(code="lokmat", display_name="Lokmat", language="mr", is_active=True)
    ed_id = uuid.uuid4()
    pg_id = uuid.uuid4()
    page = SimpleNamespace(
        id=pg_id,
        edition_id=ed_id,
        page_number=1,
        rendered_image_key=orig_key,
        rendered_image_sha256=orig_sha,
        ocr_text="मजकूर",
        extraction_method="OCR",
        ocr_engine="paddleocr_gpu",
        ocr_model_version="PP-OCRv5",
        confidence=0.9,
        status=NewspaperPageStatus.COMPLETED.value,
        attempt_count=1,
        last_error=None,
    )
    edition = SimpleNamespace(
        id=ed_id,
        publication=pub,
        edition_code="mumbai-city",
        publish_date=date(2026, 12, 21),
        source_type="DIRECT_UPLOAD",
        status=NewspaperEditionStatus.COMPLETED.value,
        expected_page_count=1,
        metadata_json={},
        updated_at=None,
        pages=[page],
    )
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(tmp_path))
    svc = NewspaperReadService(settings=cfg)
    dg = SimpleNamespace(username="dg", role="DG State Admin", district_code=None)

    class FakeSession:
        def get(self, _m, _id):
            return page

    with patch("eureka.newspaper.api_service.get_edition_with_pages", return_value=edition):
        with pytest.raises(NewspaperServiceError) as exc:
            svc.get_page_image(FakeSession(), storage, dg, ed_id, pg_id, variant="preview")
        assert exc.value.error_code == "PREVIEW_CORRUPT"
        assert exc.value.http_status == 422

        # Authoritative original remains unaffected & downloadable!
        orig = svc.get_page_image(FakeSession(), storage, dg, ed_id, pg_id, variant="original")
        assert orig.sha256 == orig_sha


def test_l1_05_l1_08_l1_09_selective_backfill_dry_run_idempotency_and_recovery(tmp_path) -> None:
    storage = LocalNewspaperStorage(root_dir=tmp_path)
    ed_id = uuid.uuid4()

    # Page 1: Valid original WITHOUT preview
    p1_png = _make_png(220, 340)
    p1_sha = compute_sha256_bytes(p1_png)
    p1_key = "pages/lokmat/2026/12/21/mumbai-city/page_0001_bf01.png"
    storage.store_bytes(p1_key, p1_png, expected_sha256=p1_sha, content_type="image/png")

    # Page 2: Valid original WITH valid preview already present
    p2_png = _make_png(220, 340)
    p2_sha = compute_sha256_bytes(p2_png)
    p2_key = "pages/lokmat/2026/12/21/mumbai-city/page_0002_bf02.png"
    storage.store_bytes(p2_key, p2_png, expected_sha256=p2_sha, content_type="image/png")
    p2_prev_key = build_page_preview_key(original_image_key=p2_key, original_sha256=p2_sha, max_side_px=150)
    storage.store_bytes(p2_prev_key, _make_valid_vp8l_webp(97, 150), content_type="image/webp")

    # Page 3: Missing original on disk
    p3_key = "pages/lokmat/2026/12/21/mumbai-city/page_0003_bf03.png"
    p3_sha = "d" * 64

    # Page 4: Valid original WITH corrupt preview on disk
    p4_png = _make_png(220, 340)
    p4_sha = compute_sha256_bytes(p4_png)
    p4_key = "pages/lokmat/2026/12/21/mumbai-city/page_0004_bf04.png"
    storage.store_bytes(p4_key, p4_png, expected_sha256=p4_sha, content_type="image/png")
    p4_prev_key = build_page_preview_key(original_image_key=p4_key, original_sha256=p4_sha, max_side_px=150)
    storage.store_bytes(p4_prev_key, b"CORRUPT_TRUNCATED", content_type="image/webp")

    pages = [
        SimpleNamespace(id=uuid.uuid4(), page_number=1, rendered_image_key=p1_key, rendered_image_sha256=p1_sha, status="COMPLETED", ocr_text="p1"),
        SimpleNamespace(id=uuid.uuid4(), page_number=2, rendered_image_key=p2_key, rendered_image_sha256=p2_sha, status="COMPLETED", ocr_text="p2"),
        SimpleNamespace(id=uuid.uuid4(), page_number=3, rendered_image_key=p3_key, rendered_image_sha256=p3_sha, status="COMPLETED", ocr_text="p3"),
        SimpleNamespace(id=uuid.uuid4(), page_number=4, rendered_image_key=p4_key, rendered_image_sha256=p4_sha, status="COMPLETED", ocr_text="p4"),
    ]
    edition = SimpleNamespace(id=ed_id)

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return self

        def all(self):
            return self._rows

    class _FakeSession:
        def __init__(self, rows):
            self._rows = rows

        def get(self, model, key):
            return edition if key == ed_id else None

        def execute(self, _stmt):
            return _FakeResult(self._rows)

    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(tmp_path))

    # 1) Dry-run reports 2 would_generate (1 missing + 1 corrupt), 1 skipped_valid, 1 failed (missing orig) without writes.
    dry = backfill_edition_previews(
        _FakeSession(pages),
        storage,
        edition_id=ed_id,
        limit=12,
        max_side_px=150,
        min_source_side_px=200,
        dry_run=True,
        settings=cfg,
    )
    assert dry.dry_run is True
    assert dry.inspected == 4
    assert dry.would_generate == 2
    assert dry.skipped_valid == 1
    assert dry.failed == 1
    assert dry.generated == 0
    assert storage.exists(build_page_preview_key(original_image_key=p1_key, original_sha256=p1_sha, max_side_px=150)) is False

    # 2) Mock preview encoder so unit test runs cleanly even in API venv without Pillow, producing valid WebP!
    created_calls: list[str] = []

    def _fake_generate(store, *, original_image_key: str, original_sha256: str, max_side_px: int = 150, overwrite: bool = False, **_kw):
        created_calls.append(original_image_key)
        pk = build_page_preview_key(original_image_key=original_image_key, original_sha256=original_sha256, max_side_px=max_side_px)
        wb = _make_valid_vp8l_webp(97, 150)
        store.store_bytes(pk, wb, content_type="image/webp", overwrite=True)
        from eureka.newspaper.rendering import PreviewAssetRecord
        return PreviewAssetRecord(
            asset_key=pk, sha256=compute_sha256_bytes(wb), size_bytes=len(wb),
            width_px=97, height_px=150, content_type="image/webp",
            original_sha256=original_sha256, max_side_px=max_side_px, reused_existing=False,
        )

    with patch("eureka.newspaper.previews.generate_and_store_page_preview", side_effect=_fake_generate):
        run1 = backfill_edition_previews(
            _FakeSession(pages), storage, edition_id=ed_id, limit=12, max_side_px=150, min_source_side_px=200, settings=cfg
        )
    assert run1.generated == 2  # p1 missing + p4 corrupt recovered
    assert run1.skipped_valid == 1  # p2 untouched
    assert run1.failed == 1  # p3 missing orig
    assert [p.status for p in pages] == ["COMPLETED", "COMPLETED", "COMPLETED", "COMPLETED"]

    # 3) Repeated run is idempotent — generates 0, skips all 3 valid!
    created_calls.clear()
    with patch("eureka.newspaper.previews.generate_and_store_page_preview", side_effect=_fake_generate):
        run2 = backfill_edition_previews(
            _FakeSession(pages), storage, edition_id=ed_id, limit=12, max_side_px=150, min_source_side_px=200, settings=cfg
        )
    assert run2.generated == 0
    assert run2.skipped_valid == 3
    assert run2.failed == 1
    assert created_calls == []

    # 4) Rejects unrestricted limit > 100
    with pytest.raises(ValueError):
        backfill_edition_previews(_FakeSession(pages), storage, edition_id=ed_id, limit=500, settings=cfg)

    # 5) CLI entrypoint works cleanly with --page & --dry-run
    @contextmanager
    def _ctx():
        yield _FakeSession([pages[0]])

    rc = previews_main(
        ["generate-previews", "--edition", str(ed_id), "--page", "1", "--limit", "1", "--max-side", "150", "--dry-run"],
        session_factory=_ctx,
        storage=storage,
        settings=cfg,
    )
    assert rc == 0
