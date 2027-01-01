"""Focused Phase 5C.1 L1/L2 tests for dual-resolution preview keys, multi-format headers,
preview lifecycle, RBAC parity, and representation provenance (zero migrations, zero OCR).
"""

from __future__ import annotations

import struct
import uuid
import zlib
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from eureka.core.config import Settings
from eureka.newspaper.api_service import NewspaperReadService, NewspaperServiceError
from eureka.newspaper.enums import NewspaperEditionStatus, NewspaperPageStatus
from eureka.newspaper.rendering import (
    PREVIEW_DEFAULT_CONTENT_TYPE,
    generate_and_store_page_preview,
    get_page_preview_key_if_present,
    parse_image_dimensions,
    parse_jpeg_dimensions,
    parse_webp_dimensions,
)
from eureka.newspaper.storage import (
    InvalidAssetKeyError,
    LocalNewspaperStorage,
    build_page_preview_key,
    compute_sha256_bytes,
)


def _make_png(width: int, height: int) -> bytes:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _make_minimal_jpeg_header(width: int, height: int) -> bytes:
    sof0 = struct.pack(">BBHHB", 8, height >> 8, height & 0xFF, width, 3)  # placeholder replaced below
    payload = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(payload) + 2) + payload + b"\xff\xda\x00\x02\xff\xd9"


def _make_minimal_vp8l_header(width: int, height: int) -> bytes:
    w1 = width - 1
    h1 = height - 1
    b0 = w1 & 0xFF
    b1 = ((w1 >> 8) & 0x3F) | ((h1 & 0x03) << 6)
    b2 = (h1 >> 2) & 0xFF
    b3 = (h1 >> 10) & 0x0F
    vp8l_body = bytes([0x2F, b0, b1, b2, b3, 0, 0, 0])
    total = 4 + 8 + len(vp8l_body)
    return b"RIFF" + struct.pack("<I", total) + b"WEBP" + b"VP8L" + struct.pack("<I", len(vp8l_body)) + vp8l_body


def test_build_page_preview_key_deterministic_and_invalidates_on_sha_change() -> None:
    sha_v1 = "a" * 64
    sha_v2 = "b" * 64
    orig_key = "pages/lokmat/2026/12/20/mumbai-city/page_0010_abc123def456.png"

    k1 = build_page_preview_key(original_image_key=orig_key, original_sha256=sha_v1, max_side_px=3000)
    k1_repeat = build_page_preview_key(original_image_key=orig_key, original_sha256=sha_v1, max_side_px=3000)
    k2 = build_page_preview_key(original_image_key=orig_key, original_sha256=sha_v2, max_side_px=3000)

    assert k1 == k1_repeat
    assert k1 != k2
    assert k1.startswith("pages/lokmat/2026/12/20/mumbai-city/")
    assert k1.endswith(".webp")
    assert sha_v1[:16] in k1

    with pytest.raises(InvalidAssetKeyError):
        build_page_preview_key(original_image_key="originals/x/a.pdf", original_sha256=sha_v1)
    with pytest.raises(InvalidAssetKeyError):
        build_page_preview_key(original_image_key=orig_key, original_sha256="not-a-sha")
    with pytest.raises(InvalidAssetKeyError):
        build_page_preview_key(original_image_key=orig_key, original_sha256=sha_v1, extension=".exe")


def test_parse_image_dimensions_supports_png_jpeg_webp_and_skips_tiff() -> None:
    png = _make_png(320, 480)
    assert parse_image_dimensions(png, ".png") == (320, 480)

    jpg = _make_minimal_jpeg_header(1200, 1800)
    assert parse_jpeg_dimensions(jpg) == (1200, 1800)
    assert parse_image_dimensions(jpg, ".jpg") == (1200, 1800)

    vp8l = _make_minimal_vp8l_header(1879, 3000)
    assert parse_webp_dimensions(vp8l) == (1879, 3000)
    assert parse_image_dimensions(vp8l, ".webp") == (1879, 3000)

    assert parse_image_dimensions(b"II*\x00\x08\x00\x00\x00", ".tiff") == (None, None)
    assert parse_jpeg_dimensions(b"bad") == (None, None)
    assert parse_webp_dimensions(b"bad") == (None, None)


def test_preview_helper_reuses_valid_preview_and_isolates_missing_pillow(tmp_path) -> None:
    storage = LocalNewspaperStorage(root_dir=tmp_path)
    orig_bytes = _make_png(220, 340)
    orig_sha = compute_sha256_bytes(orig_bytes)
    orig_key = "pages/lokmat/2026/12/20/mumbai-city/page_0001_aaaaaaaaaaaa.png"
    storage.store_bytes(orig_key, orig_bytes, expected_sha256=orig_sha, content_type="image/png")

    # Seed a deterministic fake WebP preview directly to test API-venv reuse without Pillow.
    preview_bytes = _make_minimal_vp8l_header(1879, 3000)
    preview_key = build_page_preview_key(original_image_key=orig_key, original_sha256=orig_sha, max_side_px=3000)
    storage.store_bytes(preview_key, preview_bytes, content_type="image/webp")

    assert get_page_preview_key_if_present(storage, orig_key, orig_sha) == preview_key
    assert get_page_preview_key_if_present(storage, orig_key, "c" * 64) is None

    reused = generate_and_store_page_preview(
        storage,
        original_image_key=orig_key,
        original_sha256=orig_sha,
        overwrite=False,
    )
    assert reused is not None
    assert reused.reused_existing is True
    assert reused.asset_key == preview_key
    assert reused.width_px == 1879
    assert reused.height_px == 3000

    # When original SHA changes and preview is absent without Pillow, best_effort returns None cleanly.
    orig_bytes_2 = _make_png(240, 360)
    orig_sha_2 = compute_sha256_bytes(orig_bytes_2)
    orig_key_2 = "pages/lokmat/2026/12/20/mumbai-city/page_0002_bbbbbbbbbbbb.png"
    storage.store_bytes(orig_key_2, orig_bytes_2, expected_sha256=orig_sha_2, content_type="image/png")

    with patch.dict("sys.modules", {"PIL": None, "PIL.Image": None}):
        skipped = generate_and_store_page_preview(
            storage,
            original_image_key=orig_key_2,
            original_sha256=orig_sha_2,
            overwrite=False,
            best_effort=True,
        )
    assert skipped is None
    # Original remains untouched and intact.
    assert storage.verify_integrity(orig_key_2, orig_sha_2) is True


def test_read_service_serves_preview_and_original_with_provenance_and_rbac_parity(tmp_path) -> None:
    storage = LocalNewspaperStorage(root_dir=tmp_path)
    orig_bytes = _make_png(400, 640)
    orig_sha = compute_sha256_bytes(orig_bytes)
    orig_key = "pages/lokmat/2026/12/20/pune/page_0010_abcdef123456.png"
    storage.store_bytes(orig_key, orig_bytes, expected_sha256=orig_sha, content_type="image/png")

    preview_bytes = _make_minimal_vp8l_header(188, 300)
    preview_sha = compute_sha256_bytes(preview_bytes)
    preview_key = build_page_preview_key(original_image_key=orig_key, original_sha256=orig_sha, max_side_px=3000)
    storage.store_bytes(preview_key, preview_bytes, expected_sha256=preview_sha, content_type="image/webp")

    pub = SimpleNamespace(code="lokmat", display_name="Lokmat", language="mr", is_active=True)
    ed_id = uuid.uuid4()
    pg_id = uuid.uuid4()
    page = SimpleNamespace(
        id=pg_id,
        edition_id=ed_id,
        page_number=10,
        rendered_image_key=orig_key,
        rendered_image_sha256=orig_sha,
        ocr_text="मराठी चाचणी मजकूर",
        extraction_method="OCR",
        ocr_engine="paddleocr_gpu",
        ocr_model_version="PP-OCRv5",
        confidence=0.92,
        status=NewspaperPageStatus.COMPLETED.value,
        attempt_count=1,
        last_error=None,
    )
    edition = SimpleNamespace(
        id=ed_id,
        publication=pub,
        edition_code="pune",
        publish_date=date(2026, 12, 20),
        source_type="DIRECT_UPLOAD",
        status=NewspaperEditionStatus.COMPLETED.value,
        expected_page_count=1,
        metadata_json={"district_code": "MH-07"},
        updated_at=None,
        pages=[page],
    )

    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(tmp_path))
    svc = NewspaperReadService(settings=cfg)
    dg_user = SimpleNamespace(username="dg", role="DG State Admin", district_code=None)
    palghar_user = SimpleNamespace(username="palghar", role="District Collector", district_code="MH-03")

    class FakeSession:
        def get(self, _model, _id):
            return page

    with patch("eureka.newspaper.api_service.get_edition_with_pages", return_value=edition):
        meta = svc.get_page_metadata(FakeSession(), dg_user, ed_id, pg_id, storage=storage)
        assert meta.preview_available is True
        assert meta.preview_content_type == PREVIEW_DEFAULT_CONTENT_TYPE

        prev_img = svc.get_page_image(FakeSession(), storage, dg_user, ed_id, pg_id, variant="preview")
        assert prev_img.representation == "preview"
        assert prev_img.content_type == "image/webp"
        assert prev_img.sha256 == preview_sha
        assert prev_img.original_sha256 == orig_sha
        assert prev_img.sha256 != prev_img.original_sha256
        assert (prev_img.image_width_px, prev_img.image_height_px) == (188, 300)
        assert (prev_img.original_width_px, prev_img.original_height_px) == (400, 640)
        assert prev_img.preview_available is True

        orig_img = svc.get_page_image(FakeSession(), storage, dg_user, ed_id, pg_id, variant="original")
        assert orig_img.representation == "original"
        assert orig_img.content_type == "image/png"
        assert orig_img.sha256 == orig_sha
        assert (orig_img.image_width_px, orig_img.image_height_px) == (400, 640)
        assert (orig_img.original_width_px, orig_img.original_height_px) == (400, 640)

        # Invalid variant rejected cleanly.
        with pytest.raises(NewspaperServiceError) as bad_var:
            svc.get_page_image(FakeSession(), storage, dg_user, ed_id, pg_id, variant="thumbnail")
        assert bad_var.value.http_status == 400

        # RBAC parity: Palghar Collector denied BOTH original and preview.
        with pytest.raises(NewspaperServiceError) as denied_orig:
            svc.get_page_image(FakeSession(), storage, palghar_user, ed_id, pg_id, variant="original")
        assert denied_orig.value.http_status == 403
        with pytest.raises(NewspaperServiceError) as denied_prev:
            svc.get_page_image(FakeSession(), storage, palghar_user, ed_id, pg_id, variant="preview")
        assert denied_prev.value.http_status == 403

        # Missing preview after original key/sha changes returns 404 PREVIEW_UNAVAILABLE.
        storage.cleanup_orphans([preview_key])
        with pytest.raises(NewspaperServiceError) as missing_prev:
            svc.get_page_image(FakeSession(), storage, dg_user, ed_id, pg_id, variant="preview")
        assert missing_prev.value.http_status == 404
        assert missing_prev.value.error_code == "PREVIEW_UNAVAILABLE"
