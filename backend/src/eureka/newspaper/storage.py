"""Private filesystem asset storage abstraction for Newspaper editions and rendered pages.

Guarantees:
- Never exposes public/static URLs or accepts arbitrary user filesystem paths.
- Enforces strict normalized asset keys (originals/... and pages/...).
- Streams SHA-256 checksums on write and verifies checksums on read when provided.
- Writes atomically via temporary file rename inside the private root.
- Provides explicit orphan cleanup helpers for failed database transactions.
"""

from __future__ import annotations

import errno
import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import AbstractSet, Dict, List, Optional, Sequence, Tuple

from eureka.core.config import Settings, get_settings
from eureka.newspaper.enums import NewspaperAssetKind

ASSET_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")
ALLOWED_ASSET_KINDS = {NewspaperAssetKind.ORIGINAL_PACKAGE.value, NewspaperAssetKind.RENDERED_PAGE.value}
ALLOWED_EXTENSIONS = {".pdf", ".zip", ".png", ".jpg", ".jpeg", ".tiff", ".webp"}
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


class NewspaperStorageError(RuntimeError):
    """Base error raised by private Newspaper storage operations."""


class InvalidAssetKeyError(NewspaperStorageError, ValueError):
    """Raised when a supplied asset key is unsafe or violates storage key syntax."""


class AssetNotFoundError(NewspaperStorageError, FileNotFoundError):
    """Raised when a requested asset key does not exist in storage."""


class StorageIntegrityError(NewspaperStorageError):
    """Raised when stored asset SHA-256 verification fails."""


class StorageSpaceExhaustedError(NewspaperStorageError):
    """Raised when private storage writes fail due to insufficient disk space (ENOSPC)."""


@dataclass(frozen=True)
class StorageUsageReport:
    """Read-only snapshot of private Newspaper storage consumption and orphan status."""

    total_files: int
    total_bytes: int
    bytes_by_category: Dict[str, int]
    file_count_by_category: Dict[str, int]
    orphan_keys: Tuple[str, ...]
    missing_referenced_keys: Tuple[str, ...]
    symlink_entries: Tuple[str, ...]


# Phase 4D.2 verified 12-page Lokmat Mumbai 2026-12-13 baselines (MiB)
PHASE4D2_BASELINE_PAGES = 12
PHASE4D2_ORIGINAL_PDF_MIB = 29.06
PHASE4D2_RENDERED_PNG_MIB = 121.71
PHASE4D2_EVIDENCE_JSON_MIB = 21.78
PHASE4D2_EXTRACTED_TEXT_MIB = 0.42


def estimate_storage_capacity(
    *,
    pages_per_day: int = 56,
    retention_days_list: Sequence[int] = (30, 90, 365),
    include_evidence_json: bool = True,
) -> Dict[str, object]:
    """Estimate private Newspaper storage footprint from Phase 4D.2 measured 12p Lokmat baselines.

    Assumes linear scaling per physical page across broadsheet issues and explicitly excludes
    backups, replication, filesystem block overhead, WAL/DB indexes, and retry/orphan churn.
    """
    if pages_per_day < 1:
        raise ValueError("pages_per_day must be >= 1.")
    per_page_pdf = PHASE4D2_ORIGINAL_PDF_MIB / PHASE4D2_BASELINE_PAGES
    per_page_png = PHASE4D2_RENDERED_PNG_MIB / PHASE4D2_BASELINE_PAGES
    per_page_ev = (PHASE4D2_EVIDENCE_JSON_MIB / PHASE4D2_BASELINE_PAGES) if include_evidence_json else 0.0
    per_page_txt = PHASE4D2_EXTRACTED_TEXT_MIB / PHASE4D2_BASELINE_PAGES
    per_page_total = per_page_pdf + per_page_png + per_page_ev + per_page_txt
    daily_mib = per_page_total * pages_per_day
    projections = {}
    for days in retention_days_list:
        d = int(days)
        if d < 1:
            raise ValueError(f"retention_days must be >= 1, got {days!r}.")
        total_mib = daily_mib * d
        projections[f"{d}_days"] = {
            "days": d,
            "total_pages": pages_per_day * d,
            "pdf_mib": round(per_page_pdf * pages_per_day * d, 2),
            "rendered_png_mib": round(per_page_png * pages_per_day * d, 2),
            "evidence_json_mib": round(per_page_ev * pages_per_day * d, 2),
            "extracted_text_mib": round(per_page_txt * pages_per_day * d, 2),
            "total_mib": round(total_mib, 2),
            "total_gib": round(total_mib / 1024.0, 2),
        }
    return {
        "basis": "phase4d2_lokmat_mumbai_12p_measured",
        "pages_per_day": pages_per_day,
        "include_evidence_json": include_evidence_json,
        "per_page_mib": round(per_page_total, 4),
        "daily_mib": round(daily_mib, 2),
        "projections": projections,
        "excluded_overhead": [
            "offsite_backups_and_snapshots",
            "database_tables_and_pg_trgm_gin_indexes",
            "filesystem_block_slack",
            "retry_orphan_assets",
            "high_resolution_outlier_pages",
        ],
    }


@dataclass(frozen=True)
class StoredAssetRecord:
    """Metadata returned upon storing or verifying a private Newspaper asset."""

    asset_key: str
    sha256: str
    size_bytes: int
    content_type: str


def compute_sha256_bytes(payload: bytes) -> str:
    """Return lowercase hex SHA-256 digest of an in-memory buffer."""
    return hashlib.sha256(payload).hexdigest()


def compute_sha256_file(path: Path) -> str:
    """Stream lowercase hex SHA-256 digest from disk."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sanitize_slug(raw_value: str, label: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw_value or "").strip().lower()).strip("-")
    if not cleaned:
        raise InvalidAssetKeyError(f"Cannot build safe asset key from empty {label}.")
    return cleaned[:64]


def validate_asset_key(asset_key: str) -> str:
    """Validate and canonicalize a relative Newspaper storage asset key."""
    if not isinstance(asset_key, str) or not asset_key.strip():
        raise InvalidAssetKeyError("Asset key must be a non-empty string.")
    if "\x00" in asset_key or "\\" in asset_key or ":" in asset_key:
        raise InvalidAssetKeyError(f"Unsafe characters in asset key: {asset_key!r}")
    if asset_key.startswith("/"):
        raise InvalidAssetKeyError(f"Asset key must be relative, got: {asset_key!r}")

    parts = asset_key.split("/")
    if len(parts) < 2:
        raise InvalidAssetKeyError(f"Asset key must include '<kind>/<filename>': {asset_key!r}")
    if parts[0] not in ALLOWED_ASSET_KINDS:
        raise InvalidAssetKeyError(
            f"Invalid asset root category '{parts[0]}'. Expected one of {sorted(ALLOWED_ASSET_KINDS)}."
        )

    for seg in parts:
        if not seg or seg in (".", "..") or not ASSET_SEGMENT_RE.match(seg):
            raise InvalidAssetKeyError(f"Invalid asset key segment {seg!r} in {asset_key!r}.")

    ext = Path(parts[-1]).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise InvalidAssetKeyError(
            f"Disallowed file extension '{ext}' in asset key {asset_key!r}."
        )
    return "/".join(parts)


def build_original_asset_key(
    *,
    publication_code: str,
    publish_date: date,
    edition_code: str,
    sha256_hex: str,
    extension: str = ".pdf",
) -> str:
    """Construct a deterministic, non-public storage key for an uploaded original package."""
    sha_norm = (sha256_hex or "").strip().lower()
    if not SHA256_HEX_RE.match(sha_norm):
        raise InvalidAssetKeyError("sha256_hex must be a 64-character lowercase hex digest.")

    ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
    if ext not in (".pdf", ".zip"):
        raise InvalidAssetKeyError(f"Unsupported original package extension: {ext!r}")

    pub_slug = _sanitize_slug(publication_code, "publication_code")
    ed_slug = _sanitize_slug(edition_code, "edition_code")
    date_part = publish_date.strftime("%Y/%m/%d")
    uid = uuid.uuid4().hex[:12]
    key = f"originals/{pub_slug}/{date_part}/{ed_slug}/source_{sha_norm[:16]}_{uid}{ext}"
    return validate_asset_key(key)


def build_page_image_key(
    *,
    publication_code: str,
    publish_date: date,
    edition_code: str,
    page_number: int,
    extension: str = ".png",
) -> str:
    """Construct a deterministic private storage key for a rendered page image."""
    if page_number < 1:
        raise InvalidAssetKeyError(f"page_number must be >= 1, got {page_number}")
    ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
    if ext not in (".png", ".jpg", ".jpeg", ".tiff"):
        raise InvalidAssetKeyError(f"Unsupported rendered page extension: {ext!r}")

    pub_slug = _sanitize_slug(publication_code, "publication_code")
    ed_slug = _sanitize_slug(edition_code, "edition_code")
    date_part = publish_date.strftime("%Y/%m/%d")
    uid = uuid.uuid4().hex[:12]
    key = f"pages/{pub_slug}/{date_part}/{ed_slug}/page_{page_number:04d}_{uid}{ext}"
    return validate_asset_key(key)


def build_page_preview_key(
    *,
    original_image_key: str,
    original_sha256: str,
    max_side_px: int = 3000,
    extension: str = ".webp",
) -> str:
    """Build a deterministic, versioned private storage key for a derived page preview.

    Binding the preview key to `original_sha256[:16]` guarantees automatic invalidation
    whenever the authoritative original page image is replaced, with zero schema changes.
    """
    canonical_orig = validate_asset_key(original_image_key)
    if not canonical_orig.startswith("pages/"):
        raise InvalidAssetKeyError(
            f"Preview key requires a 'pages/' original_image_key, got {original_image_key!r}."
        )
    sha_norm = (original_sha256 or "").strip().lower()
    if not SHA256_HEX_RE.match(sha_norm):
        raise InvalidAssetKeyError("original_sha256 must be a 64-character lowercase hex digest.")
    if not isinstance(max_side_px, int) or max_side_px < 100 or max_side_px > 8000:
        raise InvalidAssetKeyError(f"Invalid preview max_side_px: {max_side_px!r}.")
    ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
    if ext not in (".webp", ".jpg", ".jpeg"):
        raise InvalidAssetKeyError(f"Unsupported preview extension: {ext!r}.")

    orig_path = Path(canonical_orig)
    parent = orig_path.parent.as_posix()
    stem = orig_path.stem
    # Keep filename segment strictly within ASSET_SEGMENT_RE (<= 128 chars).
    max_stem = 128 - len(f"_p_{sha_norm[:16]}_{max_side_px}{ext}")
    if max_stem < 4:
        raise InvalidAssetKeyError("Cannot construct safe preview filename segment.")
    safe_stem = stem[:max_stem].rstrip("._-") or "page"
    key = f"{parent}/{safe_stem}_p_{sha_norm[:16]}_{max_side_px}{ext}"
    return validate_asset_key(key)


class LocalNewspaperStorage:
    """Private local-volume storage backend for Newspaper originals and rendered pages."""

    def __init__(self, root_dir: Path | str, require_feature_enabled: bool = False, settings: Optional[Settings] = None) -> None:
        cfg = settings or get_settings()
        if require_feature_enabled and not cfg.NEWSPAPER_PIPELINE_ENABLED:
            raise NewspaperStorageError("Newspaper pipeline is disabled (NEWSPAPER_PIPELINE_ENABLED=false).")

        root_str = str(root_dir).strip() if root_dir is not None else ""
        if not root_str:
            raise NewspaperStorageError("NEWSPAPER_STORAGE_ROOT cannot be empty.")

        self.root_dir = Path(root_str).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_settings(cls, settings: Optional[Settings] = None, require_feature_enabled: bool = False) -> "LocalNewspaperStorage":
        cfg = settings or get_settings()
        if not cfg.newspaper_is_configured_safely:
            raise NewspaperStorageError("Newspaper storage/lease settings are invalid.")
        return cls(
            root_dir=cfg.NEWSPAPER_STORAGE_ROOT,
            require_feature_enabled=require_feature_enabled,
            settings=cfg,
        )

    def resolve_path(self, asset_key: str) -> Path:
        """Validate asset_key and return resolved filesystem path guaranteed inside root_dir."""
        canonical_key = validate_asset_key(asset_key)
        raw_candidate = self.root_dir / canonical_key
        # Reject symlinks anywhere along the relative asset path so planted links cannot cross-read
        # or unlink another edition's asset inside root_dir.
        cur = self.root_dir
        for part in canonical_key.split("/"):
            cur = cur / part
            if cur.is_symlink():
                raise InvalidAssetKeyError(f"Symlink component rejected in asset key: {asset_key!r}")
        candidate = raw_candidate.resolve()
        if not candidate.is_relative_to(self.root_dir):
            raise InvalidAssetKeyError(f"Resolved asset path escapes storage root: {asset_key!r}")
        return candidate

    def store_bytes(
        self,
        asset_key: str,
        payload: bytes,
        *,
        expected_sha256: Optional[str] = None,
        content_type: str = "application/octet-stream",
        overwrite: bool = False,
    ) -> StoredAssetRecord:
        """Atomically persist bytes to private storage and verify SHA-256."""
        if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
            raise NewspaperStorageError("Refusing to store empty payload.")

        raw = bytes(payload)
        actual_sha = compute_sha256_bytes(raw)
        if expected_sha256 is not None and actual_sha != expected_sha256.strip().lower():
            raise StorageIntegrityError(
                f"Input payload SHA-256 mismatch: expected {expected_sha256}, got {actual_sha}"
            )

        target = self.resolve_path(asset_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and not overwrite:
            raise NewspaperStorageError(f"Asset already exists at key '{asset_key}' and overwrite=False.")

        tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise StorageSpaceExhaustedError(
                    "Insufficient disk space while writing private Newspaper asset."
                ) from exc
            raise NewspaperStorageError(
                f"Private Newspaper asset write failed ({exc.__class__.__name__})."
            ) from exc
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        return StoredAssetRecord(
            asset_key=validate_asset_key(asset_key),
            sha256=actual_sha,
            size_bytes=len(raw),
            content_type=content_type,
        )

    def exists(self, asset_key: str) -> bool:
        target = self.resolve_path(asset_key)
        return target.is_file()

    def verify_integrity(self, asset_key: str, expected_sha256: str) -> bool:
        target = self.resolve_path(asset_key)
        if not target.is_file():
            raise AssetNotFoundError(f"Stored asset not found: {asset_key}")
        actual = compute_sha256_file(target)
        return actual == (expected_sha256 or "").strip().lower()

    def read_bytes(self, asset_key: str, *, expected_sha256: Optional[str] = None) -> bytes:
        target = self.resolve_path(asset_key)
        if not target.is_file():
            raise AssetNotFoundError(f"Stored asset not found: {asset_key}")
        data = target.read_bytes()
        if expected_sha256 is not None:
            actual = compute_sha256_bytes(data)
            if actual != expected_sha256.strip().lower():
                raise StorageIntegrityError(
                    f"Stored asset '{asset_key}' failed integrity verification "
                    f"(expected {expected_sha256}, got {actual})."
                )
        return data

    def delete_asset(self, asset_key: str) -> bool:
        target = self.resolve_path(asset_key)
        if not target.is_file():
            return False
        target.unlink()
        return True

    def cleanup_orphans(self, asset_keys: Sequence[str]) -> List[str]:
        """Remove stored files for rolled-back/failed registrations safely."""
        removed: List[str] = []
        for key in asset_keys:
            try:
                if self.delete_asset(key):
                    removed.append(key)
            except InvalidAssetKeyError:
                continue
        return removed


def inspect_storage_usage(
    storage: LocalNewspaperStorage,
    *,
    referenced_keys: Optional[AbstractSet[str]] = None,
) -> StorageUsageReport:
    """Read-only inventory of private Newspaper storage; never modifies or deletes files."""
    bytes_by_cat: Dict[str, int] = {}
    count_by_cat: Dict[str, int] = {}
    found_keys = set()
    symlinks: List[str] = []
    total_files = 0
    total_bytes = 0
    root = storage.root_dir

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for dname in list(dirnames):
            cand = dp / dname
            if cand.is_symlink():
                symlinks.append(cand.relative_to(root).as_posix())
                dirnames.remove(dname)
        for fname in filenames:
            fp = dp / fname
            rel = fp.relative_to(root).as_posix()
            if fp.is_symlink():
                symlinks.append(rel)
                continue
            if fname.startswith(".") and fname.endswith(".tmp"):
                cat = "temp"
            else:
                cat = rel.split("/", 1)[0] if "/" in rel else "root"
            size = int(fp.stat().st_size)
            total_files += 1
            total_bytes += size
            bytes_by_cat[cat] = bytes_by_cat.get(cat, 0) + size
            count_by_cat[cat] = count_by_cat.get(cat, 0) + 1
            if cat in ALLOWED_ASSET_KINDS:
                found_keys.add(rel)

    orphans: Tuple[str, ...] = ()
    missing: Tuple[str, ...] = ()
    if referenced_keys is not None:
        norm_refs = {k.strip() for k in referenced_keys if isinstance(k, str) and k.strip()}
        orphans = tuple(sorted(found_keys - norm_refs))
        missing = tuple(sorted(norm_refs - found_keys))

    return StorageUsageReport(
        total_files=total_files,
        total_bytes=total_bytes,
        bytes_by_category=bytes_by_cat,
        file_count_by_category=count_by_cat,
        orphan_keys=orphans,
        missing_referenced_keys=missing,
        symlink_entries=tuple(sorted(symlinks)),
    )
