"""Independent PDF page rendering and private PNG persistence for Newspaper pages (Phase 4D).

Licensing & isolation:
- Uses lazy imports of permissive `pypdfium2` (BSD-3-Clause / Apache-2.0) and `Pillow` inside
  `PyPDFium2RenderBackend` and `pypdfium2_page_counter` so API containers without native rendering
  libraries can import this module cleanly without pulling in C/image binaries.
- Never imports AGPL `pymupdf` (`fitz`).
- Never silently fabricates placeholder images or swallows storage integrity errors.
"""

from __future__ import annotations

import importlib.metadata
import io
import logging
import math
import struct
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Optional, Protocol, Tuple, runtime_checkable

from eureka.newspaper.ocr.base import NonRetryableOCRError, PageProcessingRequest
from eureka.newspaper.storage import (
    AssetNotFoundError,
    InvalidAssetKeyError,
    LocalNewspaperStorage,
    NewspaperStorageError,
    StorageIntegrityError,
    build_page_image_key,
    build_page_preview_key,
    compute_sha256_bytes,
)

if TYPE_CHECKING:
    from eureka.core.config import Settings

logger = logging.getLogger("eureka.newspaper.rendering")

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Phase 5C.1 benchmark-selected preview policy (3000px WebP q=82 preserves small Devanagari glyphs
# while reducing compressed transfer ~90% and decoded RGBA memory ~78-91% on 300 DPI broadsheets).
PREVIEW_DEFAULT_MAX_SIDE_PX = 3000
PREVIEW_DEFAULT_QUALITY = 82
PREVIEW_DEFAULT_FORMAT = "webp"
PREVIEW_DEFAULT_EXTENSION = ".webp"
PREVIEW_DEFAULT_CONTENT_TYPE = "image/webp"
PREVIEW_MIN_SOURCE_SIDE_PX = 2000
PREVIEW_PROFILE_ID = "webp_q82_v1"


@dataclass(frozen=True)
class PreviewAssetRecord:
    """Metadata describing a verified reused or newly generated derived page preview."""

    asset_key: str
    sha256: str
    size_bytes: int
    width_px: Optional[int]
    height_px: Optional[int]
    content_type: str
    original_sha256: str
    max_side_px: int
    reused_existing: bool


class StaleRenderClaimError(NonRetryableOCRError):
    """Raised when a stale worker loses its claim token while committing a rendered page asset."""

    def __init__(
        self,
        message: str = "Page claim token is no longer active; rendered asset discarded.",
        *,
        error_code: str = "STALE_PAGE_CLAIM",
    ) -> None:
        super().__init__(message, error_code=error_code)


@dataclass(frozen=True)
class PDFRenderConfig:
    """Bounded configuration controlling permissive PDF-to-PNG page rendering."""

    dpi: int = 300
    max_width_px: int = 12000
    max_height_px: int = 12000
    max_pixels: int = 100_000_000
    downscale_oversized: bool = True
    image_format: str = "png"
    compress_level: int = 6

    def __post_init__(self) -> None:
        if self.dpi < 1:
            raise ValueError(f"PDFRenderConfig.dpi must be >= 1, got {self.dpi}.")
        if self.max_width_px < 1 or self.max_height_px < 1 or self.max_pixels < 1:
            raise ValueError(
                "PDFRenderConfig dimension and pixel limits must be >= 1, got "
                f"({self.max_width_px}, {self.max_height_px}, {self.max_pixels})."
            )
        fmt = (self.image_format or "").strip().lower()
        if fmt != "png":
            raise ValueError(
                f"Unsupported PDFRenderConfig.image_format {self.image_format!r}; only 'png' is supported."
            )
        if fmt != self.image_format:
            object.__setattr__(self, "image_format", fmt)
        if not (0 <= self.compress_level <= 9):
            raise ValueError(
                f"PDFRenderConfig.compress_level must be between 0 and 9, got {self.compress_level}."
            )

    @classmethod
    def from_settings(cls, settings: Optional["Settings"] = None) -> "PDFRenderConfig":
        """Build render configuration from Project EUREKA Settings."""
        if settings is None:
            from eureka.core.config import get_settings

            cfg = get_settings()
        else:
            cfg = settings
        max_dim = int(cfg.NEWSPAPER_RENDER_MAX_DIMENSION_PX)
        return cls(
            dpi=int(cfg.NEWSPAPER_RENDER_DPI),
            max_width_px=max_dim,
            max_height_px=max_dim,
            max_pixels=int(cfg.NEWSPAPER_RENDER_MAX_PIXELS),
        )


@dataclass(frozen=True)
class RenderedBitmap:
    """In-memory bounded PNG bitmap returned by a PDFRenderBackend."""

    png_bytes: bytes
    width_px: int
    height_px: int
    page_number: int
    page_count: int
    effective_dpi: float
    downscaled: bool
    renderer_name: str
    renderer_version: str


@dataclass(frozen=True)
class RenderedPageAsset:
    """Metadata describing a verified reused image or newly persisted rendered page PNG."""

    asset_key: str
    sha256: str
    size_bytes: int
    width_px: Optional[int]
    height_px: Optional[int]
    dpi: Optional[int]
    effective_dpi: Optional[float]
    page_number: int
    page_count: Optional[int]
    reused_existing: bool
    downscaled: bool
    renderer_name: str
    renderer_version: str


@runtime_checkable
class PDFRenderBackend(Protocol):
    """Pluggable PDF page rasterization backend keeping native render libs optional in API venv."""

    def render_page(
        self,
        pdf_bytes: bytes,
        page_number: int,
        config: PDFRenderConfig,
    ) -> RenderedBitmap:
        """Render 1-based `page_number` into bounded PNG bytes."""


def parse_png_dimensions(payload: bytes) -> Tuple[Optional[int], Optional[int]]:
    """Parse (width_px, height_px) from a PNG IHDR header without requiring Pillow."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) < 24:
        return None, None
    if payload[:8] != PNG_SIGNATURE or payload[12:16] != b"IHDR":
        return None, None
    chunk_len = struct.unpack(">I", payload[8:12])[0]
    if chunk_len < 8:
        return None, None
    width_px, height_px = struct.unpack(">II", payload[16:24])
    if width_px < 1 or height_px < 1:
        return None, None
    return int(width_px), int(height_px)


def parse_jpeg_dimensions(payload: bytes) -> Tuple[Optional[int], Optional[int]]:
    """Parse JPEG SOF0..SOF15 frame dimensions purely from raw bytes (no Pillow dependency)."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) < 4:
        return None, None
    if payload[:2] != b"\xff\xd8":
        return None, None
    idx = 2
    n = len(payload)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
    }
    while idx < n:
        if payload[idx] != 0xFF:
            idx += 1
            continue
        while idx < n and payload[idx] == 0xFF:
            idx += 1
        if idx >= n:
            break
        marker = payload[idx]
        idx += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:  # Start of Scan — no frame header follows
            break
        if idx + 2 > n:
            break
        seg_len = struct.unpack(">H", payload[idx : idx + 2])[0]
        if seg_len < 2 or idx + seg_len > n:
            break
        if marker in sof_markers and seg_len >= 7:
            h, w = struct.unpack(">HH", payload[idx + 3 : idx + 7])
            if w >= 1 and h >= 1:
                return int(w), int(h)
            return None, None
        idx += seg_len
    return None, None


def parse_webp_dimensions(payload: bytes) -> Tuple[Optional[int], Optional[int]]:
    """Parse WebP VP8 / VP8L / VP8X canvas dimensions purely from raw bytes (no Pillow)."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) < 25:
        return None, None
    if payload[:4] != b"RIFF" or payload[8:12] != b"WEBP":
        return None, None
    chunk = payload[12:16]
    if chunk == b"VP8X" and len(payload) >= 30:
        w = 1 + int.from_bytes(payload[24:27], "little")
        h = 1 + int.from_bytes(payload[27:30], "little")
        return (int(w), int(h)) if (w >= 1 and h >= 1) else (None, None)
    if chunk == b"VP8L" and len(payload) >= 25 and payload[20] == 0x2F:
        b0, b1, b2, b3 = payload[21:25]
        w = 1 + (((b1 & 0x3F) << 8) | b0)
        h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
        return (int(w), int(h)) if (w >= 1 and h >= 1) else (None, None)
    if chunk == b"VP8 " and len(payload) >= 30 and payload[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", payload[26:30])
        w &= 0x3FFF
        h &= 0x3FFF
        return (int(w), int(h)) if (w >= 1 and h >= 1) else (None, None)
    return None, None


def parse_image_dimensions(payload: bytes, ext: str) -> Tuple[Optional[int], Optional[int]]:
    """Dispatch stdlib header dimension parser for PNG, JPEG, and WebP (TIFF returns None)."""
    norm = (ext or "").strip().lower()
    if norm == ".png":
        return parse_png_dimensions(payload)
    if norm in (".jpg", ".jpeg"):
        return parse_jpeg_dimensions(payload)
    if norm == ".webp":
        return parse_webp_dimensions(payload)
    return None, None


def is_valid_webp_preview_bytes(payload: bytes, *, verify_decode: bool = False) -> bool:
    """Validate WebP RIFF container completeness and positive canvas dimensions."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) < 25:
        return False
    if payload[:4] != b"RIFF" or payload[8:12] != b"WEBP":
        return False
    riff_size = struct.unpack("<I", payload[4:8])[0]
    if riff_size < 16 or len(payload) != riff_size + 8:
        return False
    dims = parse_webp_dimensions(payload)
    if dims[0] is None or dims[1] is None:
        return False
    if verify_decode:
        try:
            from PIL import Image
        except ImportError:
            return True
        try:
            with Image.open(io.BytesIO(payload)) as img:
                img.verify()
        except Exception:
            return False
    return True


def get_page_preview_key_if_present(
    storage: LocalNewspaperStorage,
    original_image_key: Optional[str],
    original_sha256: Optional[str],
    *,
    max_side_px: int = PREVIEW_DEFAULT_MAX_SIDE_PX,
) -> Optional[str]:
    """Return deterministic preview asset key if present on disk (stat-only, zero full read)."""
    if not original_image_key or not original_sha256:
        return None
    try:
        key = build_page_preview_key(
            original_image_key=original_image_key,
            original_sha256=original_sha256,
            max_side_px=max_side_px,
            extension=PREVIEW_DEFAULT_EXTENSION,
        )
        return key if storage.exists(key) else None
    except (InvalidAssetKeyError, NewspaperStorageError):
        return None


def generate_and_store_page_preview(
    storage: LocalNewspaperStorage,
    *,
    original_image_key: str,
    original_sha256: str,
    max_side_px: int = PREVIEW_DEFAULT_MAX_SIDE_PX,
    quality: int = PREVIEW_DEFAULT_QUALITY,
    min_source_side_px: int = PREVIEW_MIN_SOURCE_SIDE_PX,
    overwrite: bool = False,
    best_effort: bool = True,
) -> Optional[PreviewAssetRecord]:
    """Generate and atomically store a lightweight WebP preview derived from a verified original.

    Guarantees:
    - Never modifies or replaces the authoritative original image.
    - Never executes OCR.
    - Deterministic versioned key invalidates stale previews when `original_sha256` changes.
    - Reuses an existing preview on disk when `overwrite=False`.
    - When `best_effort=True`, logs and returns None on failure so original/OCR remain intact.
    """
    try:
        preview_key = build_page_preview_key(
            original_image_key=original_image_key,
            original_sha256=original_sha256,
            max_side_px=max_side_px,
            extension=PREVIEW_DEFAULT_EXTENSION,
        )
        if not overwrite and storage.exists(preview_key):
            existing = storage.read_bytes(preview_key)
            if is_valid_webp_preview_bytes(existing, verify_decode=True):
                ew, eh = parse_webp_dimensions(existing)
                return PreviewAssetRecord(
                    asset_key=preview_key,
                    sha256=compute_sha256_bytes(existing),
                    size_bytes=len(existing),
                    width_px=ew,
                    height_px=eh,
                    content_type=PREVIEW_DEFAULT_CONTENT_TYPE,
                    original_sha256=original_sha256.strip().lower(),
                    max_side_px=max_side_px,
                    reused_existing=True,
                )
            logger.warning(
                "Invalid or incomplete cached preview detected; regenerating: key='%s'",
                original_image_key,
            )

        orig_bytes = storage.read_bytes(original_image_key, expected_sha256=original_sha256)
        try:
            from PIL import Image  # Lazy import isolated to worker/preview runtime
        except ImportError as exc:
            raise NonRetryableOCRError(
                "Pillow is required for preview generation; install backend/requirements-newspaper-worker.txt.",
                error_code="PREVIEW_ENCODER_UNAVAILABLE",
            ) from exc

        pil_img = None
        rgb = None
        resized = None
        try:
            pil_img = Image.open(io.BytesIO(orig_bytes))
            ow, oh = pil_img.size
            if max(ow, oh) < min_source_side_px or max(ow, oh) <= max_side_px:
                return None
            rgb = pil_img.convert("RGB")
            scale = float(max_side_px) / float(max(ow, oh))
            tw = max(1, round(ow * scale))
            th = max(1, round(oh * scale))
            resized = rgb.resize((tw, th), Image.Resampling.LANCZOS)
            out_buf = io.BytesIO()
            resized.save(out_buf, format="WEBP", quality=int(quality), method=4)
            webp_bytes = out_buf.getvalue()
        finally:
            if resized is not None and resized is not rgb:
                resized.close()
            if rgb is not None:
                rgb.close()
            if pil_img is not None:
                pil_img.close()

        sha_preview = compute_sha256_bytes(webp_bytes)
        stored = storage.store_bytes(
            preview_key,
            webp_bytes,
            expected_sha256=sha_preview,
            content_type=PREVIEW_DEFAULT_CONTENT_TYPE,
            overwrite=True,
        )
        return PreviewAssetRecord(
            asset_key=stored.asset_key,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            width_px=int(tw),
            height_px=int(th),
            content_type=PREVIEW_DEFAULT_CONTENT_TYPE,
            original_sha256=original_sha256.strip().lower(),
            max_side_px=max_side_px,
            reused_existing=False,
        )
    except Exception as exc:
        if best_effort:
            logger.warning(
                "Best-effort page preview generation skipped for key='%s': %s",
                original_image_key,
                exc,
            )
            return None
        raise


def _import_pypdfium2():
    try:
        import pypdfium2 as pdfium  # Lazy import isolated to worker runtime
    except ImportError as exc:
        raise NonRetryableOCRError(
            "pypdfium2 is not installed in the current environment; "
            "install backend/requirements-newspaper-worker.txt.",
            error_code="PDF_RENDERER_UNAVAILABLE",
        ) from exc
    return pdfium


def _import_renderer_deps():
    try:
        import PIL
        import pypdfium2 as pdfium  # Lazy import isolated to worker runtime
        from PIL import Image
    except ImportError as exc:
        raise NonRetryableOCRError(
            "pypdfium2 and Pillow are required for PDF page rendering; "
            "install backend/requirements-newspaper-worker.txt.",
            error_code="PDF_RENDERER_UNAVAILABLE",
        ) from exc
    return pdfium, PIL, Image


def pypdfium2_page_counter(pdf_bytes: bytes) -> int:
    """Count PDF pages via permissive pypdfium2 (compatible with `validators.PDFPageCounter`)."""
    if not isinstance(pdf_bytes, (bytes, bytearray)) or len(pdf_bytes) == 0:
        raise NonRetryableOCRError("PDF payload cannot be empty.", error_code="EMPTY_PDF_PAYLOAD")

    pdfium = _import_pypdfium2()
    doc = None
    try:
        try:
            doc = pdfium.PdfDocument(bytes(pdf_bytes))
        except Exception as exc:
            raise NonRetryableOCRError(
                f"Failed to inspect PDF document page count: {exc}",
                error_code="PDF_RENDER_ERROR",
            ) from exc
        page_count = int(len(doc))
    finally:
        if doc is not None:
            doc.close()

    if page_count < 1:
        raise NonRetryableOCRError("PDF document contains zero pages.", error_code="EMPTY_PDF_DOCUMENT")
    return page_count


def _compute_bounded_render_plan(
    width_pt: float,
    height_pt: float,
    config: PDFRenderConfig,
) -> Tuple[float, float, bool]:
    """Compute (render_scale, effective_dpi, downscaled) respecting max dimension and pixel caps."""
    if width_pt <= 0.0 or height_pt <= 0.0:
        raise NonRetryableOCRError(
            f"Invalid PDF page dimensions in points: ({width_pt}, {height_pt}).",
            error_code="INVALID_PDF_PAGE_SIZE",
        )

    requested_scale = float(config.dpi) / 72.0
    est_width = float(width_pt) * requested_scale
    est_height = float(height_pt) * requested_scale
    est_pixels = est_width * est_height

    factors = [1.0]
    if est_width > config.max_width_px:
        factors.append(float(config.max_width_px) / est_width)
    if est_height > config.max_height_px:
        factors.append(float(config.max_height_px) / est_height)
    if est_pixels > config.max_pixels:
        factors.append(math.sqrt(float(config.max_pixels) / est_pixels))

    shrink_factor = min(factors)
    if shrink_factor < 1.0:
        if not config.downscale_oversized:
            raise NonRetryableOCRError(
                f"PDF page projected dimensions ({int(math.ceil(est_width))}x{int(math.ceil(est_height))} px) "
                f"exceed render bounds ({config.max_width_px}x{config.max_height_px}, "
                f"max_pixels={config.max_pixels}).",
                error_code="PDF_PAGE_DIMENSIONS_EXCEEDED",
            )
        render_scale = requested_scale * shrink_factor
        effective_dpi = round(float(config.dpi) * shrink_factor, 4)
        return render_scale, effective_dpi, True

    return requested_scale, float(config.dpi), False


class PyPDFium2RenderBackend:
    """Permissive BSD-3-Clause / Apache-2.0 PDF page rasterizer via `pypdfium2` + Pillow PNG."""

    renderer_name = "pypdfium2_pdf_render"

    def render_page(
        self,
        pdf_bytes: bytes,
        page_number: int,
        config: Optional[PDFRenderConfig] = None,
    ) -> RenderedBitmap:
        if isinstance(page_number, bool) or not isinstance(page_number, int) or page_number < 1:
            raise NonRetryableOCRError(
                f"Invalid 1-based page_number: {page_number!r}",
                error_code="INVALID_PAGE_NUMBER",
            )
        if not isinstance(pdf_bytes, (bytes, bytearray)) or len(pdf_bytes) == 0:
            raise NonRetryableOCRError("PDF payload cannot be empty.", error_code="EMPTY_PDF_PAYLOAD")

        cfg = config or PDFRenderConfig()
        pdfium, PIL, Image = _import_renderer_deps()

        try:
            pdfium_version = importlib.metadata.version("pypdfium2")
        except Exception:
            pdfium_version = "unknown"
        pil_version = getattr(PIL, "__version__", None)
        if not pil_version:
            try:
                pil_version = importlib.metadata.version("pillow")
            except Exception:
                pil_version = "unknown"
        renderer_version = f"pypdfium2:{pdfium_version},pillow:{pil_version}"

        raw_pdf = bytes(pdf_bytes)
        doc = None
        page = None
        bitmap = None
        pil_img = None
        try:
            try:
                doc = pdfium.PdfDocument(raw_pdf)
            except Exception as exc:
                raise NonRetryableOCRError(
                    f"Failed to open PDF document for rendering page {page_number}: {exc}",
                    error_code="PDF_RENDER_ERROR",
                ) from exc

            page_count = int(len(doc))
            if page_count < 1:
                raise NonRetryableOCRError("PDF document contains zero pages.", error_code="EMPTY_PDF_DOCUMENT")
            if page_number > page_count:
                raise NonRetryableOCRError(
                    f"Requested page {page_number} exceeds PDF page count ({page_count}).",
                    error_code="PAGE_OUT_OF_RANGE",
                )

            page = doc[page_number - 1]
            width_pt, height_pt = page.get_size()
            render_scale, effective_dpi, downscaled = _compute_bounded_render_plan(
                float(width_pt),
                float(height_pt),
                cfg,
            )

            bitmap = page.render(scale=render_scale)
            pil_img = bitmap.to_pil()
            actual_w, actual_h = pil_img.size

            # Guard against +/-1px raster rounding pushing an edge page slightly above limits
            if actual_w > cfg.max_width_px or actual_h > cfg.max_height_px or (actual_w * actual_h) > cfg.max_pixels:
                if not cfg.downscale_oversized:
                    raise NonRetryableOCRError(
                        f"Rendered PDF page dimensions ({actual_w}x{actual_h} px) exceed render bounds "
                        f"({cfg.max_width_px}x{cfg.max_height_px}, max_pixels={cfg.max_pixels}).",
                        error_code="PDF_PAGE_DIMENSIONS_EXCEEDED",
                    )
                post_factor = min(
                    float(cfg.max_width_px) / float(actual_w),
                    float(cfg.max_height_px) / float(actual_h),
                    math.sqrt(float(cfg.max_pixels) / float(actual_w * actual_h)),
                )
                target_w = max(1, int(math.floor(actual_w * post_factor)))
                target_h = max(1, int(math.floor(actual_h * post_factor)))
                while (target_w * target_h) > cfg.max_pixels and (target_w > 1 or target_h > 1):
                    if target_w >= target_h and target_w > 1:
                        target_w -= 1
                    elif target_h > 1:
                        target_h -= 1
                resized = pil_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
                pil_img.close()
                pil_img = resized
                effective_dpi = round(effective_dpi * (float(target_w) / float(actual_w)), 4)
                downscaled = True
                actual_w, actual_h = pil_img.size

            out_buf = io.BytesIO()
            pil_img.save(out_buf, format="PNG", compress_level=cfg.compress_level)
            png_bytes = out_buf.getvalue()
        except NonRetryableOCRError:
            raise
        except Exception as exc:
            raise NonRetryableOCRError(
                f"Failed to render PDF page {page_number}: {exc}",
                error_code="PDF_RENDER_ERROR",
            ) from exc
        finally:
            if pil_img is not None:
                pil_img.close()
            if bitmap is not None:
                bitmap.close()
            if page is not None:
                page.close()
            if doc is not None:
                doc.close()

        return RenderedBitmap(
            png_bytes=png_bytes,
            width_px=int(actual_w),
            height_px=int(actual_h),
            page_number=page_number,
            page_count=page_count,
            effective_dpi=float(effective_dpi),
            downscaled=downscaled,
            renderer_name=self.renderer_name,
            renderer_version=renderer_version,
        )


def _is_pdf_origin(request: PageProcessingRequest) -> bool:
    return (request.original_asset_key or "").strip().lower().endswith(".pdf")


def _safe_cleanup_orphan(storage: LocalNewspaperStorage, asset_key: str) -> None:
    """Best-effort orphan cleanup that never masks StaleRenderClaimError or DB exceptions."""
    try:
        storage.cleanup_orphans([asset_key])
    except Exception as cleanup_exc:
        logger.warning(
            "Best-effort orphan cleanup failed for rendered asset '%s': %s",
            asset_key,
            cleanup_exc,
        )


class NewspaperPageRenderer:
    """Ensures every registered newspaper page has a verified private raster image asset."""

    def __init__(
        self,
        *,
        backend: Optional[PDFRenderBackend] = None,
        config: Optional[PDFRenderConfig] = None,
        settings: Optional["Settings"] = None,
    ) -> None:
        self.backend: PDFRenderBackend = backend or PyPDFium2RenderBackend()
        if config is not None:
            self.config = config
        elif settings is not None:
            self.config = PDFRenderConfig.from_settings(settings)
        else:
            self.config = PDFRenderConfig()

    def _try_reuse_existing(
        self,
        storage: LocalNewspaperStorage,
        request: PageProcessingRequest,
    ) -> Optional[RenderedPageAsset]:
        image_key = request.rendered_image_key
        if not image_key:
            return None

        is_pdf = _is_pdf_origin(request)
        try:
            exists = storage.exists(image_key)
        except InvalidAssetKeyError as exc:
            raise NonRetryableOCRError(
                f"Invalid rendered page asset key: {exc}",
                error_code="INVALID_RENDERED_IMAGE_KEY",
            ) from exc

        if not exists:
            if not is_pdf:
                raise NonRetryableOCRError(
                    f"Missing rendered page asset: {image_key}",
                    error_code="MISSING_RENDERED_IMAGE",
                )
            logger.warning(
                "Cached rendered page asset missing for PDF page; re-rendering: edition=%s page=%s key=%s",
                request.edition_id,
                request.page_number,
                image_key,
            )
            return None

        expected_sha = (request.rendered_image_sha256 or "").strip().lower() or None
        try:
            if expected_sha is not None:
                if not storage.verify_integrity(image_key, expected_sha):
                    if not is_pdf:
                        raise NonRetryableOCRError(
                            f"SHA-256 mismatch on rendered page asset: {image_key}",
                            error_code="CORRUPT_RENDERED_IMAGE",
                        )
                    logger.warning(
                        "Corrupt cached rendered page asset (SHA-256 mismatch) for PDF page; re-rendering: "
                        "edition=%s page=%s key=%s",
                        request.edition_id,
                        request.page_number,
                        image_key,
                    )
                    return None
                raw_bytes = storage.read_bytes(image_key, expected_sha256=expected_sha)
                verified_sha = expected_sha
            else:
                raw_bytes = storage.read_bytes(image_key)
                if len(raw_bytes) == 0:
                    if not is_pdf:
                        raise NonRetryableOCRError(
                            f"Empty rendered page asset: {image_key}",
                            error_code="CORRUPT_RENDERED_IMAGE",
                        )
                    logger.warning(
                        "Empty cached rendered page asset for PDF page; re-rendering: edition=%s page=%s key=%s",
                        request.edition_id,
                        request.page_number,
                        image_key,
                    )
                    return None
                verified_sha = compute_sha256_bytes(raw_bytes)
        except AssetNotFoundError as exc:
            if not is_pdf:
                raise NonRetryableOCRError(
                    f"Missing rendered page asset: {image_key}",
                    error_code="MISSING_RENDERED_IMAGE",
                ) from exc
            logger.warning(
                "Cached rendered page asset vanished during verification; re-rendering: edition=%s page=%s key=%s",
                request.edition_id,
                request.page_number,
                image_key,
            )
            return None
        except StorageIntegrityError as exc:
            if not is_pdf:
                raise NonRetryableOCRError(
                    f"SHA-256 mismatch on rendered page asset: {image_key}",
                    error_code="CORRUPT_RENDERED_IMAGE",
                ) from exc
            logger.warning(
                "Corrupt cached rendered page asset during read; re-rendering: edition=%s page=%s key=%s",
                request.edition_id,
                request.page_number,
                image_key,
            )
            return None

        width_px, height_px = parse_png_dimensions(raw_bytes)
        return RenderedPageAsset(
            asset_key=image_key,
            sha256=verified_sha,
            size_bytes=len(raw_bytes),
            width_px=width_px,
            height_px=height_px,
            dpi=None,
            effective_dpi=None,
            page_number=request.page_number,
            page_count=None,
            reused_existing=True,
            downscaled=False,
            renderer_name="existing_asset",
            renderer_version="reuse-v1",
        )

    def ensure_page_rendered(
        self,
        storage: LocalNewspaperStorage,
        request: PageProcessingRequest,
        *,
        on_rendered_asset: Optional[Callable[[RenderedPageAsset], bool]] = None,
    ) -> Tuple[PageProcessingRequest, RenderedPageAsset]:
        """Verify and reuse an existing page image, or render & atomically persist a PDF page PNG."""
        reused_asset = self._try_reuse_existing(storage, request)
        if reused_asset is not None:
            return request, reused_asset

        if not _is_pdf_origin(request):
            raise NonRetryableOCRError(
                f"Cannot render page {request.page_number} from non-PDF original asset '{request.original_asset_key}' "
                "without an existing rendered_image_key.",
                error_code="MISSING_RENDERED_IMAGE",
            )

        try:
            pdf_bytes = storage.read_bytes(
                request.original_asset_key,
                expected_sha256=request.original_sha256,
            )
        except AssetNotFoundError as exc:
            raise NonRetryableOCRError(
                f"Missing original edition asset: {request.original_asset_key}",
                error_code="MISSING_ORIGINAL_ASSET",
            ) from exc
        except (StorageIntegrityError, InvalidAssetKeyError) as exc:
            raise NonRetryableOCRError(
                f"Original edition asset failed integrity check: {exc}",
                error_code="CORRUPT_ORIGINAL_ASSET",
            ) from exc

        bitmap = self.backend.render_page(pdf_bytes, request.page_number, self.config)
        if not bitmap.png_bytes:
            raise NonRetryableOCRError(
                f"PDF renderer returned empty image bytes for page {request.page_number}.",
                error_code="EMPTY_RENDERED_IMAGE",
            )
        if bitmap.page_number != request.page_number:
            raise NonRetryableOCRError(
                f"PDF renderer returned page {bitmap.page_number}, expected {request.page_number}.",
                error_code="RENDERED_PAGE_MISMATCH",
            )

        asset_key = build_page_image_key(
            publication_code=request.publication_code,
            publish_date=request.publish_date,
            edition_code=request.edition_code,
            page_number=request.page_number,
            extension=".png",
        )
        expected_sha = compute_sha256_bytes(bitmap.png_bytes)
        try:
            stored = storage.store_bytes(
                asset_key,
                bitmap.png_bytes,
                expected_sha256=expected_sha,
                content_type="image/png",
                overwrite=False,
            )
        except NewspaperStorageError as exc:
            raise NonRetryableOCRError(
                f"Failed to persist rendered page asset '{asset_key}': {exc}",
                error_code="RENDERED_IMAGE_PERSISTENCE_ERROR",
            ) from exc

        asset = RenderedPageAsset(
            asset_key=stored.asset_key,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            width_px=bitmap.width_px,
            height_px=bitmap.height_px,
            dpi=self.config.dpi,
            effective_dpi=bitmap.effective_dpi,
            page_number=bitmap.page_number,
            page_count=bitmap.page_count,
            reused_existing=False,
            downscaled=bitmap.downscaled,
            renderer_name=bitmap.renderer_name,
            renderer_version=bitmap.renderer_version,
        )

        if on_rendered_asset is not None:
            try:
                accepted = bool(on_rendered_asset(asset))
            except Exception:
                _safe_cleanup_orphan(storage, asset.asset_key)
                raise
            if not accepted:
                _safe_cleanup_orphan(storage, asset.asset_key)
                raise StaleRenderClaimError(
                    f"Stale page claim rejected rendered image persistence for page {request.page_id} "
                    f"(page_number={request.page_number}); cleaned up orphan '{asset.asset_key}'."
                )

        updated_request = replace(
            request,
            rendered_image_key=asset.asset_key,
            rendered_image_sha256=asset.sha256,
        )
        return updated_request, asset


__all__ = [
    "PREVIEW_DEFAULT_CONTENT_TYPE",
    "PREVIEW_DEFAULT_EXTENSION",
    "PREVIEW_DEFAULT_MAX_SIDE_PX",
    "PREVIEW_DEFAULT_QUALITY",
    "PREVIEW_MIN_SOURCE_SIDE_PX",
    "PREVIEW_PROFILE_ID",
    "NewspaperPageRenderer",
    "PDFRenderBackend",
    "PDFRenderConfig",
    "PreviewAssetRecord",
    "PyPDFium2RenderBackend",
    "RenderedBitmap",
    "RenderedPageAsset",
    "StaleRenderClaimError",
    "generate_and_store_page_preview",
    "get_page_preview_key_if_present",
    "is_valid_webp_preview_bytes",
    "parse_image_dimensions",
    "parse_jpeg_dimensions",
    "parse_png_dimensions",
    "parse_webp_dimensions",
    "pypdfium2_page_counter",
]
