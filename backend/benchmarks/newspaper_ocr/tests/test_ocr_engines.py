"""Level 1 & Level 2 tests for BaseOCREngine wrappers (error handling + gated real inference)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from newspaper_ocr.engines.paddle_engine import PaddleOCREngine
from newspaper_ocr.engines.tesseract_engine import TesseractOCREngine

from .conftest import make_synthetic_image


def test_tesseract_missing_image_returns_controlled_failure(tmp_path: Path) -> None:
    engine = TesseractOCREngine()
    res = engine.recognize(tmp_path / "nonexistent.png")
    assert res.success is False
    assert "not found" in (res.error or "").lower()
    assert res.diagnostics.engine_name == "tesseract"


def test_paddle_missing_image_returns_controlled_failure(tmp_path: Path) -> None:
    engine = PaddleOCREngine()
    res = engine.recognize(tmp_path / "nonexistent.png")
    assert res.success is False
    assert "not found" in (res.error or "").lower()
    assert res.diagnostics.engine_name == "paddleocr"


def test_tesseract_reports_unavailable_cleanly_when_binary_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    try:
        import pytesseract
        monkeypatch.setattr(pytesseract.pytesseract, "tesseract_cmd", "")
    except ImportError:
        pass

    engine = TesseractOCREngine()
    avail = engine.check_availability()
    assert avail["available"] is False
    assert avail["reason"]


def test_tesseract_real_inference_when_mar_eng_available(tmp_path: Path) -> None:
    engine = TesseractOCREngine(default_languages=["mar", "eng"])
    avail = engine.check_availability()
    if not avail.get("available"):
        pytest.skip(f"Tesseract mar+eng unavailable in current env: {avail.get('reason')}")

    img_path = make_synthetic_image(
        tmp_path / "tess_probe.png",
        text_lines=["EUREKA 2026 MUMBAI", "MAHARASHTRA TEST 12345"],
        width=900,
        height=240,
    )
    res = engine.recognize(img_path)
    assert res.success is True, f"Tesseract failed: {res.error}"
    assert "EUREKA" in res.normalized_text.upper()
    assert res.diagnostics.runtime_ms > 0


def test_paddle_real_inference_when_installed(tmp_path: Path) -> None:
    """Opt-in live PaddleOCR model-download + inference check.

    Requires external HuggingFace/PaddleX model host access (or pre-cached models).
    Run deliberately with:
        $env:EUREKA_RUN_LIVE_OCR_TESTS="1"; & "$env:LOCALAPPDATA\\eureka-ocr-bench\\venv311\\Scripts\\pytest.exe" backend/benchmarks/newspaper_ocr/tests/test_ocr_engines.py -k paddle_real -v
    """
    if os.environ.get("EUREKA_RUN_LIVE_OCR_TESTS") != "1":
        pytest.skip("Opt-in live external model download test skipped (set EUREKA_RUN_LIVE_OCR_TESTS=1 to run).")

    engine = PaddleOCREngine(lang="mr", ocr_version="PP-OCRv5")
    avail = engine.check_availability()
    if not avail.get("available"):
        pytest.skip(f"PaddleOCR unavailable in current env: {avail.get('reason')}")

    img_path = make_synthetic_image(
        tmp_path / "paddle_probe.png",
        text_lines=["EUREKA 2026 MUMBAI", "MAHARASHTRA TEST 12345"],
        width=900,
        height=240,
    )
    res = engine.recognize(img_path)
    assert res.success is True, f"Live PaddleOCR inference/download failed: {res.error}"
    assert res.diagnostics.runtime_ms > 0
    assert res.normalized_text.strip() != ""
