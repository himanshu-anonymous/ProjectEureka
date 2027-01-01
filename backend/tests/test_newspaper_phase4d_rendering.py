"""Phase 4D verification suite for independent PDF page rendering & private PNG persistence."""

from __future__ import annotations

import io
import os
import struct
import subprocess
import sys
import uuid
import zlib
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

from eureka.core.config import Settings, get_settings
from eureka.newspaper.ocr.base import NonRetryableOCRError, PageProcessingRequest
from eureka.newspaper.rendering import (
    NewspaperPageRenderer,
    PDFRenderBackend,
    PDFRenderConfig,
    PyPDFium2RenderBackend,
    RenderedBitmap,
    RenderedPageAsset,
    StaleRenderClaimError,
    parse_png_dimensions,
    pypdfium2_page_counter,
)
from eureka.newspaper.storage import LocalNewspaperStorage, compute_sha256_bytes
from eureka.newspaper.validators import inspect_and_validate_pdf_bytes


def _make_png_bytes(width: int, height: int) -> bytes:
    """Create a minimal valid RGBA/RGB PNG buffer with exact IHDR dimensions without Pillow."""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanlines = b"".join(b"\x00" + (b"\x10\x20\x30" * width) for _ in range(height))
    idat_data = zlib.compress(raw_scanlines)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr_data)
        + _chunk(b"IDAT", idat_data)
        + _chunk(b"IEND", b"")
    )


def _make_synthetic_pdf(page_count: int = 2) -> bytes:
    leaf_objs = b"\n".join(
        f"{i + 3} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj".encode("ascii")
        for i in range(max(page_count, 1))
    )
    return (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        + f"2 0 obj\n<< /Type /Pages /Count {page_count} >>\nendobj\n".encode("ascii")
        + leaf_objs
        + b"\n%%EOF\n"
    )


def _make_request(
    *,
    page_number: int = 1,
    original_asset_key: str = "originals/loksatta/2026/12/15/mumbai/source_abc.pdf",
    original_sha256: str = "a" * 64,
    rendered_image_key: str | None = None,
    rendered_image_sha256: str | None = None,
) -> PageProcessingRequest:
    return PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_number=page_number,
        publication_code="loksatta",
        edition_code="mumbai",
        publish_date=date(2026, 12, 15),
        original_asset_key=original_asset_key,
        original_sha256=original_sha256,
        rendered_image_key=rendered_image_key,
        rendered_image_sha256=rendered_image_sha256,
        attempt_number=1,
        language="mr",
    )


class _StubRenderBackend:
    """In-memory stub PDFRenderBackend recording calls and returning deterministic PNGs."""

    def __init__(self, *, page_count: int = 3, width_px: int = 800, height_px: int = 1200) -> None:
        self.page_count = page_count
        self.width_px = width_px
        self.height_px = height_px
        self.calls: List[tuple[int, int, PDFRenderConfig]] = []

    def render_page(self, pdf_bytes: bytes, page_number: int, config: PDFRenderConfig) -> RenderedBitmap:
        self.calls.append((len(pdf_bytes), page_number, config))
        if page_number < 1:
            raise NonRetryableOCRError("Invalid page number", error_code="INVALID_PAGE_NUMBER")
        if page_number > self.page_count:
            raise NonRetryableOCRError("Out of range", error_code="PAGE_OUT_OF_RANGE")
        png_bytes = _make_png_bytes(self.width_px, self.height_px)
        return RenderedBitmap(
            png_bytes=png_bytes,
            width_px=self.width_px,
            height_px=self.height_px,
            page_number=page_number,
            page_count=self.page_count,
            effective_dpi=float(config.dpi),
            downscaled=False,
            renderer_name="stub_pdf_renderer",
            renderer_version="stub-1.0",
        )


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_lazy_imports_never_load_native_pdf_or_image_libs_on_module_import() -> None:
    backend_src = str(Path(__file__).resolve().parent.parent / "src")
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{backend_src}{os.pathsep}{existing_pp}" if existing_pp else backend_src
    script = (
        "import sys; "
        "import eureka.newspaper.rendering as r; "
        "loaded = [m for m in ('pypdfium2', 'PIL', 'fitz', 'pymupdf') if m in sys.modules]; "
        "assert not loaded, f'Unexpected eager imports: {loaded}'; "
        "assert r.PDFRenderConfig().dpi == 300"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Subprocess failed: {proc.stderr}\n{proc.stdout}"


def test_config_from_settings_and_validation() -> None:
    cfg_settings = Settings(
        NEWSPAPER_RENDER_DPI=240,
        NEWSPAPER_RENDER_MAX_DIMENSION_PX=9000,
        NEWSPAPER_RENDER_MAX_PIXELS=64_000_000,
    )
    cfg = PDFRenderConfig.from_settings(cfg_settings)
    assert cfg.dpi == 240
    assert cfg.max_width_px == 9000
    assert cfg.max_height_px == 9000
    assert cfg.max_pixels == 64_000_000
    assert cfg.downscale_oversized is True
    assert cfg.image_format == "png"
    assert cfg.compress_level == 6

    with pytest.raises(ValueError):
        PDFRenderConfig(dpi=0)
    with pytest.raises(ValueError):
        PDFRenderConfig(image_format="jpeg")
    with pytest.raises(ValueError):
        PDFRenderConfig(compress_level=10)


def test_fail_closed_when_pypdfium2_or_pillow_uninstalled(monkeypatch: pytest.MonkeyPatch) -> None:
    pdf_bytes = _make_synthetic_pdf(1)
    backend = PyPDFium2RenderBackend()

    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    with pytest.raises(NonRetryableOCRError) as exc_render:
        backend.render_page(pdf_bytes, 1, PDFRenderConfig())
    assert exc_render.value.error_code == "PDF_RENDERER_UNAVAILABLE"

    with pytest.raises(NonRetryableOCRError) as exc_counter:
        pypdfium2_page_counter(pdf_bytes)
    assert exc_counter.value.error_code == "PDF_RENDERER_UNAVAILABLE"

    # Also verify PIL missing triggers PDF_RENDERER_UNAVAILABLE even if pypdfium2 exists
    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.setitem(sys.modules, "PIL.Image", None)
    with pytest.raises(NonRetryableOCRError) as exc_pil:
        backend.render_page(pdf_bytes, 1, PDFRenderConfig())
    assert exc_pil.value.error_code == "PDF_RENDERER_UNAVAILABLE"


def test_pdf_rendering_atomic_storage_and_1based_provenance(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "assets")
    pdf_bytes = _make_synthetic_pdf(page_count=3)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    orig_key = "originals/loksatta/2026/12/15/mumbai/source_test.pdf"
    storage.store_bytes(orig_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    stub_backend = _StubRenderBackend(page_count=3, width_px=120, height_px=180)
    assert isinstance(stub_backend, PDFRenderBackend)
    assert isinstance(PyPDFium2RenderBackend(), PDFRenderBackend)
    renderer = NewspaperPageRenderer(backend=stub_backend, config=PDFRenderConfig(dpi=300))

    req = _make_request(page_number=2, original_asset_key=orig_key, original_sha256=pdf_sha)
    updated_req, asset = renderer.ensure_page_rendered(storage, req)

    assert len(stub_backend.calls) == 1
    assert stub_backend.calls[0][1] == 2
    assert asset.reused_existing is False
    assert asset.page_number == 2
    assert asset.page_count == 3
    assert asset.width_px == 120
    assert asset.height_px == 180
    assert asset.dpi == 300
    assert asset.effective_dpi == 300.0
    assert asset.downscaled is False
    assert asset.renderer_name == "stub_pdf_renderer"
    assert asset.asset_key.startswith("pages/loksatta/2026/12/15/mumbai/page_0002_")
    assert asset.asset_key.endswith(".png")

    assert updated_req.rendered_image_key == asset.asset_key
    assert updated_req.rendered_image_sha256 == asset.sha256
    assert storage.exists(asset.asset_key)
    assert storage.verify_integrity(asset.asset_key, asset.sha256)
    persisted_bytes = storage.read_bytes(asset.asset_key, expected_sha256=asset.sha256)
    assert parse_png_dimensions(persisted_bytes) == (120, 180)


def test_image_origin_and_pdf_retry_reuse_skip_rendering(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "assets")
    stub_backend = _StubRenderBackend(page_count=2, width_px=64, height_px=96)
    renderer = NewspaperPageRenderer(backend=stub_backend, config=PDFRenderConfig(dpi=200))

    # 1. Image-origin ZIP PNG page reused with 0 render calls (including PNG IHDR parsing without Pillow)
    zip_bytes = b"PK\x03\x04dummy-zip-archive"
    zip_sha = compute_sha256_bytes(zip_bytes)
    zip_key = "originals/sakal/2026/12/15/pune/source_zip.zip"
    storage.store_bytes(zip_key, zip_bytes, expected_sha256=zip_sha, content_type="application/zip")

    png_bytes = _make_png_bytes(45, 70)
    png_sha = compute_sha256_bytes(png_bytes)
    png_key = "pages/sakal/2026/12/15/pune/page_0001_zip001.png"
    storage.store_bytes(png_key, png_bytes, expected_sha256=png_sha, content_type="image/png")

    zip_req = _make_request(
        page_number=1,
        original_asset_key=zip_key,
        original_sha256=zip_sha,
        rendered_image_key=png_key,
        rendered_image_sha256=png_sha,
    )
    out_req, out_asset = renderer.ensure_page_rendered(storage, zip_req)
    assert len(stub_backend.calls) == 0
    assert out_req == zip_req
    assert out_asset.reused_existing is True
    assert out_asset.asset_key == png_key
    assert out_asset.sha256 == png_sha
    assert out_asset.width_px == 45
    assert out_asset.height_px == 70
    assert out_asset.dpi is None

    # 2. Non-PNG image-origin (JPEG) with rendered_image_sha256=None reuses via read_bytes + fallback None dims
    jpg_bytes = b"\xff\xd8\xff\xe0dummy-jpeg-payload"
    jpg_sha = compute_sha256_bytes(jpg_bytes)
    jpg_key = "pages/sakal/2026/12/15/pune/page_0002_zip002.jpg"
    storage.store_bytes(jpg_key, jpg_bytes, content_type="image/jpeg")

    jpg_req = _make_request(
        page_number=2,
        original_asset_key=zip_key,
        original_sha256=zip_sha,
        rendered_image_key=jpg_key,
        rendered_image_sha256=None,
    )
    out_jpg_req, out_jpg_asset = renderer.ensure_page_rendered(storage, jpg_req)
    assert len(stub_backend.calls) == 0
    assert out_jpg_req == jpg_req
    assert out_jpg_asset.reused_existing is True
    assert out_jpg_asset.sha256 == jpg_sha
    assert out_jpg_asset.width_px is None
    assert out_jpg_asset.height_px is None

    # 3. PDF-origin page already rendered -> retry reuses existing image without re-rendering
    pdf_bytes = _make_synthetic_pdf(2)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    pdf_key = "originals/loksatta/2026/12/15/mumbai/source_retry.pdf"
    storage.store_bytes(pdf_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    first_req = _make_request(page_number=1, original_asset_key=pdf_key, original_sha256=pdf_sha)
    rendered_req, first_asset = renderer.ensure_page_rendered(storage, first_req)
    assert len(stub_backend.calls) == 1
    assert first_asset.reused_existing is False

    retry_req, retry_asset = renderer.ensure_page_rendered(storage, rendered_req)
    assert len(stub_backend.calls) == 1  # Zero re-rendering on retry
    assert retry_req == rendered_req
    assert retry_asset.reused_existing is True
    assert retry_asset.asset_key == first_asset.asset_key
    assert retry_asset.sha256 == first_asset.sha256
    assert retry_asset.width_px == 64
    assert retry_asset.height_px == 96


def test_corrupt_or_missing_cache_rerenders_pdf_but_fails_image_origin(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "assets")
    stub_backend = _StubRenderBackend(page_count=2, width_px=50, height_px=80)
    renderer = NewspaperPageRenderer(backend=stub_backend, config=PDFRenderConfig(dpi=150))

    # A. Image-origin missing or corrupt MUST fail closed with NonRetryableOCRError
    zip_key = "originals/sakal/2026/12/15/pune/source_zip.zip"
    zip_bytes = b"PK\x03\x04zip"
    zip_sha = compute_sha256_bytes(zip_bytes)
    storage.store_bytes(zip_key, zip_bytes, expected_sha256=zip_sha)

    missing_zip_req = _make_request(
        original_asset_key=zip_key,
        original_sha256=zip_sha,
        rendered_image_key="pages/sakal/2026/12/15/pune/page_0001_missing.png",
        rendered_image_sha256="b" * 64,
    )
    with pytest.raises(NonRetryableOCRError) as exc_miss:
        renderer.ensure_page_rendered(storage, missing_zip_req)
    assert exc_miss.value.error_code == "MISSING_RENDERED_IMAGE"

    corrupt_zip_img_key = "pages/sakal/2026/12/15/pune/page_0001_corrupt.png"
    storage.store_bytes(corrupt_zip_img_key, b"corrupted-bytes")
    corrupt_zip_req = _make_request(
        original_asset_key=zip_key,
        original_sha256=zip_sha,
        rendered_image_key=corrupt_zip_img_key,
        rendered_image_sha256="c" * 64,
    )
    with pytest.raises(NonRetryableOCRError) as exc_corr:
        renderer.ensure_page_rendered(storage, corrupt_zip_req)
    assert exc_corr.value.error_code == "CORRUPT_RENDERED_IMAGE"
    assert len(stub_backend.calls) == 0

    # B. PDF-origin missing cache -> safely re-renders from SHA-256-verified original PDF
    pdf_bytes = _make_synthetic_pdf(2)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    pdf_key = "originals/loksatta/2026/12/15/mumbai/source_cache.pdf"
    storage.store_bytes(pdf_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    pdf_missing_cache_req = _make_request(
        page_number=1,
        original_asset_key=pdf_key,
        original_sha256=pdf_sha,
        rendered_image_key="pages/loksatta/2026/12/15/mumbai/page_0001_gone.png",
        rendered_image_sha256="d" * 64,
    )
    repaired_req, repaired_asset = renderer.ensure_page_rendered(storage, pdf_missing_cache_req)
    assert len(stub_backend.calls) == 1
    assert repaired_asset.reused_existing is False
    assert repaired_req.rendered_image_key != pdf_missing_cache_req.rendered_image_key
    assert storage.verify_integrity(repaired_asset.asset_key, repaired_asset.sha256)

    # C. PDF-origin corrupt cache (SHA mismatch on disk) -> safely re-renders from original PDF
    storage.resolve_path(repaired_asset.asset_key).write_bytes(b"tampered-png-bytes")
    repaired_req2, repaired_asset2 = renderer.ensure_page_rendered(storage, repaired_req)
    assert len(stub_backend.calls) == 2
    assert repaired_asset2.reused_existing is False
    assert repaired_asset2.asset_key != repaired_asset.asset_key
    assert storage.verify_integrity(repaired_asset2.asset_key, repaired_asset2.sha256)


def test_stale_claim_callback_cleans_orphan_and_preserves_winner_asset(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "assets")
    pdf_bytes = _make_synthetic_pdf(2)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    pdf_key = "originals/loksatta/2026/12/15/mumbai/source_race.pdf"
    storage.store_bytes(pdf_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    # Winner worker previously persisted valid page 1 PNG
    winner_png = _make_png_bytes(100, 150)
    winner_sha = compute_sha256_bytes(winner_png)
    winner_key = "pages/loksatta/2026/12/15/mumbai/page_0001_winner.png"
    storage.store_bytes(winner_key, winner_png, expected_sha256=winner_sha, content_type="image/png")

    renderer = NewspaperPageRenderer(backend=_StubRenderBackend(page_count=2, width_px=100, height_px=150))
    stale_req = _make_request(page_number=1, original_asset_key=pdf_key, original_sha256=pdf_sha)

    seen_keys: List[str] = []

    def _reject_stale(asset: RenderedPageAsset) -> bool:
        seen_keys.append(asset.asset_key)
        assert storage.exists(asset.asset_key)  # Written atomically before callback
        return False

    with pytest.raises(StaleRenderClaimError) as exc:
        renderer.ensure_page_rendered(storage, stale_req, on_rendered_asset=_reject_stale)
    assert exc.value.error_code == "STALE_PAGE_CLAIM"
    assert isinstance(exc.value, NonRetryableOCRError)

    assert len(seen_keys) == 1
    assert not storage.exists(seen_keys[0])  # Stale worker's orphan PNG was deleted
    assert storage.read_bytes(winner_key, expected_sha256=winner_sha) == winner_png  # Winner untouched

    # Callback raising DB error also triggers orphan cleanup
    seen_exc_keys: List[str] = []

    def _raise_db_err(asset: RenderedPageAsset) -> bool:
        seen_exc_keys.append(asset.asset_key)
        raise RuntimeError("transient db error during CAS")

    with pytest.raises(RuntimeError, match="transient db error"):
        renderer.ensure_page_rendered(storage, stale_req, on_rendered_asset=_raise_db_err)
    assert len(seen_exc_keys) == 1
    assert not storage.exists(seen_exc_keys[0])


def test_corrupt_or_missing_original_pdf_and_out_of_range_pages(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "assets")
    renderer = NewspaperPageRenderer(backend=_StubRenderBackend(page_count=2))

    missing_orig_req = _make_request(
        original_asset_key="originals/loksatta/2026/12/15/mumbai/missing.pdf",
        original_sha256="a" * 64,
    )
    with pytest.raises(NonRetryableOCRError) as exc_missing:
        renderer.ensure_page_rendered(storage, missing_orig_req)
    assert exc_missing.value.error_code == "MISSING_ORIGINAL_ASSET"

    pdf_bytes = _make_synthetic_pdf(2)
    orig_key = "originals/loksatta/2026/12/15/mumbai/corrupt.pdf"
    storage.store_bytes(orig_key, pdf_bytes)
    bad_sha_req = _make_request(original_asset_key=orig_key, original_sha256="f" * 64)
    with pytest.raises(NonRetryableOCRError) as exc_bad_sha:
        renderer.ensure_page_rendered(storage, bad_sha_req)
    assert exc_bad_sha.value.error_code == "CORRUPT_ORIGINAL_ASSET"

    valid_sha = compute_sha256_bytes(pdf_bytes)
    out_of_range_req = _make_request(page_number=3, original_asset_key=orig_key, original_sha256=valid_sha)
    with pytest.raises(NonRetryableOCRError) as exc_oor:
        renderer.ensure_page_rendered(storage, out_of_range_req)
    assert exc_oor.value.error_code == "PAGE_OUT_OF_RANGE"


def test_bounded_dimensions_downscaling_rejection_and_resource_close_with_mocked_pdfium(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: List[str] = []

    class _FakePILImg:
        def __init__(self, w: int, h: int) -> None:
            self.size = (w, h)

        def resize(self, new_size, _resample):
            return _FakePILImg(new_size[0], new_size[1])

        def save(self, buf, format="PNG", compress_level=6):
            buf.write(_make_png_bytes(self.size[0], self.size[1]))

        def close(self) -> None:
            events.append("pil.close")

    class _FakeBitmap:
        def __init__(self, w: int, h: int) -> None:
            self._w = w
            self._h = h

        def to_pil(self):
            return _FakePILImg(self._w, self._h)

        def close(self) -> None:
            events.append("bitmap.close")

    class _FakePage:
        def __init__(self, w_pt: float, h_pt: float) -> None:
            self._w_pt = w_pt
            self._h_pt = h_pt

        def get_size(self):
            return (self._w_pt, self._h_pt)

        def render(self, scale: float = 1.0):
            events.append(f"render:{scale:.6f}")
            return _FakeBitmap(max(1, round(self._w_pt * scale)), max(1, round(self._h_pt * scale)))

        def close(self) -> None:
            events.append("page.close")

    class _FakeDoc:
        def __init__(self, raw_pdf: bytes) -> None:
            self._pages = [_FakePage(720.0, 1440.0), _FakePage(360.0, 720.0)]

        def __len__(self) -> int:
            return len(self._pages)

        def __getitem__(self, idx: int):
            return self._pages[idx]

        def close(self) -> None:
            events.append("doc.close")

    fake_pdfium = SimpleNamespace(PdfDocument=_FakeDoc)
    fake_pil_image = SimpleNamespace(Resampling=SimpleNamespace(LANCZOS="lanczos"))
    fake_pil = SimpleNamespace(__version__="10.0.0", Image=fake_pil_image)
    monkeypatch.setitem(sys.modules, "pypdfium2", fake_pdfium)
    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_pil_image)

    pdf_bytes = _make_synthetic_pdf(2)
    backend = PyPDFium2RenderBackend()

    # 1. Oversized page (720pt x 1440pt @ 300dpi => 3000 x 6000 px) clamped to max_height_px=1500 => 750 x 1500
    clamped_cfg = PDFRenderConfig(dpi=300, max_width_px=2000, max_height_px=1500, max_pixels=10_000_000)
    bm = backend.render_page(pdf_bytes, 1, clamped_cfg)
    assert bm.downscaled is True
    assert bm.width_px == 750
    assert bm.height_px == 1500
    assert bm.effective_dpi == pytest.approx(75.0)
    assert bm.page_number == 1
    assert bm.page_count == 2
    assert parse_png_dimensions(bm.png_bytes) == (750, 1500)
    assert "bitmap.close" in events and "page.close" in events and "doc.close" in events

    # 2. Max pixels bound clamps proportionally when width/height individually fit
    events.clear()
    px_cfg = PDFRenderConfig(dpi=300, max_width_px=12000, max_height_px=12000, max_pixels=450_000)
    bm_px = backend.render_page(pdf_bytes, 1, px_cfg)
    assert bm_px.downscaled is True
    assert bm_px.width_px * bm_px.height_px <= 450_000
    assert bm_px.effective_dpi < 300.0

    # 3. downscale_oversized=False rejects oversized pages with PDF_PAGE_DIMENSIONS_EXCEEDED and still closes page/doc
    events.clear()
    strict_cfg = PDFRenderConfig(dpi=300, max_width_px=2000, max_height_px=1500, downscale_oversized=False)
    with pytest.raises(NonRetryableOCRError) as exc_dim:
        backend.render_page(pdf_bytes, 1, strict_cfg)
    assert exc_dim.value.error_code == "PDF_PAGE_DIMENSIONS_EXCEEDED"
    assert "page.close" in events and "doc.close" in events

    # 4. Page validation errors + page counter
    with pytest.raises(NonRetryableOCRError) as exc_inv:
        backend.render_page(pdf_bytes, 0, clamped_cfg)
    assert exc_inv.value.error_code == "INVALID_PAGE_NUMBER"

    with pytest.raises(NonRetryableOCRError) as exc_empty:
        backend.render_page(b"", 1, clamped_cfg)
    assert exc_empty.value.error_code == "EMPTY_PDF_PAYLOAD"

    with pytest.raises(NonRetryableOCRError) as exc_oor:
        backend.render_page(pdf_bytes, 3, clamped_cfg)
    assert exc_oor.value.error_code == "PAGE_OUT_OF_RANGE"

    assert pypdfium2_page_counter(pdf_bytes) == 2

    # 5. Zero-page PDF document fails closed
    class _EmptyDoc:
        def __init__(self, _raw: bytes) -> None:
            pass

        def __len__(self) -> int:
            return 0

        def close(self) -> None:
            events.append("empty_doc.close")

    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=_EmptyDoc))
    with pytest.raises(NonRetryableOCRError) as exc_zero:
        backend.render_page(pdf_bytes, 1, clamped_cfg)
    assert exc_zero.value.error_code == "EMPTY_PDF_DOCUMENT"
    with pytest.raises(NonRetryableOCRError) as exc_zero_cnt:
        pypdfium2_page_counter(pdf_bytes)
    assert exc_zero_cnt.value.error_code == "EMPTY_PDF_DOCUMENT"


def test_live_pypdfium2_and_pillow_rendering_end_to_end(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    Image = pytest.importorskip("PIL.Image")

    # Build a real 3-page PDF where each page has a distinct solid color and page 3 is oversized
    p1 = Image.new("RGB", (612, 792), color=(20, 60, 220))   # blue
    p2 = Image.new("RGB", (612, 792), color=(220, 30, 30))   # red
    p3 = Image.new("RGB", (1440, 1440), color=(20, 190, 40))  # green (20x20in @ 72pt/in)
    pdf_buf = io.BytesIO()
    try:
        p1.save(pdf_buf, format="PDF", resolution=72.0, save_all=True, append_images=[p2, p3])
    finally:
        p1.close()
        p2.close()
        p3.close()
    pdf_bytes = pdf_buf.getvalue()

    # Verify pypdfium2_page_counter works directly and as validators.PDFPageCounter
    assert pypdfium2_page_counter(pdf_bytes) == 3
    validated = inspect_and_validate_pdf_bytes(pdf_bytes, custom_page_counter=pypdfium2_page_counter)
    assert validated.page_count == 3

    storage = LocalNewspaperStorage(tmp_path / "live_assets")
    orig_key = "originals/loksatta/2026/12/15/mumbai/live_3p.pdf"
    storage.store_bytes(orig_key, pdf_bytes, expected_sha256=validated.sha256, content_type="application/pdf")

    # Render page 2 at 144 DPI -> verify red color (not page 1 blue!) and exact persistence
    renderer = NewspaperPageRenderer(
        backend=PyPDFium2RenderBackend(),
        config=PDFRenderConfig(dpi=144, max_width_px=4000, max_height_px=4000, max_pixels=16_000_000),
    )
    req_p2 = _make_request(page_number=2, original_asset_key=orig_key, original_sha256=validated.sha256)
    updated_p2, asset_p2 = renderer.ensure_page_rendered(storage, req_p2)

    assert asset_p2.reused_existing is False
    assert asset_p2.page_number == 2
    assert asset_p2.page_count == 3
    assert asset_p2.dpi == 144
    assert asset_p2.effective_dpi == 144.0
    assert asset_p2.downscaled is False
    assert asset_p2.width_px >= 1200 and asset_p2.height_px >= 1500
    assert updated_p2.rendered_image_key == asset_p2.asset_key
    assert updated_p2.rendered_image_sha256 == asset_p2.sha256

    raw_png = storage.read_bytes(asset_p2.asset_key, expected_sha256=asset_p2.sha256)
    with Image.open(io.BytesIO(raw_png)) as im:
        assert im.size == (asset_p2.width_px, asset_p2.height_px)
        r, g, b = im.convert("RGB").getpixel((im.width // 2, im.height // 2))
        assert r > 180 and g < 60 and b < 60

    # Render oversized page 3 at 300 DPI (unbounded 6000x6000 = 36M px) with tight 1500x1500 cap
    bounded_renderer = NewspaperPageRenderer(
        backend=PyPDFium2RenderBackend(),
        config=PDFRenderConfig(dpi=300, max_width_px=1500, max_height_px=1500, max_pixels=2_250_000),
    )
    req_p3 = _make_request(page_number=3, original_asset_key=orig_key, original_sha256=validated.sha256)
    _, asset_p3 = bounded_renderer.ensure_page_rendered(storage, req_p3)
    assert asset_p3.downscaled is True
    assert asset_p3.width_px is not None and asset_p3.width_px <= 1500
    assert asset_p3.height_px is not None and asset_p3.height_px <= 1500
    assert (asset_p3.width_px * asset_p3.height_px) <= 2_250_000
    assert asset_p3.effective_dpi is not None and asset_p3.effective_dpi < 300.0
    with Image.open(io.BytesIO(storage.read_bytes(asset_p3.asset_key, expected_sha256=asset_p3.sha256))) as im_p3:
        r3, g3, b3 = im_p3.convert("RGB").getpixel((im_p3.width // 2, im_p3.height // 2))
        assert g3 > 150 and r3 < 60 and b3 < 60  # page 3 green

    # Also test max_pixels-only clamping when width/height bounds alone would allow full render
    pixel_cap_renderer = NewspaperPageRenderer(
        backend=PyPDFium2RenderBackend(),
        config=PDFRenderConfig(dpi=300, max_width_px=12000, max_height_px=12000, max_pixels=1_000_000),
    )
    _, asset_p3_px = pixel_cap_renderer.ensure_page_rendered(storage, req_p3)
    assert asset_p3_px.downscaled is True
    assert asset_p3_px.width_px is not None and asset_p3_px.height_px is not None
    assert (asset_p3_px.width_px * asset_p3_px.height_px) <= 1_000_000
    assert asset_p3_px.effective_dpi is not None and asset_p3_px.effective_dpi == pytest.approx(50.0, rel=0.05)

    # Verify downscale_oversized=False rejects oversized page 3
    strict_renderer = NewspaperPageRenderer(
        backend=PyPDFium2RenderBackend(),
        config=PDFRenderConfig(dpi=300, max_width_px=1500, max_height_px=1500, downscale_oversized=False),
    )
    with pytest.raises(NonRetryableOCRError) as exc_oversized:
        strict_renderer.ensure_page_rendered(storage, req_p3)
    assert exc_oversized.value.error_code == "PDF_PAGE_DIMENSIONS_EXCEEDED"

    # Out-of-range page 4
    req_p4 = _make_request(page_number=4, original_asset_key=orig_key, original_sha256=validated.sha256)
    with pytest.raises(NonRetryableOCRError) as exc_oor:
        renderer.ensure_page_rendered(storage, req_p4)
    assert exc_oor.value.error_code == "PAGE_OUT_OF_RANGE"

    # Confirm AGPL PyMuPDF was never imported during live rendering
    assert "fitz" not in sys.modules
    assert "pymupdf" not in sys.modules
