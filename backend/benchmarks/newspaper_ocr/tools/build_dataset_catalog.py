"""Persistent read-only Marathi Newspaper Dataset Inventory & SQLite Catalog (Phase 4C.1.1).

Three explicit operational modes:
1. `discovery` (DEFAULT): Lightweight recursive filesystem stat scan only. Records relative paths,
   sizes, mtimes, extensions, publication/language/regional-edition candidates, and dates. NEVER
   opens any PDF, renders pages, extracts text, runs OCR, or computes bulk SHA-256 hashes (safe for
   unhydrated streamed Google Drive Desktop collections).
2. `selective`: Runs Pass 2 `pypdfium2` metadata inspection strictly on explicitly requested target
   documents (by `--doc-id`, `--publication`, or `--candidate-list`), caching results in SQLite
   and skipping unchanged cached PDFs.
3. `full`: Explicit full-corpus Pass 2 inspection (never default), skipping unchanged cached PDFs
   unless `--full-refresh` is also supplied.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

SCHEMA_VERSION = "4c1.1-v1"
INVENTORY_MODES = ("discovery", "selective", "full")
PRIMARY_BENCHMARK_PUBLICATIONS = ("loksatta", "lokmat_marathi", "sakal", "maharashtra_times")
ALL_KNOWN_MARATHI_PUBLICATIONS = (
    "divya_marathi",
    "lokmat_marathi",
    "loksatta",
    "maharashtra_times",
    "pudhari",
    "sakal",
)

# Windows file attribute flags for streamed / cloud-only files (`stat_result.st_file_attributes`)
WIN_FILE_ATTRIBUTE_OFFLINE = 0x00001000
WIN_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000

DATE_PATTERNS = (
    re.compile(r"(?<!\d)(20\d{2})[-_/]?(0[1-9]|1[0-2])[-_/]?(0[1-9]|[12]\d|3[01])(?!\d)"),
    re.compile(r"(?<!\d)(0[1-9]|[12]\d|3[01])[-_/]?(0[1-9]|1[0-2])[-_/]?(20\d{2})(?!\d)"),
)


@dataclass(frozen=True)
class PDFInspectionMetadata:
    """Lightweight PDF metadata captured without text extraction or rendering."""

    page_count: Optional[int]
    is_encrypted: bool
    is_readable: bool
    page_dimensions: List[Tuple[float, float]]
    pdf_title: Optional[str] = None
    pdf_author: Optional[str] = None
    pdf_creator: Optional[str] = None
    pdf_producer: Optional[str] = None
    pdf_creation_date: Optional[str] = None
    pdf_mod_date: Optional[str] = None
    pdf_metadata: Optional[Dict[str, str]] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None


PDFInspectorFn = Callable[[Path], PDFInspectionMetadata]


def get_default_catalog_dir() -> Path:
    """Return external persistent catalog directory outside any Git checkout."""
    env_dir = (os.environ.get("EUREKA_DATASET_CATALOG_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local_app:
        return (Path(local_app) / "EUREKA_DATASET_CATALOG").resolve()
    return (Path.home() / ".local" / "share" / "EUREKA_DATASET_CATALOG").resolve()


def resolve_dataset_root(cli_root: Optional[Path] = None) -> Path:
    """Resolve authoritative read-only dataset root from CLI or EUREKA_NEWSPAPER_DATASET_ROOT."""
    if cli_root is not None:
        root = Path(cli_root).expanduser().resolve()
    else:
        env_root = (os.environ.get("EUREKA_NEWSPAPER_DATASET_ROOT") or "").strip()
        if not env_root:
            raise ValueError(
                "Dataset root is not configured. Supply --dataset-root or set "
                "EUREKA_NEWSPAPER_DATASET_ROOT to your local dataset directory."
            )
        root = Path(env_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Configured dataset root does not exist or is not a directory: {root}")
    return root


def _stable_doc_id(rel_posix: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"eureka-newspaper-dataset:{rel_posix}"))


def _normalize_pub_token(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def classify_publication_metadata(rel_posix: str) -> Tuple[str, str, Optional[str], str]:
    """Extract (candidate_publication, candidate_language, candidate_regional_edition, confidence_rule).

    - Preserves all 6 Marathi Drive directories (Divya_Marathi, Lokmat, Loksatta,
      Maharashtra_Times, Pudhari, Sakal) separately from Hindi `Lokmat Samachar`.
    - Treats district subdirectories immediately below a publication folder as
      `candidate_regional_edition` metadata, NEVER as separate publications.
    """
    parts = PurePosixPath(rel_posix).parts
    norm_parts = [_normalize_pub_token(p) for p in parts]
    joined = "/".join(norm_parts)

    pub_code = "UNKNOWN"
    lang = "unknown"
    rule = "ambiguous_or_unrecognized"
    pub_idx: Optional[int] = None

    if "lokmat_samachar" in joined or ("lokmat" in joined and "samachar" in joined):
        pub_code, lang, rule = "lokmat_samachar_hindi", "hi", "explicit_lokmat_samachar_hindi"
        for i, p in enumerate(norm_parts[:-1]):
            if "lokmat" in p:
                pub_idx = i
                break
    else:
        matchers = (
            ("divya_marathi", lambda p: "divya_marathi" in p or "divyamarathi" in p),
            ("loksatta", lambda p: "loksatta" in p),
            ("maharashtra_times", lambda p: "maharashtra_times" in p or "maharashtratimes" in p),
            ("pudhari", lambda p: "pudhari" in p),
            ("sakal", lambda p: "sakal" in p),
            ("lokmat_marathi", lambda p: p == "lokmat" or p.startswith("lokmat_")),
        )
        # Check directory components first (higher precision), then filename
        for code, pred in matchers:
            for i, p in enumerate(norm_parts[:-1]):
                if pred(p):
                    pub_code, lang, rule, pub_idx = code, "mr", "directory_match", i
                    break
            if pub_code != "UNKNOWN":
                break
        if pub_code == "UNKNOWN":
            fname_norm = norm_parts[-1] if norm_parts else ""
            for code, pred in matchers:
                if pred(fname_norm):
                    pub_code, lang, rule = code, "mr", "filename_match"
                    break

    regional_edition: Optional[str] = None
    if pub_idx is not None and (pub_idx + 1) < (len(parts) - 1):
        # Immediate subdirectory under publication directory (e.g. Lokmat/Pune/file.pdf -> Pune)
        raw_region = parts[pub_idx + 1].strip()
        if raw_region and not DATE_PATTERNS[0].fullmatch(raw_region):
            regional_edition = raw_region

    return pub_code, lang, regional_edition, rule


def infer_candidate_date(rel_posix: str) -> Optional[str]:
    """Extract YYYY-MM-DD strictly from valid calendar tokens in relative path."""
    for pat_idx, pat in enumerate(DATE_PATTERNS):
        for match in pat.finditer(rel_posix):
            try:
                if pat_idx == 0:
                    y, m, d = int(match.group(1)), int(match.group(2)), int(match.group(3))
                else:
                    d, m, y = int(match.group(1)), int(match.group(2)), int(match.group(3))
                dt = datetime(y, m, d)
                if 1990 <= dt.year <= 2035:
                    return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue
    return None


def inspect_pdf_with_pypdfium2(pdf_path: Path) -> PDFInspectionMetadata:
    """Pass 2 lightweight metadata reader via permissive `pypdfium2` (zero OCR, zero render, zero full text)."""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise RuntimeError(
            "pypdfium2 is required for PDF inspection modes (`selective` / `full`). Run with a Python "
            "environment containing `pypdfium2` (e.g., eureka-ocr-bench venv311)."
        ) from exc

    doc = None
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        page_count = len(doc)
        dims: List[Tuple[float, float]] = []
        for idx in range(page_count):
            page = doc[idx]
            try:
                w, h = page.get_size()
                dims.append((round(float(w), 2), round(float(h), 2)))
            finally:
                page.close()

        meta: Dict[str, str] = {}
        try:
            raw_meta = doc.get_metadata_dict() or {}
            meta = {str(k): str(v).strip() for k, v in raw_meta.items() if str(v or "").strip()}
        except Exception:
            meta = {}

        return PDFInspectionMetadata(
            page_count=page_count,
            is_encrypted=False,
            is_readable=True,
            page_dimensions=dims,
            pdf_title=meta.get("Title"),
            pdf_author=meta.get("Author"),
            pdf_creator=meta.get("Creator"),
            pdf_producer=meta.get("Producer"),
            pdf_creation_date=meta.get("CreationDate"),
            pdf_mod_date=meta.get("ModDate"),
            pdf_metadata=meta or None,
        )
    except Exception as exc:
        err_msg = str(exc)
        lower_err = err_msg.lower()
        is_enc = "password" in lower_err or "encrypt" in lower_err
        return PDFInspectionMetadata(
            page_count=None,
            is_encrypted=is_enc,
            is_readable=False,
            page_dimensions=[],
            error_type=type(exc).__name__,
            error_message=err_msg[:500],
        )
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def init_catalog_db(conn: sqlite3.Connection) -> None:
    """Create or migrate minimal relocatable SQLite catalog schema."""
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS catalog_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS publications (
            publication_code TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            language TEXT NOT NULL DEFAULT 'mr',
            is_primary_pilot INTEGER NOT NULL DEFAULT 0,
            classification_note TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS documents (
            doc_id TEXT PRIMARY KEY,
            relative_path TEXT NOT NULL UNIQUE,
            original_filename TEXT NOT NULL,
            extension TEXT NOT NULL,
            detected_file_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            parent_dir TEXT NOT NULL,
            candidate_publication TEXT NOT NULL,
            candidate_language TEXT NOT NULL DEFAULT 'unknown',
            candidate_regional_edition TEXT,
            publication_confidence TEXT NOT NULL,
            candidate_edition_date TEXT,
            page_count INTEGER,
            is_encrypted INTEGER NOT NULL DEFAULT 0,
            is_readable INTEGER,
            page_width_pt REAL,
            page_height_pt REAL,
            pdf_title TEXT,
            pdf_author TEXT,
            pdf_creator TEXT,
            pdf_producer TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            sha256_optional TEXT,
            inventory_status TEXT NOT NULL,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            metadata_inspected_at TEXT
        );

        CREATE INDEX IF NOT EXISTS ix_documents_pub_status ON documents(candidate_publication, inventory_status);
        CREATE INDEX IF NOT EXISTS ix_documents_size_pages ON documents(size_bytes, page_count);

        CREATE TABLE IF NOT EXISTS pages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
            page_number INTEGER NOT NULL,
            width_pt REAL,
            height_pt REAL,
            aspect_ratio REAL,
            candidate_role TEXT,
            UNIQUE(doc_id, page_number)
        );

        CREATE TABLE IF NOT EXISTS inventory_errors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            relative_path TEXT NOT NULL,
            pass_name TEXT NOT NULL,
            error_type TEXT NOT NULL,
            error_message TEXT NOT NULL,
            recorded_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS benchmark_selection (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            selection_group TEXT NOT NULL,
            publication_code TEXT NOT NULL,
            doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
            page_number INTEGER NOT NULL,
            role_rationale TEXT NOT NULL,
            ground_truth_relpath TEXT,
            selected_at TEXT NOT NULL,
            UNIQUE(selection_group, doc_id, page_number)
        );
        """
    )

    # Idempotent upgrade for Phase 4C.1 v1 SQLite files if already created
    existing_doc_cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
    if "candidate_language" not in existing_doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN candidate_language TEXT NOT NULL DEFAULT 'unknown';")
    if "candidate_regional_edition" not in existing_doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN candidate_regional_edition TEXT;")

    existing_pub_cols = {r[1] for r in conn.execute("PRAGMA table_info(publications)").fetchall()}
    if "language" not in existing_pub_cols:
        conn.execute("ALTER TABLE publications ADD COLUMN language TEXT NOT NULL DEFAULT 'mr';")
    if "is_primary_pilot" not in existing_pub_cols:
        conn.execute("ALTER TABLE publications ADD COLUMN is_primary_pilot INTEGER NOT NULL DEFAULT 0;")

    known_pubs = [
        ("loksatta", "Loksatta", "mr", 1, "Primary Phase 4C Marathi benchmark publication"),
        ("lokmat_marathi", "Lokmat (Marathi)", "mr", 1, "Primary Phase 4C Marathi benchmark publication"),
        ("sakal", "Sakal", "mr", 1, "Primary Phase 4C Marathi benchmark publication"),
        ("maharashtra_times", "Maharashtra Times", "mr", 1, "Primary Phase 4C Marathi benchmark publication"),
        ("divya_marathi", "Divya Marathi", "mr", 0, "Discovered Marathi collection (secondary expansion)"),
        ("pudhari", "Pudhari", "mr", 0, "Discovered Marathi collection (secondary expansion)"),
        ("lokmat_samachar_hindi", "Lokmat Samachar (Hindi)", "hi", 0, "Hindi layout benchmark only; never merge into Marathi Lokmat"),
        ("UNKNOWN", "Unknown Publication", "unknown", 0, "Ambiguous or unrecognized source naming"),
    ]
    conn.executemany(
        """
        INSERT INTO publications (publication_code, display_name, language, is_primary_pilot, classification_note)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(publication_code) DO UPDATE SET
            display_name=excluded.display_name,
            language=excluded.language,
            is_primary_pilot=excluded.is_primary_pilot,
            classification_note=excluded.classification_note
        """,
        known_pubs,
    )
    conn.commit()


def _detect_file_type(ext: str, filename: str) -> str:
    if filename == ".gitkeep":
        return "gitkeep_marker"
    mapping = {
        ".pdf": "pdf",
        ".png": "image_png",
        ".jpg": "image_jpeg",
        ".jpeg": "image_jpeg",
        ".tif": "image_tiff",
        ".tiff": "image_tiff",
        ".zip": "zip_archive",
        ".txt": "text",
        ".json": "json",
    }
    return mapping.get(ext, "other")


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_candidate_targets_file(candidate_path: Path) -> Tuple[Set[str], Set[str]]:
    """Load explicit doc_ids and relative_paths from a CSV or newline-delimited list."""
    if not candidate_path.is_file():
        raise FileNotFoundError(f"Candidate list file not found: {candidate_path}")
    doc_ids: Set[str] = set()
    relpaths: Set[str] = set()
    if candidate_path.suffix.lower() == ".csv":
        with open(candidate_path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("doc_id"):
                    doc_ids.add(str(row["doc_id"]).strip())
                if row.get("relative_path"):
                    relpaths.add(str(row["relative_path"]).strip())
    else:
        for line in candidate_path.read_text(encoding="utf-8").splitlines():
            val = line.strip()
            if val and not val.startswith("#"):
                relpaths.add(val)
    return doc_ids, relpaths


def run_inventory(
    dataset_root: Path,
    catalog_dir: Path,
    *,
    mode: str = "discovery",
    full_refresh: bool = False,
    pdf_inspector: PDFInspectorFn = inspect_pdf_with_pypdfium2,
    inspect_doc_ids: Optional[Sequence[str]] = None,
    inspect_publications: Optional[Sequence[str]] = None,
    inspect_relpaths: Optional[Sequence[str]] = None,
    hash_doc_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Execute Mode 1 (discovery), Mode 2 (selective), or Mode 3 (full) inventory safely.

    - `discovery` (default): stat-only scan; NEVER calls `pdf_inspector` on any PDF.
    - `selective`: inspects ONLY explicitly matched target PDFs whose metadata isn't cached yet.
    - `full`: inspects all uninspected/changed PDFs (or all PDFs when `full_refresh=True`).
    """
    norm_mode = (mode or "discovery").strip().lower()
    if norm_mode not in INVENTORY_MODES:
        raise ValueError(f"Invalid inventory mode {mode!r}. Expected one of {INVENTORY_MODES}.")

    target_doc_ids = {str(x).strip() for x in (inspect_doc_ids or []) if str(x).strip()}
    target_pubs = {_normalize_pub_token(x) for x in (inspect_publications or []) if str(x).strip()}
    target_relpaths = {PurePosixPath(str(x).strip().replace("\\", "/")).as_posix() for x in (inspect_relpaths or []) if str(x).strip()}

    if norm_mode == "selective" and not (target_doc_ids or target_pubs or target_relpaths):
        raise ValueError(
            "Selective mode requires at least one explicit target (--doc-id, --publication, or --candidate-list)."
        )

    dataset_root = dataset_root.resolve()
    catalog_dir = catalog_dir.resolve()
    catalog_dir.mkdir(parents=True, exist_ok=True)
    ground_truth_dir = catalog_dir / "ground_truth"
    benchmark_out_dir = catalog_dir / "benchmark_outputs"
    ground_truth_dir.mkdir(parents=True, exist_ok=True)
    benchmark_out_dir.mkdir(parents=True, exist_ok=True)

    db_path = catalog_dir / "dataset_catalog.sqlite"
    t_start = time.perf_counter()
    now_iso = datetime.now(timezone.utc).isoformat()

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        init_catalog_db(conn)
        existing_rows = {
            row["relative_path"]: dict(row)
            for row in conn.execute("SELECT * FROM documents").fetchall()
        }

        # --- PASS 1: Stat-only Filesystem Discovery (NEVER opens PDFs) ---
        t_p1 = time.perf_counter()
        discovered_relpaths: set[str] = set()
        pass1_new = 0
        pass1_changed = 0
        pass1_unchanged = 0
        cloud_placeholder_count = 0

        for dirpath, dirnames, filenames in os.walk(dataset_root):
            dirnames.sort()
            filenames.sort()
            for fname in filenames:
                fpath = Path(dirpath) / fname
                try:
                    stat_res = fpath.stat()
                except OSError as exc:
                    rel_err = fpath.relative_to(dataset_root).as_posix()
                    conn.execute(
                        "INSERT INTO inventory_errors (doc_id, relative_path, pass_name, error_type, error_message, recorded_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (None, rel_err, "PASS_1_STAT", type(exc).__name__, str(exc)[:500], now_iso),
                    )
                    continue

                rel_posix = fpath.relative_to(dataset_root).as_posix()
                discovered_relpaths.add(rel_posix)
                doc_id = _stable_doc_id(rel_posix)
                ext = fpath.suffix.lower()
                ftype = _detect_file_type(ext, fname)
                size_bytes = int(stat_res.st_size)
                mtime_ns = int(stat_res.st_mtime_ns)
                parent_dir = PurePosixPath(rel_posix).parent.as_posix()
                cand_pub, cand_lang, cand_region, pub_conf = classify_publication_metadata(rel_posix)
                cand_date = infer_candidate_date(rel_posix)

                win_attrs = getattr(stat_res, "st_file_attributes", 0) or 0
                is_placeholder = bool(
                    win_attrs & (WIN_FILE_ATTRIBUTE_OFFLINE | WIN_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
                )
                if is_placeholder:
                    cloud_placeholder_count += 1

                prev = existing_rows.get(rel_posix)
                stat_unchanged = (
                    not full_refresh
                    and prev is not None
                    and prev["size_bytes"] == size_bytes
                    and prev["mtime_ns"] == mtime_ns
                    and prev["inventory_status"] != "REMOVED"
                )

                if stat_unchanged:
                    pass1_unchanged += 1
                    prev_meta = json.loads(prev.get("metadata_json") or "{}")
                    effective_date = prev_meta.get("verified_edition_date") or cand_date
                    conn.execute(
                        """
                        UPDATE documents SET
                            candidate_publication = ?, candidate_language = ?,
                            candidate_regional_edition = ?, publication_confidence = ?,
                            candidate_edition_date = ?, last_seen_at = ?
                        WHERE doc_id = ?
                        """,
                        (cand_pub, cand_lang, cand_region, pub_conf, effective_date, now_iso, doc_id),
                    )
                    continue

                if prev is None:
                    pass1_new += 1
                else:
                    pass1_changed += 1

                if size_bytes == 0 and ftype != "gitkeep_marker":
                    init_status = "EMPTY"
                elif ext == ".pdf":
                    init_status = "DISCOVERED_UNINSPECTED"
                else:
                    init_status = "NON_PDF"

                meta_dict = {"is_cloud_placeholder": is_placeholder}
                conn.execute(
                    """
                    INSERT INTO documents (
                        doc_id, relative_path, original_filename, extension, detected_file_type,
                        size_bytes, mtime_ns, parent_dir, candidate_publication, candidate_language,
                        candidate_regional_edition, publication_confidence, candidate_edition_date,
                        page_count, is_encrypted, is_readable, page_width_pt, page_height_pt,
                        pdf_title, pdf_author, pdf_creator, pdf_producer, metadata_json,
                        inventory_status, first_seen_at, last_seen_at, metadata_inspected_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?, NULL)
                    ON CONFLICT(relative_path) DO UPDATE SET
                        original_filename=excluded.original_filename,
                        extension=excluded.extension,
                        detected_file_type=excluded.detected_file_type,
                        size_bytes=excluded.size_bytes,
                        mtime_ns=excluded.mtime_ns,
                        parent_dir=excluded.parent_dir,
                        candidate_publication=excluded.candidate_publication,
                        candidate_language=excluded.candidate_language,
                        candidate_regional_edition=excluded.candidate_regional_edition,
                        publication_confidence=excluded.publication_confidence,
                        candidate_edition_date=excluded.candidate_edition_date,
                        page_count=NULL,
                        is_encrypted=0,
                        is_readable=NULL,
                        page_width_pt=NULL,
                        page_height_pt=NULL,
                        pdf_title=NULL,
                        pdf_author=NULL,
                        pdf_creator=NULL,
                        pdf_producer=NULL,
                        metadata_json=excluded.metadata_json,
                        inventory_status=excluded.inventory_status,
                        last_seen_at=excluded.last_seen_at,
                        metadata_inspected_at=NULL
                    """,
                    (
                        doc_id, rel_posix, fname, ext, ftype,
                        size_bytes, mtime_ns, parent_dir, cand_pub, cand_lang,
                        cand_region, pub_conf, cand_date, json.dumps(meta_dict),
                        init_status, prev["first_seen_at"] if prev else now_iso, now_iso,
                    ),
                )

        removed_count = 0
        for rel_old, old_row in existing_rows.items():
            if rel_old not in discovered_relpaths and old_row["inventory_status"] != "REMOVED":
                conn.execute(
                    "UPDATE documents SET inventory_status = 'REMOVED', last_seen_at = ? WHERE doc_id = ?",
                    (now_iso, old_row["doc_id"]),
                )
                removed_count += 1

        pass1_ms = round((time.perf_counter() - t_p1) * 1000.0, 2)

        # --- PASS 2: Selective or Explicit Full PDF Inspection (NEVER runs in `discovery` mode) ---
        t_p2 = time.perf_counter()
        pass2_inspected = 0
        pass2_cached_skipped = 0

        if norm_mode in ("selective", "full"):
            pdf_candidates = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM documents
                    WHERE extension = '.pdf' AND size_bytes > 0 AND inventory_status != 'REMOVED'
                    ORDER BY relative_path ASC
                    """
                ).fetchall()
            ]
            for doc in pdf_candidates:
                if norm_mode == "selective":
                    matches_target = (
                        doc["doc_id"] in target_doc_ids
                        or _normalize_pub_token(doc["candidate_publication"]) in target_pubs
                        or doc["relative_path"] in target_relpaths
                    )
                    if not matches_target:
                        continue

                already_cached = doc["inventory_status"] in ("INDEXED", "ENCRYPTED", "UNREADABLE")
                if already_cached and not full_refresh:
                    pass2_cached_skipped += 1
                    continue

                fpath = dataset_root / Path(*PurePosixPath(doc["relative_path"]).parts)
                pass2_inspected += 1
                meta_res = pdf_inspector(fpath)
                doc_id = doc["doc_id"]
                rel_posix = doc["relative_path"]

                conn.execute("DELETE FROM pages WHERE doc_id = ?", (doc_id,))

                if meta_res.is_encrypted:
                    inv_status = "ENCRYPTED"
                    conn.execute(
                        "INSERT INTO inventory_errors (doc_id, relative_path, pass_name, error_type, error_message, recorded_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (doc_id, rel_posix, "PASS_2_PDF", meta_res.error_type or "EncryptedPDF", meta_res.error_message or "Password required", now_iso),
                    )
                elif not meta_res.is_readable or not meta_res.page_count:
                    inv_status = "UNREADABLE"
                    conn.execute(
                        "INSERT INTO inventory_errors (doc_id, relative_path, pass_name, error_type, error_message, recorded_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (doc_id, rel_posix, "PASS_2_PDF", meta_res.error_type or "UnreadablePDF", meta_res.error_message or "Zero/unreadable pages", now_iso),
                    )
                else:
                    inv_status = "INDEXED"
                    for pno, (pw, ph) in enumerate(meta_res.page_dimensions, start=1):
                        ratio = round(pw / ph, 4) if ph > 0 else None
                        conn.execute(
                            "INSERT INTO pages (doc_id, page_number, width_pt, height_pt, aspect_ratio) VALUES (?, ?, ?, ?, ?)",
                            (doc_id, pno, pw, ph, ratio),
                        )

                first_w = meta_res.page_dimensions[0][0] if meta_res.page_dimensions else None
                first_h = meta_res.page_dimensions[0][1] if meta_res.page_dimensions else None
                prev_meta = json.loads(doc.get("metadata_json") or "{}")
                if meta_res.pdf_creation_date:
                    prev_meta["pdf_creation_date"] = meta_res.pdf_creation_date
                if meta_res.pdf_mod_date:
                    prev_meta["pdf_mod_date"] = meta_res.pdf_mod_date
                if meta_res.pdf_metadata:
                    prev_meta["pdf_metadata"] = meta_res.pdf_metadata
                prev_meta["has_missing_pdf_metadata"] = not any(
                    [
                        meta_res.pdf_title,
                        meta_res.pdf_author,
                        meta_res.pdf_creator,
                        meta_res.pdf_producer,
                        meta_res.pdf_creation_date,
                        meta_res.pdf_mod_date,
                    ]
                )
                conn.execute(
                    """
                    UPDATE documents SET
                        page_count = ?, is_encrypted = ?, is_readable = ?,
                        page_width_pt = ?, page_height_pt = ?,
                        pdf_title = ?, pdf_author = ?, pdf_creator = ?, pdf_producer = ?,
                        metadata_json = ?, inventory_status = ?, metadata_inspected_at = ?
                    WHERE doc_id = ?
                    """,
                    (
                        meta_res.page_count,
                        1 if meta_res.is_encrypted else 0,
                        1 if meta_res.is_readable else 0,
                        first_w,
                        first_h,
                        meta_res.pdf_title,
                        meta_res.pdf_author,
                        meta_res.pdf_creator,
                        meta_res.pdf_producer,
                        json.dumps(prev_meta),
                        inv_status,
                        now_iso,
                        doc_id,
                    ),
                )

        pass2_ms = round((time.perf_counter() - t_p2) * 1000.0, 2)

        # Optional selective SHA-256 ONLY for explicitly requested doc_ids
        if hash_doc_ids:
            for hid in hash_doc_ids:
                row = conn.execute(
                    "SELECT doc_id, relative_path FROM documents WHERE doc_id = ? AND inventory_status != 'REMOVED'",
                    (hid,),
                ).fetchone()
                if row is not None:
                    fpath = dataset_root / Path(*PurePosixPath(row["relative_path"]).parts)
                    if fpath.is_file():
                        digest = compute_sha256_file(fpath)
                        conn.execute("UPDATE documents SET sha256_optional = ? WHERE doc_id = ?", (digest, hid))

        conn.execute("INSERT OR REPLACE INTO catalog_metadata (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        conn.execute("INSERT OR REPLACE INTO catalog_metadata (key, value) VALUES ('dataset_root', ?)", (str(dataset_root),))
        conn.execute("INSERT OR REPLACE INTO catalog_metadata (key, value) VALUES ('last_mode', ?)", (norm_mode,))
        conn.execute("INSERT OR REPLACE INTO catalog_metadata (key, value) VALUES ('last_scan_at', ?)", (now_iso,))
        conn.commit()

        summary = _build_summary_and_exports(
            conn,
            mode=norm_mode,
            dataset_root=dataset_root,
            catalog_dir=catalog_dir,
            now_iso=now_iso,
            pass1_stats={
                "new": pass1_new,
                "changed": pass1_changed,
                "unchanged": pass1_unchanged,
                "removed": removed_count,
                "cloud_placeholders": cloud_placeholder_count,
                "runtime_ms": pass1_ms,
            },
            pass2_stats={
                "mode": norm_mode,
                "inspected_pdfs": pass2_inspected,
                "cached_skipped": pass2_cached_skipped,
                "runtime_ms": pass2_ms,
            },
            total_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
        )
        conn.commit()
        return summary
    finally:
        conn.close()


def _size_bucket(size_bytes: int) -> str:
    if size_bytes == 0:
        return "empty_0B"
    if size_bytes < 1024 * 1024:
        return "under_1MB"
    if size_bytes < 10 * 1024 * 1024:
        return "1MB_to_10MB"
    if size_bytes < 50 * 1024 * 1024:
        return "10MB_to_50MB"
    return "over_50MB"


def _build_summary_and_exports(
    conn: sqlite3.Connection,
    *,
    mode: str,
    dataset_root: Path,
    catalog_dir: Path,
    now_iso: str,
    pass1_stats: Dict[str, Any],
    pass2_stats: Dict[str, Any],
    total_ms: float,
) -> Dict[str, Any]:
    active_docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE inventory_status != 'REMOVED' ORDER BY relative_path ASC").fetchall()]
    all_errors = [dict(r) for r in conn.execute("SELECT * FROM inventory_errors ORDER BY id ASC").fetchall()]

    non_marker_docs = [d for d in active_docs if d["detected_file_type"] != "gitkeep_marker"]
    pdfs = [d for d in active_docs if d["extension"] == ".pdf"]
    other_formats: Dict[str, int] = {}
    size_dist: Dict[str, int] = {"empty_0B": 0, "under_1MB": 0, "1MB_to_10MB": 0, "10MB_to_50MB": 0, "over_50MB": 0}
    pub_counts: Dict[str, Dict[str, Any]] = {}

    for d in active_docs:
        ext = d["extension"] or "(none)"
        if d["extension"] != ".pdf":
            other_formats[ext] = other_formats.get(ext, 0) + 1
        size_dist[_size_bucket(int(d["size_bytes"]))] += 1

        pub = d["candidate_publication"]
        entry = pub_counts.setdefault(
            pub,
            {
                "language": d.get("candidate_language", "unknown"),
                "is_primary_4pub_target": pub in PRIMARY_BENCHMARK_PUBLICATIONS,
                "file_count": 0,
                "pdf_count": 0,
                "uninspected_pdf_count": 0,
                "readable_pdf_count": 0,
                "total_pages": 0,
                "total_bytes": 0,
                "regional_editions": [],
            },
        )
        entry["file_count"] += 1
        entry["total_bytes"] += int(d["size_bytes"])
        reg = d.get("candidate_regional_edition")
        if reg and reg not in entry["regional_editions"]:
            entry["regional_editions"].append(reg)
        if d["extension"] == ".pdf":
            entry["pdf_count"] += 1
            if d["inventory_status"] == "DISCOVERED_UNINSPECTED":
                entry["uninspected_pdf_count"] += 1
            elif d["inventory_status"] == "INDEXED":
                entry["readable_pdf_count"] += 1
                entry["total_pages"] += int(d["page_count"] or 0)

    dates = sorted({d["candidate_edition_date"] for d in non_marker_docs if d["candidate_edition_date"]})
    total_storage_bytes = sum(int(d["size_bytes"]) for d in active_docs)
    total_pdf_pages = sum(int(d["page_count"] or 0) for d in pdfs if d["inventory_status"] == "INDEXED")

    corrupted_pdfs = [d["relative_path"] for d in pdfs if d["inventory_status"] == "UNREADABLE"]
    encrypted_pdfs = [d["relative_path"] for d in pdfs if d["inventory_status"] == "ENCRYPTED"]
    uninspected_pdfs = [d["relative_path"] for d in pdfs if d["inventory_status"] == "DISCOVERED_UNINSPECTED"]
    empty_files = [d["relative_path"] for d in non_marker_docs if int(d["size_bytes"]) == 0]

    # Duplicate candidates grouped lazily by (size_bytes, page_count)
    dup_buckets: Dict[Tuple[int, Optional[int]], List[Dict[str, Any]]] = {}
    for d in non_marker_docs:
        key = (int(d["size_bytes"]), d["page_count"])
        dup_buckets.setdefault(key, []).append(d)
    duplicate_candidates = [
        {"size_bytes": k[0], "page_count": k[1], "paths": [x["relative_path"] for x in items]}
        for k, items in dup_buckets.items()
        if len(items) > 1
    ]

    missing_meta_count = sum(
        1
        for d in pdfs
        if d["inventory_status"] == "INDEXED" and json.loads(d.get("metadata_json") or "{}").get("has_missing_pdf_metadata")
    )

    candidate_issues: List[Dict[str, Any]] = []
    incomplete_or_ambiguous: List[Dict[str, Any]] = []
    for d in pdfs:
        if d["inventory_status"] != "INDEXED":
            continue
        pcount = int(d["page_count"] or 0)
        pub = d["candidate_publication"]
        if pub not in PRIMARY_BENCHMARK_PUBLICATIONS:
            if pub == "UNKNOWN" or pcount < 4:
                incomplete_or_ambiguous.append({"relative_path": d["relative_path"], "publication": pub, "page_count": pcount, "reason": "unknown_or_non_target"})
            continue

        dim_rows = conn.execute(
            "SELECT page_number, width_pt, height_pt FROM pages WHERE doc_id = ? ORDER BY page_number ASC",
            (d["doc_id"],),
        ).fetchall()
        unique_dims = {(r["width_pt"], r["height_pt"]) for r in dim_rows}
        unusual_notes: List[str] = []
        if len(unique_dims) > 2:
            unusual_notes.append(f"{len(unique_dims)} distinct page geometries")
        if pcount >= 8 and d["candidate_edition_date"]:
            conf = "HIGH"
        elif pcount >= 6:
            conf = "MEDIUM"
        else:
            conf = "LOW"
            unusual_notes.append(f"short page count ({pcount} pages) for full broadsheet")

        cand_item = {
            "doc_id": d["doc_id"],
            "publication": pub,
            "language": d["candidate_language"],
            "regional_edition": d.get("candidate_regional_edition") or "UNSPECIFIED",
            "edition_or_date": d["candidate_edition_date"] or "UNDATED",
            "relative_path": d["relative_path"],
            "page_count": pcount,
            "size_bytes": int(d["size_bytes"]),
            "completeness_confidence": conf,
            "evidence": (
                f"Indexed {pcount} readable PDF pages via pypdfium2 "
                f"(region={d.get('candidate_regional_edition') or 'none'}, date={d['candidate_edition_date'] or 'missing'}); "
                "filename alone never treated as proof."
            ),
            "unusual_page_notes": "; ".join(unusual_notes) if unusual_notes else "none",
        }
        if conf in ("HIGH", "MEDIUM"):
            candidate_issues.append(cand_item)
        else:
            incomplete_or_ambiguous.append(cand_item)

    conn.execute("DELETE FROM benchmark_selection WHERE selection_group = 'pilot_12page'")
    pilot_rows: List[Dict[str, Any]] = []
    for pub in PRIMARY_BENCHMARK_PUBLICATIONS:
        pub_cands = [c for c in candidate_issues if c["publication"] == pub]
        if not pub_cands:
            continue
        best = sorted(pub_cands, key=lambda c: (-c["page_count"], c["relative_path"]))[0]
        pcount = best["page_count"]
        if pcount >= 6:
            picks = [
                (1, "Page 1 — front page masthead, large headlines, multi-column anchor"),
                (max(2, pcount // 3), "Middle editorial/news page — dense Marathi text columns"),
                (max(3, (2 * pcount) // 3), "Late inner/district/ad page — photos, captions & layout variety"),
            ]
        else:
            picks = [(p, f"Available page {p}/{pcount}") for p in range(1, min(pcount, 3) + 1)]

        for pno, rationale in picks:
            gt_rel = f"ground_truth/{pub}/{best['edition_or_date']}_page_{pno:03d}.txt"
            conn.execute(
                """
                INSERT OR REPLACE INTO benchmark_selection
                    (selection_group, publication_code, doc_id, page_number, role_rationale, ground_truth_relpath, selected_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("pilot_12page", pub, best["doc_id"], pno, rationale, gt_rel, now_iso),
            )
            pilot_rows.append(
                {
                    "selection_group": "pilot_12page",
                    "publication_code": pub,
                    "doc_id": best["doc_id"],
                    "relative_path": best["relative_path"],
                    "regional_edition": best["regional_edition"],
                    "edition_date": best["edition_or_date"],
                    "page_number": pno,
                    "role_rationale": rationale,
                    "ground_truth_relpath": gt_rel,
                    "ground_truth_status": "MISSING_HUMAN_TRANSCRIPTION",
                }
            )

    summary: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "generated_at": now_iso,
        "dataset_root": str(dataset_root),
        "catalog_dir": str(catalog_dir),
        "sqlite_path": str(catalog_dir / "dataset_catalog.sqlite"),
        "pass1": pass1_stats,
        "pass2": pass2_stats,
        "total_runtime_ms": total_ms,
        "totals": {
            "total_files": len(active_docs),
            "non_marker_files": len(non_marker_docs),
            "pdf_count": len(pdfs),
            "uninspected_pdf_count": len(uninspected_pdfs),
            "other_formats": other_formats,
            "total_storage_bytes": total_storage_bytes,
            "total_storage_mb": round(total_storage_bytes / (1024 * 1024), 3),
            "file_size_distribution": size_dist,
            "total_pdf_pages": total_pdf_pages,
            "unknown_publication_count": pub_counts.get("UNKNOWN", {}).get("file_count", 0),
            "corrupted_pdf_count": len(corrupted_pdfs),
            "encrypted_pdf_count": len(encrypted_pdfs),
            "duplicate_candidate_groups": len(duplicate_candidates),
            "empty_file_count": len(empty_files),
            "missing_pdf_metadata_count": missing_meta_count,
            "inventory_errors_count": len(all_errors),
        },
        "counts_by_publication": pub_counts,
        "date_coverage": {
            "min_date": dates[0] if dates else None,
            "max_date": dates[-1] if dates else None,
            "distinct_date_count": len(dates),
        },
        "corrupted_pdfs": corrupted_pdfs,
        "encrypted_pdfs": encrypted_pdfs,
        "uninspected_pdfs_count": len(uninspected_pdfs),
        "empty_files": empty_files,
        "duplicate_candidates": duplicate_candidates,
        "candidate_full_issues": candidate_issues,
        "incomplete_or_ambiguous_issues": incomplete_or_ambiguous,
        "pilot_12page_recommendations": pilot_rows,
        "benchmark_tracks": {
            "ocr_accuracy_pilot": "12 recommended pages (~3 per Loksatta/Lokmat_Marathi/Sakal/Maharashtra_Times) scored only after human ground-truth files are placed under ground_truth/.",
            "full_edition_throughput_storage": "Every page across 4 selected full issues via isolated worker + LocalNewspaperStorage.",
            "controlled_2x_replay": "Separate duplicate-workload replay preserving logical uniqueness (publication_id, edition_code, publish_date) and SHA-256 idempotency.",
        },
    }

    _write_csv(
        catalog_dir / "documents_catalog.csv",
        active_docs,
        [
            "doc_id", "relative_path", "original_filename", "extension", "detected_file_type",
            "size_bytes", "candidate_publication", "candidate_language", "candidate_regional_edition",
            "publication_confidence", "candidate_edition_date", "page_count",
            "is_encrypted", "is_readable", "inventory_status", "sha256_optional",
        ],
    )
    _write_csv(
        catalog_dir / "benchmark_selection.csv",
        pilot_rows,
        [
            "selection_group", "publication_code", "doc_id", "relative_path", "regional_edition",
            "edition_date", "page_number", "role_rationale", "ground_truth_relpath", "ground_truth_status",
        ],
    )
    (catalog_dir / "inventory_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (catalog_dir / "inventory_summary.md").write_text(_render_markdown_summary(summary), encoding="utf-8")
    return summary


def _write_csv(path: Path, rows: Iterable[Dict[str, Any]], fieldnames: Sequence[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _render_markdown_summary(summary: Dict[str, Any]) -> str:
    t = summary["totals"]
    lines = [
        "# Project EUREKA — Newspaper Dataset Inventory Summary",
        "",
        f"- **Mode:** `{summary['mode']}` | **Generated:** `{summary['generated_at']}`",
        f"- **Dataset Root (Immutable Originals):** `{summary['dataset_root']}`",
        f"- **SQLite Catalog:** `{summary['sqlite_path']}`",
        f"- **Pass 1 (Stat-only):** `new={summary['pass1']['new']}`, `changed={summary['pass1']['changed']}`, `unchanged={summary['pass1']['unchanged']}`, `removed={summary['pass1']['removed']}`, `cloud_placeholders={summary['pass1']['cloud_placeholders']}` (`{summary['pass1']['runtime_ms']} ms`)",
        f"- **Pass 2 (`{summary['pass2']['mode']}` PDF inspection):** `inspected_pdfs={summary['pass2']['inspected_pdfs']}`, `cached_skipped={summary['pass2']['cached_skipped']}` (`{summary['pass2']['runtime_ms']} ms`)",
        "",
        "## Aggregate Metrics",
        "",
        f"- **Total active files:** {t['total_files']} (non-marker files: {t['non_marker_files']})",
        f"- **PDF count:** {t['pdf_count']} | **Inspected pages:** {t['total_pdf_pages']} | **Uninspected PDFs:** {t['uninspected_pdf_count']}",
        f"- **Other formats:** `{json.dumps(t['other_formats'])}`",
        f"- **Total storage:** {t['total_storage_bytes']} bytes ({t['total_storage_mb']} MB)",
        f"- **Size distribution:** `{json.dumps(t['file_size_distribution'])}`",
        f"- **Unknown publication files:** {t['unknown_publication_count']}",
        f"- **Date coverage:** `{summary['date_coverage']['min_date']}` .. `{summary['date_coverage']['max_date']}` ({summary['date_coverage']['distinct_date_count']} distinct dates)",
        f"- **Corrupted/unreadable PDFs:** {t['corrupted_pdf_count']} | **Encrypted PDFs:** {t['encrypted_pdf_count']} | **Empty files:** {t['empty_file_count']}",
        "",
        "## Counts by Publication (District Folders Preserved as Regional Editions)",
        "",
        "| Publication | Lang | Primary 4-Pub? | Files | PDFs | Inspected | Uninspected | Pages | Regions |",
        "|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for pub, c in sorted(summary["counts_by_publication"].items()):
        regs = ", ".join(sorted(c["regional_editions"])[:5]) + ("..." if len(c["regional_editions"]) > 5 else "")
        lines.append(
            f"| `{pub}` | `{c['language']}` | {'Yes' if c['is_primary_4pub_target'] else 'No'} | "
            f"{c['file_count']} | {c['pdf_count']} | {c['readable_pdf_count']} | "
            f"{c['uninspected_pdf_count']} | {c['total_pages']} | {regs or '—'} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build/update persistent SQLite Newspaper Dataset Catalog.")
    parser.add_argument("--dataset-root", type=Path, help="Authoritative read-only Windows dataset path.")
    parser.add_argument("--catalog-dir", type=Path, help="External output catalog directory (outside Git).")
    parser.add_argument(
        "--mode",
        choices=INVENTORY_MODES,
        default="discovery",
        help="Operational mode: 'discovery' (default, stat-only), 'selective', or 'full' (explicit).",
    )
    parser.add_argument("--doc-id", action="append", default=[], help="Target doc_id for selective mode.")
    parser.add_argument("--publication", action="append", default=[], help="Target publication code for selective mode.")
    parser.add_argument("--candidate-list", type=Path, help="CSV or line list of doc_ids/relative_paths for selective mode.")
    parser.add_argument("--full-refresh", action="store_true", help="Re-inspect matching PDFs even if cached size/mtime matches.")
    parser.add_argument("--hash-doc-id", action="append", default=[], help="Compute SHA-256 only for specific doc_id(s).")
    args = parser.parse_args(argv)

    root = resolve_dataset_root(args.dataset_root)
    cat_dir = args.catalog_dir.resolve() if args.catalog_dir else get_default_catalog_dir()
    cand_doc_ids: List[str] = list(args.doc_id)
    cand_relpaths: List[str] = []
    if args.candidate_list is not None:
        d_ids, r_paths = load_candidate_targets_file(args.candidate_list)
        cand_doc_ids.extend(sorted(d_ids))
        cand_relpaths.extend(sorted(r_paths))

    summary = run_inventory(
        root,
        cat_dir,
        mode=args.mode,
        full_refresh=args.full_refresh,
        inspect_doc_ids=cand_doc_ids,
        inspect_publications=args.publication,
        inspect_relpaths=cand_relpaths,
        hash_doc_ids=args.hash_doc_id,
    )
    print(json.dumps({"mode": summary["mode"], "sqlite_path": summary["sqlite_path"], "totals": summary["totals"], "pass1": summary["pass1"], "pass2": summary["pass2"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
