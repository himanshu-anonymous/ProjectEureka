"""Phase 4D.1 / 4D.2 tests: Dedicated newspaper worker container contracts, isolation, and non-GPU runtime."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from eureka.newspaper.rendering import PDFRenderConfig, PyPDFium2RenderBackend, parse_png_dimensions

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _load_compose_dict() -> dict:
    compose_path = BACKEND_DIR / "docker-compose.yml"
    if importlib.util.find_spec("yaml") is not None:
        import yaml

        return yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    proc = subprocess.run(
        ["docker", "compose", "-f", str(compose_path), "--profile", "newspaper", "--profile", "newspaper-gpu", "config", "--format", "json"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        pytest.fail(f"Unable to parse docker-compose.yml: {proc.stderr}")
    return json.loads(proc.stdout)


def _make_renderable_single_page_pdf() -> bytes:
    """Build a valid minimal 1-page PDF (with MediaBox and byte-accurate xref) for PDFium."""
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 144 216] /Contents 4 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Length 28 >>\nstream\n0.2 0.2 0.8 rg 12 12 120 192 re f\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _strip_comments(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")
    )


def test_manifest_separation_preserved() -> None:
    main_reqs = _strip_comments((BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8")).lower()
    worker_reqs = _strip_comments((BACKEND_DIR / "requirements-newspaper-worker.txt").read_text(encoding="utf-8")).lower()
    gpu_reqs = _strip_comments((BACKEND_DIR / "requirements-newspaper-gpu-worker.txt").read_text(encoding="utf-8")).lower()

    for excluded in ("pymupdf", "fitz", "pypdfium2", "pillow", "paramiko", "google-cloud-documentai", "paddleocr", "paddlepaddle", "paddlex"):
        assert excluded not in main_reqs

    for required_worker in ("pypdfium2", "pillow", "google-cloud-documentai", "paramiko"):
        assert required_worker in worker_reqs
    for excluded_worker in ("paddlepaddle", "paddleocr", "paddlex", "pymupdf"):
        assert excluded_worker not in worker_reqs

    gpu_reqs_raw = (BACKEND_DIR / "requirements-newspaper-gpu-worker.txt").read_text(encoding="utf-8").lower()
    for required_gpu in (
        "paddleocr==3.4.1",
        "paddlex==3.4.3",
        "numpy>=1.26.4,<3.0",
        "pydantic>=2.6.4,<3.0",
        "opencv-contrib-python==4.10.0.84",
    ):
        assert required_gpu in gpu_reqs
    # Single compatible OpenCV distribution only (never headless duplicate alongside paddlex).
    gpu_req_lines = [line.strip() for line in gpu_reqs.splitlines() if line.strip()]
    opencv_lines = [line for line in gpu_req_lines if "opencv" in line]
    assert opencv_lines == ["opencv-contrib-python==4.10.0.84"]
    assert "opencv-contrib-python-headless" not in gpu_reqs
    assert "opencv-python" not in gpu_reqs
    # `paddlepaddle-gpu==3.3.1` is intentionally documented for installation from Paddle's CUDA index
    # rather than as an unindexed PyPI requirement line.
    assert "paddlepaddle-gpu==3.3.1" in gpu_reqs_raw
    assert "paddlepaddle-gpu" not in gpu_reqs
    assert "pymupdf" not in gpu_reqs


def test_api_dockerfile_stays_isolated_from_newspaper_manifests() -> None:
    api_df = _strip_comments((BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8"))
    assert "requirements-newspaper-worker.txt" not in api_df
    assert "requirements-newspaper-gpu-worker.txt" not in api_df
    assert "paddlepaddle-gpu" not in api_df


def test_non_gpu_newspaper_worker_dockerfile_contract() -> None:
    df = _strip_comments((BACKEND_DIR / "Dockerfile.newspaper-worker").read_text(encoding="utf-8"))
    assert "FROM python:3.12-slim" in df
    assert "requirements.txt" in df
    assert "requirements-newspaper-worker.txt" in df
    assert "requirements-newspaper-gpu-worker.txt" not in df
    assert "paddlepaddle-gpu" not in df
    assert "ghcr.io/astral-sh/uv" not in df
    assert "--trusted-host" not in df
    for bound in (
        "pydantic>=2.6.4,<3.0",
        "pydantic-settings>=2.2.1,<3.0",
        "sqlalchemy>=2.0.28,<2.2",
        "numpy>=1.26.4,<3.0",
        "celery>=5.3.6,<6.0",
        "redis>=5.0.3,<9.0",
        "-c /tmp/worker-constraints.txt",
    ):
        assert bound in df
    assert "USER appuser" in df
    assert "EXPOSE 8000" not in df
    assert "CMD-SHELL" not in df
    assert "HEALTHCHECK" in df
    assert "NEWSPAPER_STORAGE_ROOT=/var/eureka/newspaper_assets" in df
    assert "NEWSPAPER_WORKER_ROLE=non_gpu" in df
    assert "NEWSPAPER_PIPELINE_ENABLED=false" in df
    assert "NEWSPAPER_OCR_ENGINE=mock" in df
    assert "NEWSPAPER_OCR_EXTERNAL_ENABLED=false" in df
    assert "NEWSPAPER_SFTP_ENABLED=false" in df
    assert "ENTRYPOINT" in df
    assert "os.execvp(sys.argv[1], sys.argv[1:])" in df
    assert '"-Q", "newspaper_ocr"' in df
    assert '"--prefetch-multiplier=1"' in df
    assert '"-c", "2"' in df


def test_gpu_newspaper_worker_dockerfile_contract() -> None:
    df = _strip_comments((BACKEND_DIR / "Dockerfile.newspaper-gpu-worker").read_text(encoding="utf-8"))
    assert "FROM python:3.12-slim" in df
    assert "ARG CUDA_INDEX=cu126" in df
    assert "requirements.txt" in df
    assert "requirements-newspaper-worker.txt" in df
    assert "requirements-newspaper-gpu-worker.txt" in df
    assert "paddlepaddle-gpu==3.3.1" in df
    assert "https://www.paddlepaddle.org.cn/packages/stable/${CUDA_INDEX}/" in df
    assert "--extra-index-url \"https://pypi.org/simple\"" in df
    assert "--trusted-host" not in df
    for bound in (
        "pydantic>=2.6.4,<3.0",
        "pydantic-settings>=2.2.1,<3.0",
        "sqlalchemy>=2.0.28,<2.2",
        "numpy>=1.26.4,<3.0",
        "celery>=5.3.6,<6.0",
        "redis>=5.0.3,<9.0",
        "PyYAML==6.0.2",
        "opencv-contrib-python==4.10.0.84",
        "-c /tmp/worker-constraints.txt",
    ):
        assert bound in df
    for syslib in ("libpq5", "libgl1", "libglib2.0-0", "libgomp1"):
        assert syslib in df
    assert "USER appuser" in df
    assert "/home/appuser/.paddlex" in df
    assert "CMD-SHELL" not in df
    assert "NEWSPAPER_WORKER_ROLE=gpu" in df
    assert "NEWSPAPER_PIPELINE_ENABLED=false" in df
    assert "NEWSPAPER_OCR_ENGINE=mock" in df
    assert "NEWSPAPER_OCR_EXTERNAL_ENABLED=false" in df
    assert "NEWSPAPER_SFTP_ENABLED=false" in df
    assert "ENTRYPOINT" in df
    assert "os.execvp(sys.argv[1], sys.argv[1:])" in df
    assert '"-Q", "newspaper_ocr"' in df
    assert '"--prefetch-multiplier=1"' in df
    assert '"-c", "1"' in df


def test_docker_compose_newspaper_workers_contract() -> None:
    compose = _load_compose_dict()
    services = compose["services"]

    # Main API and general Celery worker stay isolated on backend/Dockerfile.
    assert services["api"]["build"]["dockerfile"] == "Dockerfile"
    assert "volumes" not in services["api"]
    assert services["celery_worker"]["build"]["dockerfile"] == "Dockerfile"
    assert "newspaper_ocr" not in str(services["celery_worker"]["command"])

    worker = services["newspaper_worker"]
    assert worker["container_name"] == "eureka_newspaper_worker"
    assert worker["build"]["dockerfile"] == "Dockerfile.newspaper-worker"
    assert "-Q newspaper_ocr" in worker["command"]
    assert "--prefetch-multiplier=1" in worker["command"]
    assert "-c 2" in worker["command"]
    assert "eureka_newspaper_assets:/var/eureka/newspaper_assets" in worker["volumes"]
    assert set(worker["profiles"]) == {"newspaper", "full"}
    worker_env = worker["environment"]
    assert "NEWSPAPER_WORKER_ROLE=non_gpu" in worker_env
    assert "NEWSPAPER_PIPELINE_ENABLED=${NEWSPAPER_PIPELINE_ENABLED:-false}" in worker_env
    assert "NEWSPAPER_OCR_ENGINE=${NEWSPAPER_OCR_ENGINE:-mock}" in worker_env
    assert "NEWSPAPER_OCR_EXTERNAL_ENABLED=${NEWSPAPER_OCR_EXTERNAL_ENABLED:-false}" in worker_env
    assert "NEWSPAPER_SFTP_ENABLED=${NEWSPAPER_SFTP_ENABLED:-false}" in worker_env

    gpu_worker = services["newspaper_gpu_worker"]
    assert gpu_worker["container_name"] == "eureka_newspaper_gpu_worker"
    assert gpu_worker["container_name"] != worker["container_name"]
    assert gpu_worker["build"]["dockerfile"] == "Dockerfile.newspaper-gpu-worker"
    assert gpu_worker["profiles"] == ["newspaper-gpu"]
    assert "-Q newspaper_ocr" in gpu_worker["command"]
    assert "--prefetch-multiplier=1" in gpu_worker["command"]
    assert "-c 1" in gpu_worker["command"]
    assert "eureka_newspaper_assets:/var/eureka/newspaper_assets" in gpu_worker["volumes"]
    gpu_env = gpu_worker["environment"]
    assert "NEWSPAPER_WORKER_ROLE=gpu" in gpu_env
    assert "NEWSPAPER_PIPELINE_ENABLED=${NEWSPAPER_PIPELINE_ENABLED:-false}" in gpu_env
    assert "NEWSPAPER_OCR_ENGINE=${NEWSPAPER_OCR_ENGINE:-mock}" in gpu_env
    assert "NEWSPAPER_OCR_EXTERNAL_ENABLED=${NEWSPAPER_OCR_EXTERNAL_ENABLED:-false}" in gpu_env
    assert "NEWSPAPER_SFTP_ENABLED=${NEWSPAPER_SFTP_ENABLED:-false}" in gpu_env
    devices = gpu_worker["deploy"]["resources"]["reservations"]["devices"]
    assert len(devices) == 1
    assert devices[0]["driver"] == "nvidia"
    assert devices[0]["count"] == 1
    assert "gpu" in devices[0]["capabilities"]


def test_docker_compose_cli_validation() -> None:
    compose_path = BACKEND_DIR / "docker-compose.yml"
    for args in (
        ["docker", "compose", "-f", str(compose_path), "config", "--quiet"],
        ["docker", "compose", "-f", str(compose_path), "--profile", "core", "--profile", "newspaper", "config", "--quiet"],
        ["docker", "compose", "-f", str(compose_path), "--profile", "core", "--profile", "newspaper-gpu", "config", "--quiet"],
        ["docker", "compose", "-f", str(compose_path), "--profile", "full", "config", "--quiet"],
        ["docker", "compose", "-f", str(compose_path), "--profile", "full", "--profile", "newspaper-gpu", "config", "--quiet"],
        [
            "docker",
            "compose",
            "-f",
            str(compose_path),
            "--profile",
            "core",
            "--profile",
            "newspaper",
            "--profile",
            "newspaper-gpu",
            "config",
            "--quiet",
        ],
    ):
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)
        except FileNotFoundError:
            pytest.skip("docker CLI not available")
        assert proc.returncode == 0, f"{args} failed: {proc.stderr}"


def _extract_dockerfile_entrypoint_script(dockerfile_name: str) -> str:
    lines = (BACKEND_DIR / dockerfile_name).read_text(encoding="utf-8").splitlines()
    ep_line = next((line for line in lines if line.startswith("ENTRYPOINT ")), None)
    assert ep_line is not None, f"{dockerfile_name} missing ENTRYPOINT"
    cmd = json.loads(ep_line[len("ENTRYPOINT "):])
    assert cmd[:2] == ["python", "-c"]
    return cmd[2]


def test_phase4d2_worker_entrypoint_fail_closed_mode_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    non_gpu_code = _extract_dockerfile_entrypoint_script("Dockerfile.newspaper-worker")
    gpu_code = _extract_dockerfile_entrypoint_script("Dockerfile.newspaper-gpu-worker")

    def _run_entrypoint(code: str, env_vars: dict[str, str]) -> list[str]:
        exec_calls: list[list[str]] = []
        for k, v in env_vars.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setattr(sys, "argv", ["python", "celery", "-A", "eureka.core.celery_app.celery_app", "worker", "-Q", "newspaper_ocr"])
        monkeypatch.setattr(os, "execvp", lambda file, argv: exec_calls.append([file, *argv]))
        exec(compile(code, "<entrypoint>", "exec"), {"__name__": "__main__"})
        return exec_calls[0]

    # Non-GPU worker permits mock and document_ai, and rejects paddleocr_gpu / wrong role
    for eng in ("mock", "deterministic_mock_ocr", "document_ai", "google_document_ai"):
        called = _run_entrypoint(
            non_gpu_code,
            {"NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_PIPELINE_ENABLED": "true", "NEWSPAPER_OCR_ENGINE": eng},
        )
        assert called[0] == "celery"

    for bad_eng in ("paddleocr_gpu", "paddle_gpu", "paddleocr", "unknown_engine"):
        with pytest.raises(SystemExit) as exc:
            _run_entrypoint(
                non_gpu_code,
                {"NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_PIPELINE_ENABLED": "false", "NEWSPAPER_OCR_ENGINE": bad_eng},
            )
        assert isinstance(exc.value.code, str) and "ERROR:" in exc.value.code

    with pytest.raises(SystemExit) as bad_role_exc:
        _run_entrypoint(
            non_gpu_code,
            {"NEWSPAPER_WORKER_ROLE": "gpu", "NEWSPAPER_PIPELINE_ENABLED": "true", "NEWSPAPER_OCR_ENGINE": "mock"},
        )
    assert "NEWSPAPER_WORKER_ROLE='gpu'" in str(bad_role_exc.value.code)

    # GPU worker allows dormant mock while pipeline is disabled, and requires paddleocr_gpu once enabled
    called_dormant = _run_entrypoint(
        gpu_code,
        {"NEWSPAPER_WORKER_ROLE": "gpu", "NEWSPAPER_PIPELINE_ENABLED": "false", "NEWSPAPER_OCR_ENGINE": "mock"},
    )
    assert called_dormant[0] == "celery"

    for gpu_eng in ("paddleocr_gpu", "paddle_gpu", "paddleocr"):
        called_gpu = _run_entrypoint(
            gpu_code,
            {"NEWSPAPER_WORKER_ROLE": "gpu", "NEWSPAPER_PIPELINE_ENABLED": "true", "NEWSPAPER_OCR_ENGINE": gpu_eng},
        )
        assert called_gpu[0] == "celery"

    with pytest.raises(SystemExit) as gpu_mock_exc:
        _run_entrypoint(
            gpu_code,
            {"NEWSPAPER_WORKER_ROLE": "gpu", "NEWSPAPER_PIPELINE_ENABLED": "true", "NEWSPAPER_OCR_ENGINE": "mock"},
        )
    assert "refuses NEWSPAPER_OCR_ENGINE=mock" in str(gpu_mock_exc.value.code)

    with pytest.raises(SystemExit) as gpu_docai_exc:
        _run_entrypoint(
            gpu_code,
            {"NEWSPAPER_WORKER_ROLE": "gpu", "NEWSPAPER_PIPELINE_ENABLED": "true", "NEWSPAPER_OCR_ENGINE": "document_ai"},
        )
    assert "document_ai" in str(gpu_docai_exc.value.code)

    with pytest.raises(SystemExit) as gpu_role_exc:
        _run_entrypoint(
            gpu_code,
            {"NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_PIPELINE_ENABLED": "true", "NEWSPAPER_OCR_ENGINE": "paddleocr_gpu"},
        )
    assert "NEWSPAPER_WORKER_ROLE='non_gpu'" in str(gpu_role_exc.value.code)

    # Subprocess verification on fail-closed path confirms non-zero exit before Celery ever boots
    fail_env = os.environ.copy()
    fail_env.update({"NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_OCR_ENGINE": "paddleocr_gpu"})
    proc = subprocess.run(
        [sys.executable, "-c", non_gpu_code, "celery"],
        env=fail_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode != 0
    assert "paddleocr_gpu" in proc.stderr


def test_clean_subprocess_lazy_import_isolation() -> None:
    import os

    check_code = (
        "import importlib.util, sys; "
        "import eureka.api.main; "
        "import eureka.newspaper, eureka.newspaper.tasks, eureka.newspaper.rendering, "
        "eureka.newspaper.sftp_adapter, eureka.newspaper.pdf_text; "
        "forbidden_loaded = [m for m in ('fitz', 'pymupdf', 'paddle', 'paddleocr', 'paddlex', "
        "'pypdfium2', 'paramiko', 'google.cloud.documentai') if m in sys.modules]; "
        "assert not forbidden_loaded, f'Eagerly imported: {forbidden_loaded}'; "
        "forbidden_installed = [m for m in ('fitz', 'pymupdf', 'paddle', 'paddleocr', 'paddlex') "
        "if importlib.util.find_spec(m) is not None]; "
        "assert not forbidden_installed, f'Unexpectedly installed in non-GPU env: {forbidden_installed}'"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND_DIR / "src")
    proc = subprocess.run(
        [sys.executable, "-c", check_code],
        capture_output=True,
        text=True,
        timeout=90,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"Isolation check failed:\nSTDOUT={proc.stdout}\nSTDERR={proc.stderr}"


def test_worker_venv_pypdfium2_render_and_paramiko_when_installed() -> None:
    if importlib.util.find_spec("pypdfium2") is None or importlib.util.find_spec("PIL") is None:
        pytest.skip("pypdfium2/Pillow not installed in core API venv; run inside isolated newspaper worker venv.")

    pdf_bytes = _make_renderable_single_page_pdf()
    backend = PyPDFium2RenderBackend()
    rendered = backend.render_page(pdf_bytes, 1, PDFRenderConfig(dpi=72))
    assert rendered.png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    parsed_w, parsed_h = parse_png_dimensions(rendered.png_bytes)
    assert parsed_w == rendered.width_px == 144
    assert parsed_h == rendered.height_px == 216
    assert rendered.page_count == 1
    assert rendered.effective_dpi == 72.0
    assert rendered.downscaled is False
    assert "pypdfium2:" in rendered.renderer_version
    assert "pillow:" in rendered.renderer_version

    import paramiko

    assert hasattr(paramiko, "SSHClient")
    assert hasattr(paramiko, "RejectPolicy")
    assert hasattr(paramiko, "MissingHostKeyPolicy")

def test_worker_venv_document_ai_when_installed() -> None:
    docai = pytest.importorskip("google.cloud.documentai")
    assert hasattr(docai, "DocumentProcessorServiceClient")


def test_worker_ocr_engine_cache_reuses_instance_and_scopes_by_pid_and_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import uuid
    from datetime import date
    from types import SimpleNamespace

    from eureka.core.config import Settings
    from eureka.newspaper.ocr.base import NonRetryableOCRError, PageProcessingRequest
    from eureka.newspaper.ocr.mock import DeterministicMockOCREngine
    from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUEngine, PaddleRuntimeInfo
    from eureka.newspaper.storage import LocalNewspaperStorage
    from eureka.newspaper.tasks import (
        _MAX_CACHED_OCR_ENGINES,
        _resolve_ocr_engine,
        clear_ocr_engine_cache,
        get_ocr_engine_cache_size,
    )

    clear_ocr_engine_cache()
    try:
        store_a = LocalNewspaperStorage(tmp_path / "store_a")
        store_b = LocalNewspaperStorage(tmp_path / "store_b")

        # Stateless mock engines are never cached
        m1 = _resolve_ocr_engine(Settings(NEWSPAPER_OCR_ENGINE="mock"), storage=store_a)
        m2 = _resolve_ocr_engine(Settings(NEWSPAPER_OCR_ENGINE="mock"), storage=store_a)
        assert isinstance(m1, DeterministicMockOCREngine) and m1 is not m2
        assert get_ocr_engine_cache_size() == 0

        # Same config + same storage + same PID -> exact same PaddleOCRGPUEngine instance reused
        cfg_p = Settings(NEWSPAPER_OCR_ENGINE="paddleocr_gpu")
        p1 = _resolve_ocr_engine(cfg_p, storage=store_a)
        p2 = _resolve_ocr_engine(cfg_p, storage=store_a)
        assert isinstance(p1, PaddleOCRGPUEngine)
        assert p1 is p2
        assert get_ocr_engine_cache_size() == 1

        # Consecutive pages reuse initialized pipeline exactly once
        init_calls = {"factory": 0}
        import numpy as np

        class _FakeImg:
            size = (100, 100)

            def __array__(self, dtype=None):
                return np.zeros((100, 100, 3), dtype=dtype or np.uint8)

        def _fake_factory(_cfg):
            init_calls["factory"] += 1
            return SimpleNamespace(
                paddlex_pipeline=SimpleNamespace(
                    text_det_model=SimpleNamespace(
                        model_name="PP-OCRv5_mobile_det",
                        post_op=SimpleNamespace(max_candidates=1000),
                    ),
                    text_rec_model=SimpleNamespace(model_name="devanagari_PP-OCRv5_mobile_rec"),
                ),
                predict=lambda _arr: [{"res": {"rec_texts": ["मराठी"], "rec_scores": [0.95], "rec_boxes": [[1, 1, 50, 20]]}}],
            )

        p1._runtime_probe = lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "3.4.3", True, 1, "gpu:0")
        p1._pipeline_factory = _fake_factory
        p1._image_decoder = lambda _b: _FakeImg()
        p1.payload_loader = lambda _req: (b"png", "image/png")

        for pg in (1, 2):
            req = PageProcessingRequest(
                edition_id=uuid.uuid4(),
                page_id=uuid.uuid4(),
                page_number=pg,
                publication_code="lokmat",
                edition_code="mumbai",
                publish_date=date(2026, 12, 16),
                original_asset_key="originals/lokmat/2026/12/16/mumbai/source.pdf",
                original_sha256="a" * 64,
                rendered_image_key=f"pages/lokmat/2026/12/16/mumbai/page_{pg:04d}.png",
                rendered_image_sha256="b" * 64,
            )
            res = _resolve_ocr_engine(cfg_p, storage=store_a).process_page(req)
            assert res.extracted_text == "मराठी"
        assert init_calls["factory"] == 1

        # Changing config or storage invalidates cache lookup
        p_diff_mc = _resolve_ocr_engine(Settings(NEWSPAPER_OCR_ENGINE="paddleocr_gpu", NEWSPAPER_PADDLE_MAX_CANDIDATES=5000), storage=store_a)
        assert p_diff_mc is not p1
        p_diff_store = _resolve_ocr_engine(cfg_p, storage=store_b)
        assert p_diff_store is not p1

        # Simulating a preforked child PID never inherits parent engine instance
        real_pid = os.getpid()
        monkeypatch.setattr(os, "getpid", lambda: real_pid + 99999)
        p_child = _resolve_ocr_engine(cfg_p, storage=store_a)
        assert p_child is not p1
        monkeypatch.setattr(os, "getpid", lambda: real_pid)

        # Document AI still fails closed even if an enabled engine was previously cached
        doc_enabled = Settings(
            NEWSPAPER_OCR_ENGINE="document_ai",
            NEWSPAPER_OCR_EXTERNAL_ENABLED=True,
            GCP_PROJECT_ID="test-proj",
            DOCUMENT_AI_LOCATION="asia-south1",
            DOCUMENT_AI_PROCESSOR_ID="proc-123",
        )
        d1 = _resolve_ocr_engine(doc_enabled, storage=store_a)
        d2 = _resolve_ocr_engine(doc_enabled, storage=store_a)
        assert d1 is d2
        doc_disabled = doc_enabled.model_copy(update={"NEWSPAPER_OCR_EXTERNAL_ENABLED": False})
        with pytest.raises(NonRetryableOCRError) as exc_info:
            _resolve_ocr_engine(doc_disabled, storage=store_a)
        assert exc_info.value.error_code == "EXTERNAL_OCR_DISABLED"

        # Bounded cache size never exceeds _MAX_CACHED_OCR_ENGINES
        for idx in range(6):
            _resolve_ocr_engine(
                Settings(NEWSPAPER_OCR_ENGINE="paddleocr_gpu", NEWSPAPER_PADDLE_MAX_CANDIDATES=1000 + idx),
                storage=store_a,
            )
        assert get_ocr_engine_cache_size() == _MAX_CACHED_OCR_ENGINES
    finally:
        evicted = clear_ocr_engine_cache()
        assert evicted >= 1
        assert get_ocr_engine_cache_size() == 0
