"""Tests for the Phase 4C.5 offline transcription & two-pass review workbench."""

from __future__ import annotations

import csv
import json
import os
import threading
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict

import pytest
from PIL import Image

from newspaper_ocr.evaluation.gt_workflow import (
    ALLOWED_VERIFICATION_STATUSES,
    GroundTruthWorkflowStore,
    WorkflowValidationError,
)
from newspaper_ocr.evaluation.manifest import compute_file_sha256
from newspaper_ocr.tools.gt_workbench import create_workbench_server

LIVE_PILOT_DIR = (
    Path(os.environ.get("EUREKA_DATASET_CATALOG_DIR") or (Path(os.environ.get("LOCALAPPDATA", "")) / "EUREKA_DATASET_CATALOG"))
    / "benchmark_pilot"
)


def _create_pilot_fixture(root: Path) -> Path:
    pilot = root / "benchmark_pilot"
    pages_dir = pilot / "assets" / "pages"
    crops_dir = pilot / "assets" / "passage_crops"
    gt_ref_dir = pilot / "ground_truth_references"
    gt_tpl_dir = pilot / "ground_truth_templates"
    for d in (pages_dir, crops_dir, gt_ref_dir, gt_tpl_dir):
        d.mkdir(parents=True, exist_ok=True)

    page_path = pages_dir / "lokmat_marathi__2026-12-13__p001_300dpi.png"
    Image.new("RGB", (200, 200), (255, 255, 255)).save(page_path)
    page_sha = compute_file_sha256(page_path)

    passages = []
    specs = [
        ("lokmat_20261213_p001_pass01", (10, 10, 90, 60), (240, 240, 240)),
        ("lokmat_20261213_p001_pass02", (100, 70, 190, 140), (235, 235, 235)),
    ]
    for pid, box, color in specs:
        crop_path = crops_dir / f"{pid}_300dpi.png"
        x0, y0, x1, y1 = box
        Image.new("RGB", (x1 - x0, y1 - y0), color).save(crop_path)
        crop_sha = compute_file_sha256(crop_path)

        entry = {
            "schema_version": "4c5-passage-gt-v1",
            "passage_id": pid,
            "sample_id": "lokmat_20261213_p001",
            "publication": "lokmat_marathi",
            "document_id": "6da289f4-5456-5956-9625-a30ef2fe4960",
            "edition_date": "2026-12-13",
            "regional_edition": "Mumbai_City",
            "pdf_page_number": 1,
            "printed_page_number": "1",
            "passage_type": "continuous_body_news",
            "description": f"Synthetic fixture crop {pid}",
            "source_image_path": str(page_path),
            "source_image_sha256": page_sha,
            "crop_image_path": str(crop_path),
            "crop_image_sha256": crop_sha,
            "crop_box_px_300dpi": list(box),
            "crop_box_norm": [0.1, 0.1, 0.5, 0.5],
            "crop_width_px": x1 - x0,
            "crop_height_px": y1 - y0,
            "dpi": 300,
            "color_mode": "RGB",
            "preprocessing": "none",
            "identical_input_policy": "Exact unenhanced 300 DPI RGB crop.",
            "verification_status": "PENDING_TRANSCRIPTION",
            "allowed_statuses": list(ALLOWED_VERIFICATION_STATUSES),
            "transcriber_id": None,
            "transcribed_at": None,
            "reviewer_id": None,
            "reviewed_at": None,
            "review_notes": None,
            "raw_transcription": "",
            "normalized_scoring_text": "",
            "scoring_normalization_policy": {"unicode_form": "NFC", "collapse_whitespace": True, "strip_zero_width": True},
        }
        (gt_ref_dir / f"{pid}.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
        passages.append(entry)

    tpl = {
        "schema_version": "4c4-gt-template-v1",
        "sample_id": "lokmat_20261213_p001",
        "ground_truth_status": "PENDING_TRANSCRIPTION",
        "passages": [
            {
                "passage_id": p["passage_id"],
                "verification_status": "PENDING_TRANSCRIPTION",
                "raw_transcription": "",
                "normalized_scoring_text": "",
            }
            for p in passages
        ],
    }
    (gt_tpl_dir / "lokmat_20261213_p001.json").write_text(json.dumps(tpl, indent=2), encoding="utf-8")

    manifest_passages = [dict(p, entry_path=str(gt_ref_dir / f"{p['passage_id']}.json")) for p in passages]
    (gt_ref_dir / "passage_crop_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "4c5-passages-manifest-v1",
                "total_passages": len(passages),
                "verified_count": 0,
                "status": "BLOCKED",
                "passages": manifest_passages,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (pilot / "benchmark_input_manifest.json").write_text(
        json.dumps(
            {
                "samples": [{"sample_id": "lokmat_20261213_p001", "ground_truth_status": "PENDING_TRANSCRIPTION"}],
                "phase4c5_passage_ground_truth": {"status": "BLOCKED", "total_passages": len(passages), "verified_passages": 0},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    GroundTruthWorkflowStore(pilot).export_all()
    return pilot


_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(url: str, payload: Dict[str, Any] | None = None) -> tuple[int, Dict[str, Any]]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json"},
    )
    try:
        with _DIRECT_OPENER.open(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_save_reload_and_unicode_preservation(tmp_path: Path) -> None:
    pilot = _create_pilot_fixture(tmp_path)
    store = GroundTruthWorkflowStore(pilot)
    pid = "lokmat_20261213_p001_pass01"

    before_sha = compute_file_sha256(store.get_crop_image_path(pid))

    # Mix NFD decomposed characters, ZWJ eyelash-Ra (र्‍), line breaks, multi-spaces, Devanagari & ASCII numerals, and English
    nfd_multiline = unicodedata.normalize("NFD", "मुंबई :\nर्\u200dहस्व   प्रकल्प   १३  डिसेंबर 2026 'DGIPR' अहवाल!")
    saved = store.save_transcription(
        pid,
        raw_transcription=nfd_multiline,
        transcriber_id="transcriber_a",
        submit_for_review=False,
    )

    assert saved["verification_status"] == "TRANSCRIBED"
    assert unicodedata.is_normalized("NFC", saved["raw_transcription"])
    # Raw preserves newlines, multiple spaces, and ZWJ while normalized collapses whitespace and strips zero-width
    assert "\n" in saved["raw_transcription"]
    assert "\u200d" in saved["raw_transcription"]
    assert "   " in saved["raw_transcription"]
    assert "\n" not in saved["normalized_scoring_text"]
    assert "\u200d" not in saved["normalized_scoring_text"]
    assert "१३ डिसेंबर 2026 'DGIPR' अहवाल!" in saved["normalized_scoring_text"]

    # Reload via fresh store instance to confirm durable persistence
    reloaded = GroundTruthWorkflowStore(pilot).get_passage(pid)
    assert reloaded["raw_transcription"] == saved["raw_transcription"]
    assert reloaded["normalized_scoring_text"] == saved["normalized_scoring_text"]
    assert reloaded["transcriber_id"] == "transcriber_a"
    assert reloaded["reviewer_id"] is None

    # Original crop PNG remains byte-identical
    assert compute_file_sha256(store.get_crop_image_path(pid)) == before_sha


def test_status_transitions_role_separation_and_manifest_exports(tmp_path: Path) -> None:
    pilot = _create_pilot_fixture(tmp_path)
    store = GroundTruthWorkflowStore(pilot)
    p1 = "lokmat_20261213_p001_pass01"
    p2 = "lokmat_20261213_p001_pass02"

    # Cannot jump directly from PENDING_TRANSCRIPTION to VERIFIED
    with pytest.raises(WorkflowValidationError, match="PENDING_REVIEW"):
        store.review_passage(p1, decision="VERIFIED", reviewer_id="reviewer_b")

    store.save_transcription(p1, raw_transcription="पहिला उतारा.", transcriber_id="transcriber_a", submit_for_review=False)

    # Cannot verify straight from TRANSCRIBED draft without submitting for review
    with pytest.raises(WorkflowValidationError, match="PENDING_REVIEW"):
        store.review_passage(p1, decision="VERIFIED", reviewer_id="reviewer_b")

    # Submit for independent review
    submitted = store.save_transcription(
        p1,
        raw_transcription="पहिला उतारा.",
        transcriber_id="transcriber_a",
        submit_for_review=True,
    )
    assert submitted["verification_status"] == "PENDING_REVIEW"

    # Same human identity (ignoring case/whitespace) cannot review own work
    with pytest.raises(WorkflowValidationError, match="different from transcriber_id"):
        store.review_passage(p1, decision="VERIFIED", reviewer_id="  TRANSCRIBER_A ")

    # Rejection requires review_notes
    with pytest.raises(WorkflowValidationError, match="review_notes"):
        store.review_passage(p1, decision="REJECTED", reviewer_id="reviewer_b", review_notes="   ")

    # Reject with note -> edit -> re-submit -> independent verify
    rejected = store.review_passage(
        p1,
        decision="REJECTED",
        reviewer_id="reviewer_b",
        review_notes="Fix matra on first word",
    )
    assert rejected["verification_status"] == "REJECTED"

    resubmitted = store.save_transcription(
        p1,
        raw_transcription="दुरुस्त पहिला उतारा.",
        transcriber_id="transcriber_a",
        submit_for_review=True,
    )
    assert resubmitted["verification_status"] == "PENDING_REVIEW"
    assert resubmitted["reviewer_id"] is None

    verified = store.review_passage(p1, decision="VERIFIED", reviewer_id="reviewer_b", review_notes="Matches 300 DPI crop.")
    assert verified["verification_status"] == "VERIFIED"

    # Verified passage cannot be silently overwritten without explicit reopen
    with pytest.raises(WorkflowValidationError, match="locked"):
        store.save_transcription(p1, raw_transcription="tamper", transcriber_id="transcriber_a")

    # Partial progress keeps benchmark BLOCKED
    with open(pilot / "ground_truth_references" / "ground_truth_progress.csv", encoding="utf-8") as f:
        csv_rows = {r["passage_id"]: r for r in csv.DictReader(f)}
    assert csv_rows[p1]["verification_status"] == "VERIFIED"
    assert csv_rows[p1]["transcriber_id"] == "transcriber_a"
    assert csv_rows[p1]["reviewer_id"] == "reviewer_b"
    assert csv_rows[p2]["verification_status"] == "PENDING_TRANSCRIPTION"

    input_manifest = json.loads((pilot / "benchmark_input_manifest.json").read_text(encoding="utf-8"))
    assert input_manifest["phase4c5_passage_ground_truth"]["status"] == "BLOCKED"
    assert input_manifest["phase4c5_passage_ground_truth"]["verified_passages"] == 1
    assert input_manifest["samples"][0]["ground_truth_status"] == "IN_PROGRESS"

    # Reopen moves VERIFIED back to PENDING_REVIEW
    reopened = store.reopen_passage(p1, target_status="PENDING_REVIEW", notes="Recheck punctuation")
    assert reopened["verification_status"] == "PENDING_REVIEW"
    assert reopened["reviewer_id"] is None

    # Complete both passages to verify readiness transition only happens at 2/2 VERIFIED
    store.review_passage(p1, decision="VERIFIED", reviewer_id="reviewer_b")
    store.save_transcription(p2, raw_transcription="दुसरा उतारा.", transcriber_id="transcriber_a", submit_for_review=True)
    store.review_passage(p2, decision="VERIFIED", reviewer_id="reviewer_b")

    crop_manifest = json.loads((pilot / "ground_truth_references" / "passage_crop_manifest.json").read_text(encoding="utf-8"))
    assert crop_manifest["verified_count"] == 2
    assert crop_manifest["status"] == "READY_FOR_PASSAGE_BENCHMARK"
    assert crop_manifest["qualitative_full_page_rubric_1_to_5"]["rule"].startswith("Evaluated independently")


def test_offline_http_workbench_end_to_end_and_security_guards(tmp_path: Path) -> None:
    pilot = _create_pilot_fixture(tmp_path)

    with pytest.raises(ValueError, match="loopback only"):
        create_workbench_server(pilot, host="0.0.0.0", port=0)

    server, _store = create_workbench_server(pilot, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"

        with _DIRECT_OPENER.open(f"{base}/", timeout=5) as resp:
            html_body = resp.read().decode("utf-8")
            assert resp.status == 200
            assert "Zero OCR Text Shown" in html_body
            assert "https://" not in html_body  # strictly offline: zero external CDN/API URLs

        status_code, list_payload = _http_json(f"{base}/api/passages")
        assert status_code == 200
        assert len(list_payload["passages"]) == 2
        assert list_payload["summary"]["status"] == "BLOCKED"

        # Binary PNG crop serves directly
        with _DIRECT_OPENER.open(f"{base}/api/image/lokmat_20261213_p001_pass01", timeout=5) as resp:
            png_bytes = resp.read()
            assert resp.status == 200
            assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"

        # Auto-VERIFIED payload rejected by API
        code, err = _http_json(
            f"{base}/api/passages/lokmat_20261213_p001_pass01/save",
            {"raw_transcription": "चाचणी", "transcriber_id": "t1", "verification_status": "VERIFIED"},
        )
        assert code == 400
        assert "prohibited" in err["error"]

        # Valid save -> submit -> review -> export
        code, saved = _http_json(
            f"{base}/api/passages/lokmat_20261213_p001_pass01/save",
            {"raw_transcription": "लोकमत\nअहवाल २०२६", "transcriber_id": "t1", "submit_for_review": True},
        )
        assert code == 200
        assert saved["passage"]["verification_status"] == "PENDING_REVIEW"

        code, rev = _http_json(
            f"{base}/api/passages/lokmat_20261213_p001_pass01/review",
            {"decision": "VERIFIED", "reviewer_id": "r2", "review_notes": "Checked"},
        )
        assert code == 200
        assert rev["passage"]["verification_status"] == "VERIFIED"

        code, exp = _http_json(f"{base}/api/export", {})
        assert code == 200
        assert exp["summary"]["verified_count"] == 1
        assert exp["summary"]["status"] == "BLOCKED"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.skipif(not LIVE_PILOT_DIR.is_dir(), reason="Live EUREKA_DATASET_CATALOG/benchmark_pilot directory not present.")
def test_live_pilot_store_loads_readonly_24_passages() -> None:
    store = GroundTruthWorkflowStore(LIVE_PILOT_DIR)
    passages = store.list_passages()
    summary = store.compute_summary(passages)
    assert len(passages) == 24
    assert summary["total_passages"] == 24
    assert summary["status"] == "BLOCKED"
    for p in passages:
        assert store.get_crop_image_path(p["passage_id"]).is_file()
