"""Process-isolated OCR execution controller and child worker (Phase 1 Stage B/C/D).

Ensures native OCR crashes (e.g., PaddlePaddle Windows 0xC0000005 access violations)
or excessive CPU runtime are isolated inside a single terminable child subprocess,
preserving per-task logs, return codes, timestamps, and completed results.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class SubprocessOCRRecord:
    """Controlled execution record for a single child OCR process."""

    task_id: str
    engine_name: str
    engine_config: Dict[str, Any]
    image_path: str
    actual_dpi: int
    started_at_utc: str
    completed_at_utc: str
    wall_runtime_ms: float
    return_code: Optional[int]
    timed_out: bool
    success: bool
    error: Optional[str]
    raw_text_path: Optional[str]
    normalized_text_path: Optional[str]
    result_json_path: str
    log_path: str
    diagnostics: Dict[str, Any]


def _run_worker(args: argparse.Namespace) -> int:
    """Execute one OCR engine invocation inside an isolated child Python process."""
    import faulthandler

    faulthandler.enable()

    # Ensure `newspaper_ocr` is importable
    bench_root = Path(__file__).resolve().parents[2]
    if str(bench_root) not in sys.path:
        sys.path.insert(0, str(bench_root))

    from newspaper_ocr.engines.paddle_engine import PaddleOCREngine
    from newspaper_ocr.engines.tesseract_engine import TesseractOCREngine

    image_path = Path(args.image)
    out_json = Path(args.output_json)
    out_raw = Path(args.output_raw) if args.output_raw else None
    out_norm = Path(args.output_norm) if args.output_norm else None

    out_json.parent.mkdir(parents=True, exist_ok=True)
    if args.engine == "tesseract":
        langs = [x.strip() for x in args.languages.split(",") if x.strip()]
        engine = TesseractOCREngine(
            default_languages=langs or ["mar", "eng"],
            psm=args.psm,
            oem=args.oem,
            timeout_sec=args.timeout_sec,
            tesseract_cmd=args.tesseract_cmd or None,
        )
    elif args.engine == "paddleocr":
        engine = PaddleOCREngine(
            lang=args.lang,
            ocr_version=args.ocr_version or None,
            use_textline_orientation=False,
            device="cpu",
            enable_mkldnn=args.enable_mkldnn,
            cpu_threads=args.cpu_threads,
            text_detection_model_name=args.det_model or None,
            text_recognition_model_name=args.rec_model or None,
        )
    else:
        payload = {"success": False, "error": f"Unknown engine: {args.engine}", "diagnostics": {}}
        out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return 2

    res = engine.recognize(image_path)
    if out_raw is not None:
        out_raw.parent.mkdir(parents=True, exist_ok=True)
        out_raw.write_text(res.raw_text, encoding="utf-8")
    if out_norm is not None:
        out_norm.parent.mkdir(parents=True, exist_ok=True)
        out_norm.write_text(res.normalized_text, encoding="utf-8")

    payload = {
        "success": res.success,
        "error": res.error,
        "char_count": len(res.normalized_text),
        "raw_char_count": len(res.raw_text),
        "diagnostics": asdict(res.diagnostics),
    }
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if res.success else 1


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Safely terminate a timed-out child process (including process tree on Windows)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_ocr_in_subprocess(
    *,
    task_id: str,
    python_executable: str,
    engine_name: str,
    image_path: Path,
    output_dir: Path,
    actual_dpi: int = 300,
    timeout_sec: int = 120,
    engine_config: Optional[Dict[str, Any]] = None,
    extra_env: Optional[Dict[str, str]] = None,
    worker_args: Optional[List[str]] = None,
) -> SubprocessOCRRecord:
    """Run one OCR invocation inside an isolated child process with timeout and logs."""
    output_dir.mkdir(parents=True, exist_ok=True)
    result_json_path = output_dir / f"{task_id}_result.json"
    raw_text_path = output_dir / f"{task_id}_raw.txt"
    norm_text_path = output_dir / f"{task_id}_nfc.txt"
    log_path = output_dir / f"{task_id}.log"

    cfg = dict(engine_config or {})
    cmd: List[str] = [
        python_executable,
        "-m",
        "newspaper_ocr.scripts.subprocess_ocr",
        "--worker",
        "--engine",
        engine_name,
        "--image",
        str(image_path),
        "--output-json",
        str(result_json_path),
        "--output-raw",
        str(raw_text_path),
        "--output-norm",
        str(norm_text_path),
        "--timeout-sec",
        str(max(10, timeout_sec)),
    ]
    if engine_name == "paddleocr":
        if "cpu_threads" in cfg:
            cmd.extend(["--cpu-threads", str(cfg["cpu_threads"])])
        if cfg.get("enable_mkldnn"):
            cmd.append("--enable-mkldnn")
        if cfg.get("lang"):
            cmd.extend(["--lang", str(cfg["lang"])])
        if cfg.get("det_model"):
            cmd.extend(["--det-model", str(cfg["det_model"])])
        if cfg.get("rec_model"):
            cmd.extend(["--rec-model", str(cfg["rec_model"])])
        if cfg.get("ocr_version"):
            cmd.extend(["--ocr-version", str(cfg["ocr_version"])])
    elif engine_name == "tesseract":
        if cfg.get("languages"):
            langs = ",".join(cfg["languages"]) if isinstance(cfg["languages"], list) else str(cfg["languages"])
            cmd.extend(["--languages", langs])
        if "psm" in cfg:
            cmd.extend(["--psm", str(cfg["psm"])])
        if "oem" in cfg:
            cmd.extend(["--oem", str(cfg["oem"])])
        if cfg.get("tesseract_cmd"):
            cmd.extend(["--tesseract-cmd", str(cfg["tesseract_cmd"])])

    if worker_args:
        cmd.extend(worker_args)

    bench_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{bench_root}{os.pathsep}{existing_pp}" if existing_pp else str(bench_root)
    if engine_name == "paddleocr":
        threads = str(cfg.get("cpu_threads", 2))
        env.setdefault("OMP_NUM_THREADS", threads)
        env.setdefault("MKL_NUM_THREADS", threads)
        env.setdefault("CPU_NUM", threads)
    if extra_env:
        env.update(extra_env)

    started_at = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()
    timed_out = False
    return_code: Optional[int] = None
    stdout_txt = ""
    stderr_txt = ""

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    try:
        stdout_txt, stderr_txt = proc.communicate(timeout=timeout_sec)
        return_code = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process_tree(proc)
        try:
            stdout_txt, stderr_txt = proc.communicate(timeout=5)
        except Exception:
            stdout_txt, stderr_txt = "", ""
        return_code = proc.returncode

    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    completed_at = datetime.now(timezone.utc).isoformat()

    log_content = (
        f"TASK={task_id}\nCOMMAND={cmd}\nSTARTED={started_at}\nCOMPLETED={completed_at}\n"
        f"RETURN_CODE={return_code}\nTIMED_OUT={timed_out}\nWALL_MS={wall_ms}\n"
        f"--- STDOUT ---\n{stdout_txt}\n--- STDERR ---\n{stderr_txt}\n"
    )
    log_path.write_text(log_content, encoding="utf-8")

    success = False
    error: Optional[str] = None
    diagnostics: Dict[str, Any] = {}

    if timed_out:
        error = f"OCR subprocess timed out after {timeout_sec}s (return_code={return_code})."
    elif result_json_path.is_file():
        try:
            parsed = json.loads(result_json_path.read_text(encoding="utf-8"))
            success = bool(parsed.get("success", False)) and return_code == 0
            error = parsed.get("error")
            diagnostics = parsed.get("diagnostics") or {}
        except Exception as exc:
            error = f"Malformed worker result JSON: {exc}"
    else:
        error = (
            f"OCR worker subprocess exited abnormally (return_code={return_code}) "
            f"without producing output JSON."
        )

    if not success and return_code not in (0, 1, None) and not error:
        error = f"Native worker crash or signal termination (return_code={return_code})."

    record = SubprocessOCRRecord(
        task_id=task_id,
        engine_name=engine_name,
        engine_config=cfg,
        image_path=str(image_path),
        actual_dpi=actual_dpi,
        started_at_utc=started_at,
        completed_at_utc=completed_at,
        wall_runtime_ms=wall_ms,
        return_code=return_code,
        timed_out=timed_out,
        success=success,
        error=error,
        raw_text_path=str(raw_text_path) if raw_text_path.is_file() else None,
        normalized_text_path=str(norm_text_path) if norm_text_path.is_file() else None,
        result_json_path=str(result_json_path),
        log_path=str(log_path),
        diagnostics=diagnostics,
    )
    return record


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Isolated child OCR worker")
    p.add_argument("--worker", action="store_true", required=True)
    p.add_argument("--engine", required=True, choices=["tesseract", "paddleocr"])
    p.add_argument("--image", required=True)
    p.add_argument("--output-json", required=True)
    p.add_argument("--output-raw", default="")
    p.add_argument("--output-norm", default="")
    p.add_argument("--timeout-sec", type=int, default=120)
    # PaddleOCR options
    p.add_argument("--lang", default="mr")
    p.add_argument("--ocr-version", default="PP-OCRv5")
    p.add_argument("--cpu-threads", type=int, default=2)
    p.add_argument("--enable-mkldnn", action="store_true", default=False)
    p.add_argument("--det-model", default="")
    p.add_argument("--rec-model", default="")
    # Tesseract options
    p.add_argument("--languages", default="mar,eng")
    p.add_argument("--psm", type=int, default=3)
    p.add_argument("--oem", type=int, default=3)
    p.add_argument("--tesseract-cmd", default="")
    return p


if __name__ == "__main__":
    raise SystemExit(_run_worker(_build_parser().parse_args()))
