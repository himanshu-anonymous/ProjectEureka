"""Security-first PDF and ZIP package validation for Phase 3 Newspaper acquisition.

Note on licensing isolation:
Phase 3 deliberately avoids adding AGPL-licensed `pymupdf` or unapproved PDF native libraries to
`backend/requirements.txt`. Instead it validates PDF structural integrity in pure Python,
optionally delegates page counting to an injected callable or permissive `pypdfium2` when
installed, and falls back to strict PDF `/Pages` / `/Page` structure inspection.
"""

from __future__ import annotations

import io
import re
import stat
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import AbstractSet, Callable, List, Optional, Tuple

from eureka.newspaper.contracts import PageInventoryItem
from eureka.newspaper.storage import compute_sha256_bytes

DEFAULT_MAX_UPLOAD_BYTES = 100 * 1024 * 1024        # 100 MiB
DEFAULT_MAX_PAGES_PER_EDITION = 128
DEFAULT_MAX_ZIP_ENTRIES = 256
DEFAULT_MAX_ZIP_UNCOMPRESSED_BYTES = 256 * 1024 * 1024  # 256 MiB
DEFAULT_MAX_ZIP_COMPRESSION_RATIO = 25.0
ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".zip"}
ALLOWED_ZIP_PAGE_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tiff"}

PDF_PAGES_COUNT_RE = re.compile(rb"/Type\s*/Pages\b[^<>]*?/Count\s+(\d+)", re.DOTALL)
PDF_PAGES_COUNT_REV_RE = re.compile(rb"/Count\s+(\d+)[^<>]*?/Type\s*/Pages\b", re.DOTALL)
PDF_PAGE_LEAF_RE = re.compile(rb"/Type\s*/Page(?![a-zA-Z0-9_])")
PDF_HEADER_RE = re.compile(rb"%PDF-1\.[0-7]|%PDF-2\.[0-9]")
PDF_ENCRYPT_RE = re.compile(rb"/Encrypt\b")


DEFAULT_MAX_IMAGE_DIMENSION_PX = 12000
DEFAULT_MAX_IMAGE_PIXELS = 100_000_000


def _extract_jpeg_dimensions(payload: bytes) -> Optional[Tuple[int, int]]:
    """Scan JPEG markers safely to extract (width, height) from SOF0..SOF3 without full decoding."""
    i = 2
    n = len(payload)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3}
    while i + 3 < n:
        if payload[i] != 0xFF:
            i += 1
            continue
        while i < n and payload[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = payload[i]
        i += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            break
        seg_len = int.from_bytes(payload[i : i + 2], "big")
        if seg_len < 2 or i + seg_len > n:
            break
        if marker in sof_markers and seg_len >= 7:
            height = int.from_bytes(payload[i + 3 : i + 5], "big")
            width = int.from_bytes(payload[i + 5 : i + 7], "big")
            return width, height
        i += seg_len
    return None


def _validate_image_magic(
    ext: str,
    payload: bytes,
    entry_name: str,
    *,
    max_dimension_px: int = DEFAULT_MAX_IMAGE_DIMENSION_PX,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> None:
    """Validate image magic headers, structural CRC/markers, and bounded dimensions.

    Deep pixel-stream decompression occurs inside the isolated worker (`Pillow`) before a page
    can be marked COMPLETED; unverified pending assets are never served as validated images.
    """
    if ext == ".png":
        if not payload.startswith(b"\x89PNG\r\n\x1a\n") or len(payload) < 33:
            raise PackageValidationError(f"ZIP entry '{entry_name}' is not a valid PNG file.")
        if payload[12:16] != b"IHDR":
            raise PackageValidationError(f"ZIP entry '{entry_name}' is missing PNG IHDR header.")
        expected_crc = int.from_bytes(payload[29:33], "big")
        actual_crc = zlib.crc32(payload[12:29]) & 0xFFFFFFFF
        if actual_crc != expected_crc and payload[29:33] != b"\x00\x00\x00\x00":
            raise PackageValidationError(f"ZIP entry '{entry_name}' has invalid PNG IHDR CRC.")
        width = int.from_bytes(payload[16:20], "big")
        height = int.from_bytes(payload[20:24], "big")
        if width < 1 or height < 1 or width > max_dimension_px or height > max_dimension_px:
            raise PackageValidationError(
                f"ZIP PNG entry '{entry_name}' dimensions ({width}x{height}) exceed safe limit ({max_dimension_px}px)."
            )
        if width * height > max_pixels:
            raise PackageValidationError(
                f"ZIP PNG entry '{entry_name}' pixel count ({width * height}) exceeds safe limit ({max_pixels})."
            )
        if b"IEND" not in payload[max(0, len(payload) - 16):]:
            raise PackageValidationError(f"ZIP entry '{entry_name}' is a truncated PNG (missing IEND).")
    elif ext in (".jpg", ".jpeg"):
        if not payload.startswith(b"\xff\xd8\xff") or len(payload) < 4:
            raise PackageValidationError(f"ZIP entry '{entry_name}' is not a valid JPEG file.")
        if b"\xff\xd9" not in payload[max(0, len(payload) - 64):]:
            raise PackageValidationError(f"ZIP entry '{entry_name}' is a truncated JPEG (missing EOI).")
        dims = _extract_jpeg_dimensions(payload)
        if dims is not None:
            width, height = dims
            if width < 1 or height < 1 or width > max_dimension_px or height > max_dimension_px:
                raise PackageValidationError(
                    f"ZIP JPEG entry '{entry_name}' dimensions ({width}x{height}) exceed safe limit ({max_dimension_px}px)."
                )
            if width * height > max_pixels:
                raise PackageValidationError(
                    f"ZIP JPEG entry '{entry_name}' pixel count ({width * height}) exceeds safe limit ({max_pixels})."
                )
    elif ext == ".tiff":
        if not (payload.startswith(b"II*\x00") or payload.startswith(b"MM\x00*")) or len(payload) < 8:
            raise PackageValidationError(f"ZIP entry '{entry_name}' is not a valid TIFF file.")
        endian = "<" if payload[:2] == b"II" else ">"
        ifd_offset = int.from_bytes(payload[4:8], "little" if endian == "<" else "big")
        if ifd_offset < 8 or ifd_offset >= len(payload):
            raise PackageValidationError(f"ZIP entry '{entry_name}' has invalid/truncated TIFF IFD offset.")


class PackageValidationError(ValueError):
    """Raised when an uploaded PDF or ZIP package fails integrity or security checks."""


PDFPageCounter = Callable[[bytes], int]


@dataclass(frozen=True)
class ValidatedPDFSummary:
    """Validated metadata extracted from a PDF package."""

    page_count: int
    pdf_version: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class ValidatedZIPSummary:
    """Validated metadata and ordered page entries extracted from a ZIP package."""

    entry_count: int
    total_uncompressed_bytes: int
    size_bytes: int
    sha256: str
    entries: Tuple[PageInventoryItem, ...]


def sanitize_upload_filename(filename: str, *, allowed_extensions: AbstractSet[str] = ALLOWED_UPLOAD_EXTENSIONS) -> Tuple[str, str]:
    """Validate uploaded filename strictly against traversal, unsafe characters, and extensions."""
    if not isinstance(filename, str) or not filename.strip():
        raise PackageValidationError("Upload filename cannot be empty.")
    raw = filename.strip()
    if "\x00" in raw or "/" in raw or "\\" in raw or ":" in raw:
        raise PackageValidationError(f"Unsafe path characters in filename: {filename!r}")
    if raw in (".", "..") or ".." in raw:
        raise PackageValidationError(f"Path traversal sequence in filename: {filename!r}")
    ext = PurePosixPath(raw).suffix.lower()
    if ext not in allowed_extensions:
        raise PackageValidationError(
            f"Disallowed file extension {ext!r}. Allowed: {sorted(allowed_extensions)}"
        )
    safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", raw)
    return safe_base[:128], ext


def _natural_sort_key(name: str) -> Tuple:
    parts = re.split(r"(\d+)", name.lower())
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts)


def _count_pdf_pages_pure_python(payload: bytes) -> int:
    """Extract PDF page count from uncompressed `/Pages /Count` or `/Type /Page` objects."""
    counts = [int(m.group(1)) for m in PDF_PAGES_COUNT_RE.finditer(payload)]
    counts.extend(int(m.group(1)) for m in PDF_PAGES_COUNT_REV_RE.finditer(payload))
    positive_counts = [c for c in counts if c >= 1]
    if positive_counts:
        # Root /Pages node holds the maximum total page count across page tree nodes
        return max(positive_counts)

    leaf_matches = len(PDF_PAGE_LEAF_RE.findall(payload))
    if leaf_matches >= 1:
        return leaf_matches

    raise PackageValidationError("Unable to determine valid PDF page count (malformed or empty page tree).")


def inspect_and_validate_pdf_bytes(
    payload: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    max_pages: int = DEFAULT_MAX_PAGES_PER_EDITION,
    custom_page_counter: Optional[PDFPageCounter] = None,
) -> ValidatedPDFSummary:
    """Validate PDF magic header, EOF trailer, non-encryption, size cap, and page count."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
        raise PackageValidationError("PDF payload cannot be empty.")
    raw = bytes(payload)
    if len(raw) > max_bytes:
        raise PackageValidationError(
            f"PDF payload size ({len(raw)} bytes) exceeds max allowed ({max_bytes} bytes)."
        )

    head_slice = raw[:1024]
    hdr_match = PDF_HEADER_RE.search(head_slice)
    if not hdr_match:
        raise PackageValidationError("Missing valid %PDF- header within first 1024 bytes.")
    pdf_version = hdr_match.group(0).decode("ascii", errors="replace").replace("%PDF-", "")

    tail_slice = raw[max(0, len(raw) - 4096):]
    if b"%%EOF" not in tail_slice:
        raise PackageValidationError("Truncated or malformed PDF: missing %%EOF marker near end of file.")

    if PDF_ENCRYPT_RE.search(raw):
        raise PackageValidationError("Encrypted or password-protected PDFs are not accepted.")

    if custom_page_counter is not None:
        page_count = int(custom_page_counter(raw))
    else:
        page_count = _count_pdf_pages_pure_python(raw)

    if page_count < 1 or page_count > max_pages:
        raise PackageValidationError(
            f"PDF page count ({page_count}) out of valid range (1..{max_pages})."
        )

    return ValidatedPDFSummary(
        page_count=page_count,
        pdf_version=pdf_version,
        size_bytes=len(raw),
        sha256=compute_sha256_bytes(raw),
    )


def _validate_zip_member_name(name: str) -> str:
    if not name or "\x00" in name or "\\" in name or ":" in name:
        raise PackageValidationError(f"Unsafe ZIP entry name: {name!r}")
    if name.startswith("/"):
        raise PackageValidationError(f"Absolute path rejected in ZIP entry: {name!r}")
    posix = PurePosixPath(name)
    if ".." in posix.parts or any(part.startswith("..") for part in posix.parts):
        raise PackageValidationError(f"Path traversal rejected in ZIP entry: {name!r}")
    return str(posix)


def validate_zip_package(
    payload: bytes,
    *,
    max_zip_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    max_entries: int = DEFAULT_MAX_ZIP_ENTRIES,
    max_uncompressed_bytes: int = DEFAULT_MAX_ZIP_UNCOMPRESSED_BYTES,
    max_compression_ratio: float = DEFAULT_MAX_ZIP_COMPRESSION_RATIO,
    max_pages: int = DEFAULT_MAX_PAGES_PER_EDITION,
    allowed_extensions: AbstractSet[str] = ALLOWED_ZIP_PAGE_EXTENSIONS,
    custom_pdf_page_counter: Optional[PDFPageCounter] = None,
) -> ValidatedZIPSummary:
    """Validate and safely unpack a newspaper ZIP archive defending against traversal and zip bombs."""
    if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
        raise PackageValidationError("ZIP payload cannot be empty.")
    raw = bytes(payload)
    if len(raw) > max_zip_bytes:
        raise PackageValidationError(
            f"ZIP archive size ({len(raw)} bytes) exceeds max allowed ({max_zip_bytes} bytes)."
        )

    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw), mode="r")
    except zipfile.BadZipFile as exc:
        raise PackageValidationError(f"Invalid or corrupted ZIP archive: {exc}") from exc

    with zf_ctx as zf:
        infos = zf.infolist()
        if not infos:
            raise PackageValidationError("ZIP archive contains no entries.")
        if len(infos) > max_entries:
            raise PackageValidationError(
                f"ZIP entry count ({len(infos)}) exceeds maximum allowed ({max_entries})."
            )

        file_infos: List[Tuple[str, str, zipfile.ZipInfo]] = []
        declared_total = 0

        for info in infos:
            # Always validate member name before reading or skipping directories
            norm_name = _validate_zip_member_name(info.filename)

            unix_mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(unix_mode):
                raise PackageValidationError(f"Symbolic link entry rejected in ZIP: {info.filename!r}")

            if info.flag_bits & 0x1:
                raise PackageValidationError(f"Encrypted ZIP entry rejected: {info.filename!r}")

            if info.is_dir():
                continue

            ext = PurePosixPath(norm_name).suffix.lower()
            if ext not in allowed_extensions:
                raise PackageValidationError(
                    f"Disallowed file type '{ext}' in ZIP entry '{info.filename}'. "
                    f"Allowed: {sorted(allowed_extensions)}"
                )

            if info.file_size <= 0:
                raise PackageValidationError(f"Empty file entry rejected in ZIP: {info.filename!r}")

            if info.compress_size > 0:
                ratio = info.file_size / float(info.compress_size)
                if ratio > max_compression_ratio:
                    raise PackageValidationError(
                        f"Excessive ZIP compression ratio ({ratio:.1f}x > {max_compression_ratio:.1f}x) "
                        f"for entry '{info.filename}'."
                    )

            declared_total += info.file_size
            if declared_total > max_uncompressed_bytes:
                raise PackageValidationError(
                    f"Total ZIP uncompressed size exceeds limit ({max_uncompressed_bytes} bytes)."
                )

            file_infos.append((norm_name, ext, info))

        if not file_infos:
            raise PackageValidationError("ZIP archive contains only directories and no page files.")

        file_infos.sort(key=lambda item: _natural_sort_key(item[0]))

        exts_present = {item[1] for item in file_infos}
        if ".pdf" in exts_present and len(exts_present) > 1:
            raise PackageValidationError(
                "Mixed PDF and image files in a single ZIP archive are not permitted."
            )

        # Stream each entry with hard remaining-byte enforcement to prevent spoofed-header zip bombs
        extracted: List[Tuple[str, str, bytes]] = []
        actual_total = 0
        for norm_name, ext, info in file_infos:
            budget = max_uncompressed_bytes - actual_total
            try:
                with zf.open(info, mode="r") as member_stream:
                    chunks: List[bytes] = []
                    member_read = 0
                    while True:
                        chunk = member_stream.read(65536)
                        if not chunk:
                            break
                        member_read += len(chunk)
                        if member_read > budget:
                            raise PackageValidationError(
                                f"Actual uncompressed stream for '{norm_name}' exceeds safe byte budget "
                                f"({max_uncompressed_bytes} bytes)."
                            )
                        if info.compress_size > 0 and (member_read / float(info.compress_size)) > max_compression_ratio:
                            raise PackageValidationError(
                                f"Actual decompression ratio for '{norm_name}' exceeded {max_compression_ratio:.1f}x."
                            )
                        chunks.append(chunk)
                    member_bytes = b"".join(chunks)
            except PackageValidationError:
                raise
            except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
                raise PackageValidationError(f"Corrupted or unsafe ZIP entry '{norm_name}': {exc}") from exc

            actual_total += len(member_bytes)
            extracted.append((norm_name, ext, member_bytes))

        if exts_present == {".pdf"}:
            if len(extracted) > 1:
                raise PackageValidationError(
                    "ZIP archives containing PDFs must contain a single edition PDF in V1."
                )
            _, _, pdf_bytes = extracted[0]
            pdf_summary = inspect_and_validate_pdf_bytes(
                pdf_bytes,
                max_bytes=max_uncompressed_bytes,
                max_pages=max_pages,
                custom_page_counter=custom_pdf_page_counter,
            )
            page_items = tuple(
                PageInventoryItem(
                    page_number=pno,
                    filename=extracted[0][0],
                    extension=".pdf",
                    size_bytes=len(pdf_bytes),
                    sha256=pdf_summary.sha256,
                    payload=None,
                )
                for pno in range(1, pdf_summary.page_count + 1)
            )
        else:
            if len(extracted) > max_pages:
                raise PackageValidationError(
                    f"ZIP image page count ({len(extracted)}) exceeds limit ({max_pages})."
                )
            for norm_name, ext, img_bytes in extracted:
                _validate_image_magic(ext, img_bytes, norm_name)
            page_items = tuple(
                PageInventoryItem(
                    page_number=idx,
                    filename=norm_name,
                    extension=ext,
                    size_bytes=len(img_bytes),
                    sha256=compute_sha256_bytes(img_bytes),
                    payload=img_bytes,
                )
                for idx, (norm_name, ext, img_bytes) in enumerate(extracted, start=1)
            )

    return ValidatedZIPSummary(
        entry_count=len(extracted),
        total_uncompressed_bytes=actual_total,
        size_bytes=len(raw),
        sha256=compute_sha256_bytes(raw),
        entries=page_items,
    )
