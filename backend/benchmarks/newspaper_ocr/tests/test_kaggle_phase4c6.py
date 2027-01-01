"""Phase 4C.6 automated local tests covering every Kaggle notebook cell, guard, and export contract.

Uses mocked Paddle/PaddleOCR and temporary simulated /kaggle directories to prove
code correctness locally without falsely claiming live Kaggle GPU execution.
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import os
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from newspaper_ocr.tools.build_kaggle_upload_package import build_kaggle_upload_package

# Reuse 24-crop builder from test_kaggle_package_4c5
from .test_kaggle_package_4c5 import NOTEBOOK_PATH, _make_24_crop_fixture


def _load_notebook_cells() -> dict[str, str]:
    nb = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for cell in nb["cells"]:
        if cell["cell_type"] == "code":
            cid = cell.get("metadata", {}).get("eureka_cell_id")
            src = "".join(cell["source"])
            ast.parse(src, filename=f"{NOTEBOOK_PATH.name}#{cid}")
            out[str(cid)] = src
    return out


def _build_fake_paddle_and_smi(monkeypatch: pytest.MonkeyPatch, *, cuda_compiled: bool = True, device_count: int = 2):
    """Install fake paddle module + subprocess nvidia-smi responder for offline cell tests."""
    sync_calls: list[int] = []
    reset_calls: list[int] = []
    active_dev = ["gpu:0" if cuda_compiled else "cpu"]

    class _FakeTensor:
        def __init__(self, arr, place):
            self._arr = np.array(arr, dtype=np.float32)
            self.place = place

        def numpy(self):
            return self._arr

    fake_cuda_ns = SimpleNamespace(
        device_count=lambda: device_count if cuda_compiled else 0,
        synchronize=lambda idx=0: sync_calls.append(idx),
        reset_max_memory_stats=lambda idx=0: reset_calls.append(idx),
        memory_allocated=lambda idx=0: 128 * 1024 * 1024,
        max_memory_allocated=lambda idx=0: 256 * 1024 * 1024,
        max_memory_reserved=lambda idx=0: 320 * 1024 * 1024,
    )
    fake_device_ns = SimpleNamespace(
        cuda=fake_cuda_ns,
        set_device=lambda dev: active_dev.__setitem__(0, dev),
    )
    fake_paddle = types.ModuleType("paddle")
    fake_paddle.__spec__ = importlib.machinery.ModuleSpec("paddle", loader=None)
    fake_paddle.__version__ = "3.3.1"
    fake_paddle.is_compiled_with_cuda = lambda: cuda_compiled
    fake_paddle.CUDAPlace = lambda idx=0: f"Place(gpu:{idx})"
    fake_paddle.device = fake_device_ns
    fake_paddle.set_device = fake_device_ns.set_device
    fake_paddle.get_device = lambda: active_dev[0]
    fake_paddle.to_tensor = lambda data, dtype="float32", place=None: _FakeTensor(data, place or "Place(gpu:0)")
    fake_paddle.matmul = lambda a, b: _FakeTensor(np.matmul(a._arr, b._arr), a.place)

    monkeypatch.setitem(sys.modules, "paddle", fake_paddle)

    import subprocess

    orig_run = subprocess.run

    def _mock_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "nvidia-smi":
            return SimpleNamespace(returncode=0, stdout="412, 14948, 37, 14\n", stderr="")
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _mock_run)
    return fake_paddle, sync_calls, reset_calls


def test_dataset_discovery_extracted_nested_missing_incorrect_zip_safety_and_hashes(tmp_path: Path) -> None:
    cells = _load_notebook_cells()
    cell2 = cells["input_discovery_and_hash_check"]
    pilot = _make_24_crop_fixture(tmp_path / "src")
    master_zip = tmp_path / "EUREKA_MARATHI_PILOT.zip"
    build_kaggle_upload_package(pilot, master_zip)

    # 1. Missing dataset (/kaggle/input/datasets exists but empty) -> actionable error & ignores stale working extract
    empty_input = tmp_path / "case_missing"
    (empty_input / "datasets").mkdir(parents=True)
    stale_extract = tmp_path / "stale_extract"
    with zipfile.ZipFile(master_zip, "r") as zf:
        zf.extractall(stale_extract)
    patched_missing = cell2.replace('Path("/kaggle/input")', f"Path({str(empty_input)!r})").replace(
        "INPUT_EXTRACT_DIR", "SIM_EXTRACT_DIR"
    )
    with pytest.raises(FileNotFoundError, match="DATASET NOT ATTACHED"):
        exec(patched_missing, {"os": os, "SIM_EXTRACT_DIR": stale_extract})

    # 2. Incorrect / unrelated dataset attached -> lists mounted files & stops with actionable message
    wrong_input = tmp_path / "case_wrong"
    (wrong_input / "other_dataset").mkdir(parents=True)
    (wrong_input / "other_dataset" / "sample.png").write_bytes(b"not-ours")
    with zipfile.ZipFile(wrong_input / "other_dataset" / "unrelated.zip", "w") as zf:
        zf.writestr("readme.txt", "wrong archive")
    patched_wrong = cell2.replace('Path("/kaggle/input")', f"Path({str(wrong_input)!r})").replace(
        "INPUT_EXTRACT_DIR", "SIM_EXTRACT_DIR"
    )
    with pytest.raises(FileNotFoundError, match="INCORRECT OR INCOMPLETE DATASET ATTACHED"):
        exec(patched_wrong, {"os": os, "SIM_EXTRACT_DIR": tmp_path / "w_ext"})

    # 3. ZIP safety (ZipSlip path traversal blocked)
    bad_input = tmp_path / "case_zipslip"
    bad_input.mkdir()
    with zipfile.ZipFile(bad_input / "evil.zip", "w") as zf:
        zf.writestr("../../outside_escape.txt", "pwned")
    patched_zipslip = cell2.replace('Path("/kaggle/input")', f"Path({str(bad_input)!r})").replace(
        "INPUT_EXTRACT_DIR", "SIM_EXTRACT_DIR"
    )
    with pytest.raises(RuntimeError, match="ZipSlip"):
        exec(patched_zipslip, {"os": os, "SIM_EXTRACT_DIR": tmp_path / "z_ext"})

    # 4. Attached extracted dataset under deeply nested Kaggle folder + unrelated dataset side-by-side
    extracted_input = tmp_path / "case_extracted"
    nested_root = extracted_input / "datasets" / "owner_slug" / "eureka_marathi_pilot" / "bundle"
    with zipfile.ZipFile(master_zip, "r") as zf:
        zf.extractall(nested_root)
    (extracted_input / "other_noise").mkdir(parents=True)
    (extracted_input / "other_noise" / "distractor.png").write_bytes(b"png-noise")
    patched_extracted = cell2.replace('Path("/kaggle/input")', f"Path({str(extracted_input)!r})").replace(
        "INPUT_EXTRACT_DIR", "SIM_EXTRACT_DIR"
    )
    ns_ext: dict = {"os": os, "SIM_EXTRACT_DIR": tmp_path / "unused_ext"}
    exec(patched_extracted, ns_ext)
    assert len(ns_ext["RESOLVED_PASSAGES"]) == 24
    assert Path(ns_ext["DATASET_BASE_DIR"]).resolve() == nested_root.resolve()

    # 5. Tamper detection across extracted 24/24 PNG hashes
    tampered_png = Path(ns_ext["RESOLVED_PASSAGES"][0]["resolved_png_path"])
    tampered_png.write_bytes(b"tampered-bytes")
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        exec(patched_extracted, {"os": os, "SIM_EXTRACT_DIR": tmp_path / "unused_ext"})


def test_paddle_gpu_install_skip_conflicts_and_failure_handling(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cells = _load_notebook_cells()
    cell4 = cells["install_and_verify_gpu"]
    import importlib.metadata as ilmd
    import subprocess
    import urllib.request

    # Case A: Non-CUDA paddle runtime must halt cleanly without CPU fallback
    _build_fake_paddle_and_smi(monkeypatch, cuda_compiled=False, device_count=0)
    monkeypatch.setattr(ilmd, "version", lambda name: (_ for _ in ()).throw(ilmd.PackageNotFoundError(name)))
    with pytest.raises(RuntimeError, match="not compiled with CUDA"):
        exec(cell4, {"env_report": {}, "RESULTS_DIR": tmp_path})

    # Case B: Conflicting paddlepaddle (CPU) + paddlepaddle-gpu packages rejected cleanly
    def _conflict_version(name: str) -> str:
        if name in {"paddlepaddle", "paddlepaddle-gpu"}:
            return "3.3.1"
        raise ilmd.PackageNotFoundError(name)

    monkeypatch.setattr(ilmd, "version", _conflict_version)
    with pytest.raises(RuntimeError, match="Conflicting Paddle distributions"):
        exec(cell4, {"env_report": {}, "RESULTS_DIR": tmp_path})

    # Case C: Fresh environment -> wheel found on official index, pip fails -> logs last_install_failure & aborts cleanly
    monkeypatch.delitem(sys.modules, "paddle", raising=False)
    monkeypatch.setattr(ilmd, "version", lambda name: (_ for _ in ()).throw(ilmd.PackageNotFoundError(name)))
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'<a href="paddlepaddle_gpu-3.3.1-cp313-cp313-linux_x86_64.whl">whl</a>'

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=15: _FakeResp())
    orig_run = subprocess.run

    def _failing_pip(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and "-m" in cmd and "pip" in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="ERROR: wheel download failed")
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _failing_pip)
    env_fail = {"detected_cuda_versions": ["13.0"], "preinstalled_torch_cuda": "13.0"}
    with pytest.raises(RuntimeError, match="Paddle GPU installation failure during paddlepaddle-gpu"):
        exec(cell4, {"env_report": env_fail, "RESULTS_DIR": tmp_path})
    assert env_fail["last_install_failure"]["returncode"] == 1
    assert (tmp_path / "gpu_environment_report.json").is_file()

    # Case D: Already installed CUDA paddlepaddle-gpu==3.3.1 + paddleocr==3.4.1 -> skips pip & verifies GPU 0 sync
    fake_paddle, sync_calls, _ = _build_fake_paddle_and_smi(monkeypatch, cuda_compiled=True, device_count=2)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: fake_paddle.__spec__ if name == "paddle" else None)

    def _installed_versions(name: str) -> str:
        if name == "paddlepaddle-gpu":
            return "3.3.1"
        if name == "paddleocr":
            return "3.4.1"
        raise ilmd.PackageNotFoundError(name)

    monkeypatch.setattr(ilmd, "version", _installed_versions)
    pip_calls: list = []

    def _track_pip(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and "pip" in cmd:
            pip_calls.append(cmd)
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _track_pip)
    env_ok: dict = {}
    exec(cell4, {"env_report": env_ok, "RESULTS_DIR": tmp_path})
    assert pip_calls == []
    assert env_ok["gpu_sync_verified"] is True
    assert sync_calls == [0]


def test_end_to_end_stage1_manual_gate_resume_failure_and_export(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cells = _load_notebook_cells()
    fake_paddle, sync_calls, reset_calls = _build_fake_paddle_and_smi(monkeypatch, cuda_compiled=True, device_count=2)

    # Prepare clean 24-crop simulated Kaggle dataset
    pilot = _make_24_crop_fixture(tmp_path / "src")
    sim_input = tmp_path / "sim_input" / "datasets" / "eureka" / "pilot"
    sim_input.mkdir(parents=True)
    zip_path = sim_input / "EUREKA_MARATHI_PILOT.zip"
    build_kaggle_upload_package(pilot, zip_path)

    results_dir = tmp_path / "eureka_results"
    (results_dir / "per_passage").mkdir(parents=True)
    (results_dir / "raw_text").mkdir(parents=True)
    extract_dir = tmp_path / "extract"

    # Run Cell 2 (discovery & hash validation)
    cell2 = cells["input_discovery_and_hash_check"].replace('Path("/kaggle/input")', f"Path({str(tmp_path / 'sim_input')!r})").replace(
        "INPUT_EXTRACT_DIR", "SIM_EXTRACT_DIR"
    )
    ctx: dict = {
        "os": os,
        "RESULTS_DIR": results_dir,
        "SIM_EXTRACT_DIR": extract_dir,
        "BENCHMARK_WALL_T0": 0.0,
        "MODEL_INIT_MS": 125.0,
        "WARMUP_MS": 42.0,
        "DET_MODEL_REQUESTED": "PP-OCRv5_mobile_det",
        "REC_MODEL_REQUESTED": "devanagari_PP-OCRv5_mobile_rec",
        "paddle": fake_paddle,
        "resolved_info": {
            "paddle_version": "3.3.1",
            "paddleocr_version": "3.4.1",
            "resolved_det_model": "PP-OCRv5_mobile_det",
            "resolved_rec_model": "devanagari_PP-OCRv5_mobile_rec",
        },
    }
    exec(cell2, ctx)
    assert len(ctx["RESOLVED_PASSAGES"]) == 24

    # Mock PaddleOCR 3.x engine with numpy arrays + Devanagari text & simulated transient failure on 1 crop
    calls_made: list[str] = []
    fail_once_target = "maharashtra_times_p002_pass01"
    failed_once = {"done": False}

    class _FakeOCRResult:
        def __init__(self, text: str, score: float):
            self._payload = {
                "res": {
                    "rec_texts": [text, "मुंबई २०२६"],
                    "rec_scores": np.array([score, 0.9412], dtype=np.float32),
                    "dt_polys": [np.array([[0, 0], [10, 0], [10, 10], [0, 10]])],
                }
            }

        def json(self):
            return self._payload

    class _FakeOcrEngine:
        def predict(self, img_path_str: str):
            pid = Path(img_path_str).stem.replace("_300dpi", "")
            calls_made.append(pid)
            if pid == fail_once_target and not failed_once["done"]:
                failed_once["done"] = True
                raise RuntimeError("Simulated transient inference failure")
            return [_FakeOCRResult("महाराष्ट्र शासन निर्णय", 0.9625)]

    ctx["ocr_engine"] = _FakeOcrEngine()

    # Load Cell 6 helpers
    exec(cells["inference_helpers_and_checkpoint"], ctx)

    # Verify numpy extraction directly
    lines, scores, raw_struct = ctx["extract_lines_and_scores"](ctx["ocr_engine"].predict("sample_300dpi.png"))
    assert lines == ["महाराष्ट्र शासन निर्णय", "मुंबई २०२६"]
    assert len(scores) == 2 and abs(scores[0] - 0.9625) < 1e-4
    json.dumps(raw_struct)  # must be strictly JSON serializable (numpy arrays converted)
    calls_made.clear()

    # Run Cell 7 -> Stage 1 runs 3 curated crops (1 per pub) and produces stage1_gate_report.json
    exec(cells["stage1_three_crop_gate"], ctx)
    assert len(calls_made) == 3
    stage1_pubs = {r["publication"] for r in ctx["stage1_results"]}
    assert stage1_pubs == {"lokmat_marathi", "loksatta", "maharashtra_times"}
    assert (results_dir / "stage1_gate_report.json").is_file()
    assert (results_dir / "stage1_gate_report.md").is_file()
    assert sync_calls and reset_calls  # GPU synchronization and memory reset exercised

    # Cell 8 MUST block if STAGE1_MANUALLY_APPROVED is still False
    cell8_raw = cells["stage2_remaining_21"]
    with pytest.raises(RuntimeError, match="STAGE 2 BLOCKED"):
        exec(cell8_raw, ctx)

    # Approve Stage 1 manually and run Cell 8 -> 1 crop fails, other 20 succeed; resume fixes the failed one without re-running completed 23
    cell8_approved = cell8_raw.replace("STAGE1_MANUALLY_APPROVED = False", "STAGE1_MANUALLY_APPROVED = True").replace(
        'STAGE1_REVIEWED_BY = ""', 'STAGE1_REVIEWED_BY = "qa_reviewer"'
    )
    exec(cell8_approved, ctx)
    assert len(ctx["stage2_failures"]) == 1
    assert ctx["stage2_failures"][0]["passage_id"] == fail_once_target
    assert (results_dir / "error_log.jsonl").is_file()

    calls_before_resume = len(calls_made)
    assert calls_before_resume == 24  # 3 Stage1 + 21 Stage2 attempts

    # Re-run approved Cell 8 -> should ONLY execute the single failed crop and skip all 23 completed ones
    exec(cell8_approved, ctx)
    assert len(ctx["stage2_failures"]) == 0
    assert calls_made[calls_before_resume:] == [fail_once_target]

    # Run Cell 9 export against tmp_path zip destination
    out_zip = tmp_path / "eureka_ppocrv5_gpu_results.zip"
    cell9 = cells["export_report_and_zip"].replace(
        'Path("/kaggle/working/eureka_ppocrv5_gpu_results.zip")', f"Path({str(out_zip)!r})"
    )
    exec(cell9, ctx)

    assert out_zip.is_file()
    summary = json.loads((results_dir / "all_passages_exploratory_results.json").read_text(encoding="utf-8"))
    report_md = (results_dir / "qualitative_exploratory_report.md").read_text(encoding="utf-8")
    assert summary["completed_crops"] == 24
    assert summary["failed_crops"] == 0
    assert summary["accuracy_status"] == "ACCURACY BLOCKED — PENDING INDEPENDENT VERIFIED MARATHI GROUND TRUTH"
    assert "ACCURACY BLOCKED — PENDING INDEPENDENT VERIFIED MARATHI GROUND TRUTH" in report_md
    assert summary["timings_ms"]["model_init_ms"] == 125.0
    assert summary["timings_ms"]["warmup_ms"] == 42.0
    assert summary["passages"][0]["gpu_telemetry"]["nvidia_smi_sample_count"] >= 2

    with zipfile.ZipFile(out_zip, "r") as zf:
        znames = set(zf.namelist())
        assert "eureka_results/checkpoint_manifest.json" in znames
        assert "eureka_results/qualitative_exploratory_report.md" in znames
        assert "eureka_results/stage1_gate_report.json" in znames
        assert "eureka_results/error_log.jsonl" in znames
        assert not any(n.endswith(".pdf") for n in znames)
