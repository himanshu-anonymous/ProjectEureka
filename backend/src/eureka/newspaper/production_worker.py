"""Entrypoints for the dedicated production Newspaper workers."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import time

from eureka.core.config import Settings, get_settings


def validate_configuration(settings: Settings, mode: str) -> None:
    if mode not in {"gpu", "control", "render", "reconstruct", "beat"} or settings.NEWSPAPER_WORKER_ROLE != mode:
        raise RuntimeError("Worker role must match its dedicated queue")
    if not settings.NEWSPAPER_PIPELINE_ENABLED or not settings.newspaper_is_configured_safely:
        raise RuntimeError("Newspaper pipeline is disabled or misconfigured")
    if not settings.NEWSPAPER_CONTROL_QUEUE_ENABLED:
        raise RuntimeError("Production requires the separate newspaper control queue")
    if not settings.NEWSPAPER_PDF_RENDER_ENABLED or not settings.NEWSPAPER_REQUIRE_RENDERED_IMAGE:
        raise RuntimeError("Production requires verified page rendering")
    if settings.NEWSPAPER_OCR_EXTERNAL_ENABLED:
        raise RuntimeError("Production newspaper processing must remain on the server")
    if mode == "control" and (settings.NEWSPAPER_RENDER_PREFETCH_PAGES or settings.NEWSPAPER_RECONSTRUCTION_BACKLOG or settings.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED):
        if settings.NEWSPAPER_OUTBOX_MAX_IN_FLIGHT != 1:
            raise RuntimeError("Optimized single-GPU dispatch requires one active GPU page")
    storage = Path(settings.NEWSPAPER_STORAGE_ROOT)
    if not storage.is_dir() or not os.access(storage, os.R_OK | os.W_OK):
        raise RuntimeError("Shared newspaper asset directory is not writable")

    if mode == "gpu":
        from eureka.newspaper.tasks import validate_worker_startup_configuration
        if validate_worker_startup_configuration(settings) != "paddleocr_gpu":
            raise RuntimeError("GPU worker requires PaddleOCR GPU")
    elif mode == "control" and settings.NEWSPAPER_SFTP_ENABLED:
        from eureka.newspaper.sftp_adapter import SFTPConnectionConfig
        config = SFTPConnectionConfig.from_settings(settings)
        if not config.private_key_path or not Path(config.private_key_path).is_file():
            raise RuntimeError("Production SFTP requires a mounted private key")
        if config.known_hosts_path and not Path(config.known_hosts_path).is_file():
            raise RuntimeError("SFTP known_hosts file is missing")
        if not (config.known_hosts_path or config.host_key_fingerprint):
            raise RuntimeError("SFTP requires a pinned server host key")


def apply_adaptive_profile(settings: Settings, mode: str) -> Settings:
    """Apply the one-shot hardware probe's shared ceilings before launching a worker."""
    if not settings.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
        return settings
    from eureka.newspaper.hardware_resources import probe_hardware, read_plan, select_profile
    profile = read_plan(settings.NEWSPAPER_STORAGE_ROOT)
    if mode == "gpu":
        # Recheck the actual assigned GPU before model creation; never exceed the shared plan.
        actual = select_profile(probe_hardware(include_gpu=True, device=settings.NEWSPAPER_PADDLE_DEVICE),
            max_tiles=settings.NEWSPAPER_ADAPTIVE_MAX_TILE_BATCH,
            max_recognition=settings.NEWSPAPER_ADAPTIVE_MAX_RECOGNITION_BATCH)
        for key in ("NEWSPAPER_PADDLE_TILE_BATCH_SIZE", "NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE"):
            profile[key] = min(profile[key], actual[key])
    elif mode in {"render", "reconstruct"}:
        # A service may have a lower CPU/memory cgroup quota than the host probe.
        local = probe_hardware()
        key = "NEWSPAPER_RENDER_CONCURRENCY" if mode == "render" else "NEWSPAPER_RECONSTRUCTION_CONCURRENCY"
        profile[key] = min(profile[key], local.cpu_cores, max(1, local.ram_total_mib // 2048))
    for key, value in profile.items():
        os.environ[key] = str(value)
    os.environ["NEWSPAPER_OUTBOX_MAX_IN_FLIGHT"] = "1"
    get_settings.cache_clear()
    return get_settings()


def pending_reconstruction_exists() -> bool:
    from sqlalchemy import select
    from eureka.core.database import sync_db_context
    from eureka.newspaper.models import NewspaperJobOutbox
    from eureka.newspaper.processing import RECONSTRUCTION_JOB
    with sync_db_context() as session:
        return session.scalar(select(NewspaperJobOutbox.id).where(
            NewspaperJobOutbox.job_type == RECONSTRUCTION_JOB,
            NewspaperJobOutbox.status == "PENDING",
        ).limit(1)) is not None


def idle_disabled_stage() -> None:
    # No Celery child or model is launched for a stage the hardware plan disables.
    Path("/tmp/eureka-newspaper-stage-idle").touch()
    print("Newspaper optional CPU stage disabled by resource configuration.", flush=True)
    while True:
        time.sleep(60)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Specify gpu, control, render, reconstruct, beat, or gpu-check")
    mode = sys.argv[1]
    settings = get_settings()
    worker_mode = "gpu" if mode == "gpu-check" else mode
    if mode != "gpu-check":
        settings = apply_adaptive_profile(settings, worker_mode)
    validate_configuration(settings, worker_mode)
    if mode in {"beat", "reconstruct"} and not settings.NEWSPAPER_RECONSTRUCTION_BACKLOG:
        # Drain previously committed CPU jobs even if a smaller machine now chooses inline mode.
        if pending_reconstruction_exists():
            os.environ["NEWSPAPER_RECONSTRUCTION_DRAIN_ONLY"] = "true"
            get_settings.cache_clear()
            settings = get_settings()
    if mode == "beat":
        os.execvp("celery", ["celery", "-A", "eureka.core.celery_app.celery_app", "beat", "--loglevel=info",
                              "--schedule=/var/lib/eureka-beat/celerybeat-schedule"])
    Path("/tmp/eureka-newspaper-stage-idle").unlink(missing_ok=True)
    if mode == "render" and not settings.NEWSPAPER_RENDER_PREFETCH_PAGES:
        idle_disabled_stage()
    if mode == "reconstruct" and not (settings.NEWSPAPER_RECONSTRUCTION_BACKLOG or settings.NEWSPAPER_RECONSTRUCTION_DRAIN_ONLY):
        idle_disabled_stage()
    if worker_mode == "gpu":
        from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
        runtime = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig.from_settings(settings)).verify_gpu_runtime()
        print(f"Paddle GPU ready: {runtime.active_device}, devices={runtime.gpu_count}", flush=True)
    if mode == "gpu-check":
        return
    queue = {"gpu": "newspaper_ocr", "control": "newspaper_control", "render": "newspaper_render",
             "reconstruct": "newspaper_reconstruct"}[mode]
    concurrency = {"render": settings.NEWSPAPER_RENDER_CONCURRENCY,
                   "reconstruct": settings.NEWSPAPER_RECONSTRUCTION_CONCURRENCY}.get(mode, 1)
    # exec replaces the preflight process before Celery forks any worker child.
    argv = ["celery", "-A", "eureka.core.celery_app.celery_app", "worker", "--loglevel=info",
            "-c", str(concurrency), "--prefetch-multiplier=1", "-Q", queue]
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
