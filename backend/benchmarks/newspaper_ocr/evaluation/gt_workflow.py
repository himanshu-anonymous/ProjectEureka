"""Offline Phase 4C.5 human transcription & two-pass review workflow store.

Strict ground-truth integrity rules enforced here:
- Zero OCR integration: never imports OCR engines or exposes OCR-generated text.
- Read-only source assets: never alters source PDFs, canonical 300 DPI pages, or passage crops.
- Unicode fidelity: preserves NFC raw transcription separately from collapsed evaluation text.
- Role separation: prevents automatic transition to VERIFIED and requires distinct transcriber_id
  vs reviewer_id before independent verification or rejection.
- Recomputes and exports ground_truth_progress.csv, passage_crop_manifest.json,
  benchmark_input_manifest.json, and linked ground_truth_templates/*.json deterministically.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .normalization import NormalizationRuleSet, normalize_for_evaluation, normalize_nfc

ALLOWED_VERIFICATION_STATUSES: tuple[str, ...] = (
    "PENDING_TRANSCRIPTION",
    "TRANSCRIBED",
    "PENDING_REVIEW",
    "VERIFIED",
    "REJECTED",
)

PROGRESS_CSV_FIELDS: tuple[str, ...] = (
    "passage_id",
    "sample_id",
    "publication",
    "document_id",
    "pdf_page_number",
    "printed_page_number",
    "passage_type",
    "crop_box_px_300dpi",
    "crop_width_px",
    "crop_height_px",
    "crop_sha256",
    "crop_image_path",
    "entry_json_path",
    "verification_status",
    "transcriber_id",
    "reviewer_id",
    "raw_char_count",
    "normalized_char_count",
)

EVAL_RULES = NormalizationRuleSet(
    unicode_form="NFC",
    collapse_whitespace=True,
    strip_zero_width=True,
    normalize_punctuation_spacing=False,
)


class WorkflowValidationError(ValueError):
    """Raised when a workflow save, identity check, or status transition violates rules."""


class WorkflowNotFoundError(LookupError):
    """Raised when a requested passage ID or crop asset is not found."""


def get_default_pilot_dir() -> Path:
    """Resolve the default external benchmark_pilot directory outside Git."""
    catalog_root = os.environ.get("EUREKA_DATASET_CATALOG_DIR")
    if catalog_root:
        base = Path(catalog_root)
    else:
        local_app = os.environ.get("LOCALAPPDATA")
        base = Path(local_app) / "EUREKA_DATASET_CATALOG" if local_app else Path.home() / "EUREKA_DATASET_CATALOG"
    return base / "benchmark_pilot"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.stem}_", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    _atomic_write_text(target, json.dumps(payload, indent=2, ensure_ascii=False))


def _format_crop_box(entry: Dict[str, Any]) -> str:
    raw = entry.get("crop_box_px_300dpi")
    if isinstance(raw, list):
        return json.dumps(raw)
    return str(raw or "")


class GroundTruthWorkflowStore:
    """Thread-safe JSON-backed repository for Phase 4C.5 human transcription and review."""

    def __init__(self, pilot_dir: Path | str | None = None) -> None:
        self.pilot_dir = Path(pilot_dir) if pilot_dir is not None else get_default_pilot_dir()
        self.gt_ref_dir = self.pilot_dir / "ground_truth_references"
        self.gt_templates_dir = self.pilot_dir / "ground_truth_templates"
        self.crop_manifest_path = self.gt_ref_dir / "passage_crop_manifest.json"
        self.progress_csv_path = self.gt_ref_dir / "ground_truth_progress.csv"
        self.input_manifest_path = self.pilot_dir / "benchmark_input_manifest.json"
        self._lock = threading.RLock()

        if not self.gt_ref_dir.is_dir():
            raise FileNotFoundError(f"ground_truth_references directory not found: {self.gt_ref_dir}")

    def _discover_entry_paths(self) -> List[Path]:
        if self.crop_manifest_path.is_file():
            manifest = json.loads(self.crop_manifest_path.read_text(encoding="utf-8"))
            ordered: List[Path] = []
            seen: set[Path] = set()
            for item in manifest.get("passages", []):
                pid = str(item.get("passage_id") or "")
                candidate = self.gt_ref_dir / f"{pid}.json"
                if not candidate.is_file() and item.get("entry_path"):
                    candidate = Path(str(item["entry_path"]))
                if candidate.is_file():
                    resolved = candidate.resolve()
                    if resolved not in seen:
                        ordered.append(candidate)
                        seen.add(resolved)
            for extra in sorted(self.gt_ref_dir.glob("*.json")):
                if extra.name == "passage_crop_manifest.json":
                    continue
                if extra.resolve() not in seen:
                    ordered.append(extra)
                    seen.add(extra.resolve())
            return ordered

        return sorted(p for p in self.gt_ref_dir.glob("*.json") if p.name != "passage_crop_manifest.json")

    def _entry_path(self, passage_id: str) -> Path:
        if not passage_id or any(ch in passage_id for ch in ("/", "\\", "..")):
            raise WorkflowValidationError(f"Invalid passage_id: {passage_id!r}")
        path = self.gt_ref_dir / f"{passage_id}.json"
        if not path.is_file():
            raise WorkflowNotFoundError(f"Passage template not found: {passage_id}")
        return path

    def _read_entry(self, path: Path) -> Dict[str, Any]:
        data = json.loads(path.read_text(encoding="utf-8"))
        status = data.get("verification_status", "PENDING_TRANSCRIPTION")
        if status not in ALLOWED_VERIFICATION_STATUSES:
            raise WorkflowValidationError(f"Invalid verification_status {status!r} in {path.name}")
        return data

    def list_passages(self) -> List[Dict[str, Any]]:
        """Load all passage JSON templates in canonical manifest order."""
        with self._lock:
            return [self._read_entry(p) for p in self._discover_entry_paths()]

    def get_passage(self, passage_id: str) -> Dict[str, Any]:
        """Load a single passage JSON template by passage_id."""
        with self._lock:
            return self._read_entry(self._entry_path(passage_id))

    def get_crop_image_path(self, passage_id: str) -> Path:
        """Resolve and validate the unenhanced 300 DPI crop PNG path (read-only)."""
        entry = self.get_passage(passage_id)
        crop_path = Path(str(entry["crop_image_path"]))
        if not crop_path.is_file():
            # Fallback relative to pilot_dir if directory was relocated
            rel_candidate = self.pilot_dir / "assets" / "passage_crops" / crop_path.name
            if rel_candidate.is_file():
                return rel_candidate
            raise WorkflowNotFoundError(f"Crop image missing for {passage_id}: {crop_path}")
        return crop_path

    def compute_summary(self, entries: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Compute status counts and aggregate readiness (BLOCKED until 100% VERIFIED)."""
        with self._lock:
            rows = list(entries) if entries is not None else self.list_passages()
            counts = {status: 0 for status in ALLOWED_VERIFICATION_STATUSES}
            for row in rows:
                st = str(row.get("verification_status") or "PENDING_TRANSCRIPTION")
                counts[st] = counts.get(st, 0) + 1
            total = len(rows)
            verified = counts["VERIFIED"]
            readiness_status = "READY_FOR_PASSAGE_BENCHMARK" if total > 0 and verified == total else "BLOCKED"
            return {
                "total_passages": total,
                "verified_count": verified,
                "status": readiness_status,
                "status_counts": counts,
                "full_page_cer_wer_status": "BLOCKED_PENDING_FULL_PAGE_HUMAN_TRANSCRIPTION",
            }

    def save_transcription(
        self,
        passage_id: str,
        *,
        raw_transcription: str,
        transcriber_id: str,
        submit_for_review: bool = False,
    ) -> Dict[str, Any]:
        """Save transcriber draft (TRANSCRIBED) or submit for review (PENDING_REVIEW).

        Never automatically sets VERIFIED. Preserves raw NFC transcription separately from
        normalized_scoring_text.
        """
        with self._lock:
            path = self._entry_path(passage_id)
            entry = self._read_entry(path)
            current_status = entry["verification_status"]

            if current_status == "VERIFIED":
                raise WorkflowValidationError(
                    "Verified passages are locked. Reopen the passage explicitly before editing raw transcription."
                )
            if not isinstance(raw_transcription, str):
                raise WorkflowValidationError("raw_transcription must be a string.")

            raw_nfc = normalize_nfc(raw_transcription)
            norm_eval = normalize_for_evaluation(raw_nfc, rules=EVAL_RULES)
            clean_transcriber = (transcriber_id or "").strip()

            if submit_for_review:
                if not clean_transcriber:
                    raise WorkflowValidationError("transcriber_id is required to submit for independent review.")
                if not norm_eval:
                    raise WorkflowValidationError("Cannot submit an empty transcription for independent review.")
                new_status = "PENDING_REVIEW"
                entry["transcriber_id"] = clean_transcriber
                entry["transcribed_at"] = _utc_now_iso()
                # Clear previous review decision so fresh independent review is mandatory.
                entry["reviewer_id"] = None
                entry["reviewed_at"] = None
            else:
                if not norm_eval:
                    new_status = "PENDING_TRANSCRIPTION"
                    raw_nfc = ""
                    entry["transcriber_id"] = clean_transcriber or None
                    entry["transcribed_at"] = None
                    entry["reviewer_id"] = None
                    entry["reviewed_at"] = None
                else:
                    if not clean_transcriber:
                        raise WorkflowValidationError("transcriber_id is required when saving non-empty transcription.")
                    new_status = "TRANSCRIBED"
                    entry["transcriber_id"] = clean_transcriber
                    entry["transcribed_at"] = _utc_now_iso()
                    entry["reviewer_id"] = None
                    entry["reviewed_at"] = None

            entry["raw_transcription"] = raw_nfc
            entry["normalized_scoring_text"] = norm_eval
            entry["verification_status"] = new_status

            _atomic_write_json(path, entry)
            self.export_all()
            return entry

    def review_passage(
        self,
        passage_id: str,
        *,
        decision: str,
        reviewer_id: str,
        review_notes: str = "",
    ) -> Dict[str, Any]:
        """Independent reviewer decision: VERIFIED or REJECTED from PENDING_REVIEW only."""
        with self._lock:
            if decision not in {"VERIFIED", "REJECTED"}:
                raise WorkflowValidationError(
                    f"Independent review decision must be 'VERIFIED' or 'REJECTED', got {decision!r}."
                )

            path = self._entry_path(passage_id)
            entry = self._read_entry(path)
            current_status = entry["verification_status"]
            if current_status != "PENDING_REVIEW":
                raise WorkflowValidationError(
                    f"Cannot transition from {current_status} to {decision}; passage must first be in PENDING_REVIEW "
                    "(automatic transition to VERIFIED is prohibited)."
                )

            transcriber = (entry.get("transcriber_id") or "").strip()
            clean_reviewer = (reviewer_id or "").strip()
            clean_notes = normalize_nfc(review_notes or "").strip()

            if not transcriber:
                raise WorkflowValidationError("Passage has no transcriber_id recorded.")
            if not normalize_for_evaluation(entry.get("raw_transcription", ""), rules=EVAL_RULES):
                raise WorkflowValidationError("Cannot review a passage with empty transcription.")
            if not clean_reviewer:
                raise WorkflowValidationError("reviewer_id is required for independent review.")
            if clean_reviewer.casefold() == transcriber.casefold():
                raise WorkflowValidationError(
                    "Independent verification failed: reviewer_id must be different from transcriber_id."
                )
            if decision == "REJECTED" and not clean_notes:
                raise WorkflowValidationError("review_notes is required when rejecting a transcription.")

            entry["reviewer_id"] = clean_reviewer
            entry["reviewed_at"] = _utc_now_iso()
            entry["review_notes"] = clean_notes or None
            entry["verification_status"] = decision

            _atomic_write_json(path, entry)
            self.export_all()
            return entry

    def reopen_passage(
        self,
        passage_id: str,
        *,
        target_status: str = "PENDING_REVIEW",
        notes: str = "",
    ) -> Dict[str, Any]:
        """Explicitly reopen a VERIFIED or REJECTED passage for further editing or re-review."""
        with self._lock:
            if target_status not in {"TRANSCRIBED", "PENDING_REVIEW"}:
                raise WorkflowValidationError(
                    f"Reopen target_status must be 'TRANSCRIBED' or 'PENDING_REVIEW', got {target_status!r}."
                )
            path = self._entry_path(passage_id)
            entry = self._read_entry(path)
            current = entry["verification_status"]
            if current not in {"VERIFIED", "REJECTED", "PENDING_REVIEW"}:
                raise WorkflowValidationError(f"Cannot reopen passage currently in {current}.")

            if not normalize_for_evaluation(entry.get("raw_transcription", ""), rules=EVAL_RULES):
                raise WorkflowValidationError("Cannot reopen an empty transcription into review/transcribed state.")

            entry["verification_status"] = target_status
            entry["reviewer_id"] = None
            entry["reviewed_at"] = None
            clean_notes = normalize_nfc(notes or "").strip()
            if clean_notes:
                entry["review_notes"] = clean_notes

            _atomic_write_json(path, entry)
            self.export_all()
            return entry

    def export_all(self) -> Dict[str, Any]:
        """Export ground_truth_progress.csv, passage_crop_manifest.json, benchmark_input_manifest.json,
        and linked ground_truth_templates/*.json safely."""
        with self._lock:
            paths = self._discover_entry_paths()
            entries = [self._read_entry(p) for p in paths]
            summary = self.compute_summary(entries)

            self._export_progress_csv(paths, entries)
            self._export_passage_crop_manifest(paths, entries, summary)
            self._sync_benchmark_input_manifest(entries, summary)
            self._sync_page_templates(paths, entries)
            return summary

    def _export_progress_csv(self, paths: Sequence[Path], entries: Sequence[Dict[str, Any]]) -> None:
        from io import StringIO

        buf = StringIO()
        writer = csv.DictWriter(buf, fieldnames=PROGRESS_CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        for entry_path, entry in zip(paths, entries):
            raw_text = entry.get("raw_transcription") or ""
            norm_text = entry.get("normalized_scoring_text") or ""
            writer.writerow(
                {
                    "passage_id": entry["passage_id"],
                    "sample_id": entry["sample_id"],
                    "publication": entry["publication"],
                    "document_id": entry["document_id"],
                    "pdf_page_number": entry["pdf_page_number"],
                    "printed_page_number": entry["printed_page_number"],
                    "passage_type": entry["passage_type"],
                    "crop_box_px_300dpi": _format_crop_box(entry),
                    "crop_width_px": entry["crop_width_px"],
                    "crop_height_px": entry["crop_height_px"],
                    "crop_sha256": entry["crop_image_sha256"],
                    "crop_image_path": entry["crop_image_path"],
                    "entry_json_path": str(entry_path),
                    "verification_status": entry["verification_status"],
                    "transcriber_id": entry.get("transcriber_id") or "",
                    "reviewer_id": entry.get("reviewer_id") or "",
                    "raw_char_count": len(raw_text),
                    "normalized_char_count": len(norm_text),
                }
            )
        _atomic_write_text(self.progress_csv_path, buf.getvalue())

    def _export_passage_crop_manifest(
        self,
        paths: Sequence[Path],
        entries: Sequence[Dict[str, Any]],
        summary: Dict[str, Any],
    ) -> None:
        existing: Dict[str, Any] = {}
        if self.crop_manifest_path.is_file():
            existing = json.loads(self.crop_manifest_path.read_text(encoding="utf-8"))

        manifest_passages: List[Dict[str, Any]] = []
        for entry_path, entry in zip(paths, entries):
            copied = dict(entry)
            copied["entry_path"] = str(entry_path)
            manifest_passages.append(copied)

        payload: Dict[str, Any] = {
            "schema_version": existing.get("schema_version", "4c5-passages-manifest-v1"),
            "generated_at": _utc_now_iso(),
            "total_passages": summary["total_passages"],
            "verified_count": summary["verified_count"],
            "status": summary["status"],
            "status_counts": summary["status_counts"],
            "scoring_normalization_policy": existing.get(
                "scoring_normalization_policy",
                entries[0].get("scoring_normalization_policy", {}) if entries else {},
            ),
            "qualitative_full_page_rubric_1_to_5": existing.get(
                "qualitative_full_page_rubric_1_to_5",
                {
                    "metrics": [
                        "reading_order",
                        "column_separation",
                        "headline_preservation",
                        "text_completeness",
                        "table_and_mixed_layout_handling",
                    ],
                    "scale": "1 (severe breakdown) to 5 (accurate layout & reading flow across entire broadsheet page)",
                    "rule": "Evaluated independently from passage CER/WER; full-page CER/WER remains blocked until complete full-page human transcriptions exist.",
                },
            ),
            "passages": manifest_passages,
        }
        _atomic_write_json(self.crop_manifest_path, payload)

    def _sync_benchmark_input_manifest(
        self,
        entries: Sequence[Dict[str, Any]],
        summary: Dict[str, Any],
    ) -> None:
        if not self.input_manifest_path.is_file():
            return

        manifest = json.loads(self.input_manifest_path.read_text(encoding="utf-8"))
        by_sample: Dict[str, List[Dict[str, Any]]] = {}
        for entry in entries:
            by_sample.setdefault(str(entry["sample_id"]), []).append(entry)

        for sample in manifest.get("samples", []):
            sid = str(sample.get("sample_id") or "")
            sample_passages = by_sample.get(sid)
            if not sample_passages:
                continue
            statuses = [str(p["verification_status"]) for p in sample_passages]
            if all(st == "VERIFIED" for st in statuses):
                sample["ground_truth_status"] = "PASSAGES_VERIFIED"
            elif all(st == "PENDING_TRANSCRIPTION" for st in statuses):
                sample["ground_truth_status"] = "PENDING_TRANSCRIPTION"
            else:
                sample["ground_truth_status"] = "IN_PROGRESS"

        p4c5 = dict(manifest.get("phase4c5_passage_ground_truth") or {})
        pending_count = summary["status_counts"].get("PENDING_TRANSCRIPTION", 0)
        p4c5["status"] = summary["status"]
        p4c5["total_passages"] = summary["total_passages"]
        p4c5["verified_passages"] = summary["verified_count"]
        p4c5["pending_transcription_count"] = pending_count
        p4c5["status_counts"] = summary["status_counts"]
        p4c5["passage_crop_manifest_path"] = str(self.crop_manifest_path)
        p4c5["progress_csv_path"] = str(self.progress_csv_path)
        if summary["status"] == "READY_FOR_PASSAGE_BENCHMARK":
            p4c5["reason"] = (
                f"All {summary['verified_count']}/{summary['total_passages']} passage references independently VERIFIED."
            )
        else:
            p4c5["reason"] = (
                f"{summary['total_passages']} passage regions and crop inputs prepared; "
                f"{summary['verified_count']}/{summary['total_passages']} independently verified "
                f"({pending_count} pending transcription)."
            )
        manifest["phase4c5_passage_ground_truth"] = p4c5
        _atomic_write_json(self.input_manifest_path, manifest)

    def _sync_page_templates(self, paths: Sequence[Path], entries: Sequence[Dict[str, Any]]) -> None:
        if not self.gt_templates_dir.is_dir():
            return

        by_sample: Dict[str, List[tuple[Path, Dict[str, Any]]]] = {}
        for entry_path, entry in zip(paths, entries):
            by_sample.setdefault(str(entry["sample_id"]), []).append((entry_path, entry))

        for sample_id, items in by_sample.items():
            tpl_path = self.gt_templates_dir / f"{sample_id}.json"
            if not tpl_path.is_file():
                continue
            tpl = json.loads(tpl_path.read_text(encoding="utf-8"))
            entry_map = {e["passage_id"]: (p, e) for p, e in items}
            for tpl_passage in tpl.get("passages", []):
                pid = str(tpl_passage.get("passage_id") or "")
                if pid in entry_map:
                    entry_path, entry = entry_map[pid]
                    tpl_passage["verification_status"] = entry["verification_status"]
                    tpl_passage["entry_json_path"] = str(entry_path)
                    tpl_passage["raw_transcription"] = entry.get("raw_transcription", "")
                    tpl_passage["normalized_scoring_text"] = entry.get("normalized_scoring_text", "")
            statuses = [e["verification_status"] for _, e in items]
            if all(st == "VERIFIED" for st in statuses):
                tpl["ground_truth_status"] = "PASSAGES_VERIFIED"
            elif all(st == "PENDING_TRANSCRIPTION" for st in statuses):
                tpl["ground_truth_status"] = "PENDING_TRANSCRIPTION"
            else:
                tpl["ground_truth_status"] = "IN_PROGRESS"
            _atomic_write_json(tpl_path, tpl)
