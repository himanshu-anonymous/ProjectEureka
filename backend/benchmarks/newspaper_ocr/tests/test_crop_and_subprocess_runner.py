"""Level 1 tests for Stage B region crop extraction and subprocess OCR isolation."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from newspaper_ocr.preprocessing.crops import CropRegionSpec, extract_region_crop
from newspaper_ocr.scripts.subprocess_ocr import run_ocr_in_subprocess

from .conftest import make_synthetic_image


def test_extract_region_crop_preserves_original_and_generates_200dpi_copy(tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    src = make_synthetic_image(tmp_path / "page_300dpi.png", width=1600, height=2200)
    orig_bytes = src.read_bytes()

    spec = CropRegionSpec(
        region_id="r1_test",
        page_number=2,
        x=100,
        y=200,
        width=1200,
        height=1500,
        source_dpi=300,
        description="Synthetic crop region",
    )

    with pytest.raises(ValueError, match="Refusing to overwrite original"):
        extract_region_crop(src, src, spec)

    with pytest.raises(ValueError, match="exceeds source image size"):
        bad = CropRegionSpec("bad", 2, 1000, 1000, 1000, 1500)
        extract_region_crop(src, tmp_path / "bad.png", bad)

    c300 = extract_region_crop(src, tmp_path / "crop_300.png", spec)
    assert c300.actual_dpi == 300
    assert c300.width_px == 1200
    assert c300.height_px == 1500
    assert len(c300.sha256) == 64

    c200 = extract_region_crop(src, tmp_path / "crop_200.png", spec, target_dpi=200)
    assert c200.actual_dpi == 200
    assert c200.width_px == 800
    assert c200.height_px == 1000
    assert src.read_bytes() == orig_bytes


def test_subprocess_runner_isolates_missing_image_failure_and_logs(tmp_path: Path) -> None:
    rec = run_ocr_in_subprocess(
        task_id="iso_missing_img",
        python_executable=sys.executable,
        engine_name="tesseract",
        image_path=tmp_path / "does_not_exist.png",
        output_dir=tmp_path / "out",
        timeout_sec=30,
        engine_config={"languages": ["mar", "eng"], "psm": 3, "oem": 3},
    )
    assert rec.success is False
    assert rec.timed_out is False
    assert rec.return_code == 1
    assert "not found" in (rec.error or "").lower()
    assert Path(rec.log_path).is_file()
    assert Path(rec.result_json_path).is_file()


def test_subprocess_runner_enforces_timeout_and_survives_child_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Timeout test using a child sleep script via _terminate_process_tree
    sleep_code = "import time; time.sleep(10)"
    proc = subprocess.Popen([sys.executable, "-c", sleep_code])
    with pytest.raises(subprocess.TimeoutExpired):
        proc.communicate(timeout=0.2)
    from newspaper_ocr.scripts.subprocess_ocr import _terminate_process_tree
    _terminate_process_tree(proc)
    proc.wait(timeout=5)

    # 2. Simulated child crash (non-zero return code without JSON output) must not crash controller
    crash_script = tmp_path / "crash_helper.py"
    crash_script.write_text("import sys; sys.stderr.write('simulated native abort\\n'); sys.exit(139)", encoding="utf-8")

    # Temporarily wrap Popen so worker invokes the simulated crash helper
    orig_popen = subprocess.Popen

    def _mock_popen(_cmd, **kwargs):
        return orig_popen([sys.executable, str(crash_script)], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", _mock_popen)
    rec = run_ocr_in_subprocess(
        task_id="iso_crash_probe",
        python_executable=sys.executable,
        engine_name="paddleocr",
        image_path=tmp_path / "dummy.png",
        output_dir=tmp_path / "out_crash",
        timeout_sec=15,
        engine_config={"cpu_threads": 2, "enable_mkldnn": False},
    )
    assert rec.success is False
    assert rec.timed_out is False
    assert rec.return_code == 139
    assert "exited abnormally" in (rec.error or "")
    assert "simulated native abort" in Path(rec.log_path).read_text(encoding="utf-8")
