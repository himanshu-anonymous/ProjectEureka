from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.config import Settings
from eureka.newspaper import LocalNewspaperStorage, NewspaperJobOutbox, NewspaperOutboxDispatcher, NewspaperPage, NewspaperPageProcessor
from eureka.newspaper.hardware_resources import (
    HardwareSnapshot, PLAN_KEYS, pressure_reason, read_plan, runtime_tile_batch, select_profile, write_plan,
)
from test_newspaper_phase4d2_reliability import _new_sqlite_engine, _seed_sqlite_edition


def test_laptop_and_server_profiles_are_conservative_and_bounded(tmp_path):
    laptop = HardwareSnapshot(12, 7794, 1480, 4096, 3979, 75, 0.1)
    small = select_profile(laptop)
    assert small["NEWSPAPER_RENDER_PREFETCH_PAGES"] == 0
    assert small["NEWSPAPER_RECONSTRUCTION_BACKLOG"] == 0
    assert small["NEWSPAPER_PADDLE_TILE_BATCH_SIZE"] == 1
    assert small["NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE"] == 0
    server = HardwareSnapshot(32, 65536, 50000, 24576, 20000, 45, 0.1)
    large = select_profile(server)
    assert large["NEWSPAPER_RENDER_PREFETCH_PAGES"] == 4
    assert large["NEWSPAPER_RENDER_CONCURRENCY"] == 3
    assert large["NEWSPAPER_RECONSTRUCTION_BACKLOG"] == 6
    assert large["NEWSPAPER_PADDLE_TILE_BATCH_SIZE"] == 2
    assert large["NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE"] == 4
    assert select_profile(server, max_tiles=1, max_recognition=0)["NEWSPAPER_PADDLE_TILE_BATCH_SIZE"] == 1
    assert select_profile(server, max_tiles=1, max_recognition=0)["NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE"] == 0
    assert select_profile(HardwareSnapshot(64, 65536, 50000))["NEWSPAPER_RENDER_PREFETCH_PAGES"] == 0
    congested = select_profile(HardwareSnapshot(32, 65536, 3000, 24576, 2000, 70))
    assert congested["NEWSPAPER_RENDER_PREFETCH_PAGES"] == 0
    assert congested["NEWSPAPER_PADDLE_TILE_BATCH_SIZE"] == 1
    write_plan(str(tmp_path), server, large)
    assert read_plan(str(tmp_path)) == large and set(large) == set(PLAN_KEYS)


def test_pressure_governor_and_dynamic_tiles():
    cool = HardwareSnapshot(12, 7794, 5500, 4096, 3979, 74, 0.1)
    assert pressure_reason(cool, stage="gpu", model_warm=False) is None
    measured_after_model_load = HardwareSnapshot(12, 7794, 1167, 4096, 2000, 80, 0.2)
    assert pressure_reason(measured_after_model_load, stage="gpu", in_progress=True) == "low_ram_headroom"
    hot = HardwareSnapshot(12, 7794, 4000, 4096, 2000, 82, 0.2)
    assert pressure_reason(hot, stage="gpu", in_progress=True) == "gpu_temperature_high"
    assert pressure_reason(HardwareSnapshot(8, 16384, 8000), stage="gpu") == "gpu_telemetry_unavailable"
    assert runtime_tile_batch(cool, 4) == 1
    assert runtime_tile_batch(HardwareSnapshot(32, 65536, 30000, 24576, 20000, 55), 4) == 4
    assert runtime_tile_batch(HardwareSnapshot(32, 65536, 3000, 24576, 20000, 55), 4) == 1


def test_resource_pause_durably_requeues_without_exhausting_attempts(tmp_path):
    db = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "assets")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
                   NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1, NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=True)
    processor = NewspaperPageProcessor()
    dispatcher = NewspaperOutboxDispatcher()
    now = datetime.now(timezone.utc) + timedelta(seconds=1)
    with Session(db) as session:
        edition, pages, _ = _seed_sqlite_edition(session, storage, page_count=1)
        page_id, edition_id = pages[0].id, edition.id
        for repeat in range(5):
            current = now + timedelta(seconds=repeat * 31)
            published = []
            summary = dispatcher.dispatch_pending_jobs(session, settings=cfg, now=current,
                publisher=lambda job, tid: (published.append(job.id) or tid))
            assert summary.dispatched_jobs == 1
            job_id = published[0]
            request, token, early = processor.claim_page(session, page_id=page_id, job_id=job_id,
                settings=cfg, worker_id="gpu", now=current)
            assert request is not None and token is not None and early is None
            assert processor.pause_for_resources(session, page_id=page_id, edition_id=edition_id,
                job_id=job_id, claim_token=token, reason="low_ram_headroom", delay_seconds=30, now=current)
            page = session.get(NewspaperPage, page_id)
            assert page.status == "RETRY_ELIGIBLE" and page.attempt_count == 0
            assert dispatcher.dispatch_pending_jobs(session, settings=cfg, now=current + timedelta(seconds=1),
                publisher=lambda *_: pytest.fail("Dispatched during resource delay")).dispatched_jobs == 0
            session.commit()
        pending = session.scalars(select(NewspaperJobOutbox).where(NewspaperJobOutbox.status == "PENDING")).all()
        assert len(pending) == 1 and pending[0].attempts == 0


@pytest.mark.parametrize("after_model", [False, True])
def test_adaptive_task_preserves_waiting_page_under_pressure(tmp_path, monkeypatch, after_model):
    from contextlib import contextmanager
    from eureka.newspaper import tasks
    from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
    from test_newspaper_phase4d2_reliability import _make_png_bytes

    db = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "admission")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=True, NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1,
        NEWSPAPER_REQUIRE_RENDERED_IMAGE=True, NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=False,
        NEWSPAPER_WORKER_ROLE="gpu", NEWSPAPER_OCR_ENGINE="paddleocr_gpu")

    @contextmanager
    def sessions():
        with Session(db) as session:
            yield session
            session.commit()

    with sessions() as session:
        _, pages, jobs = _seed_sqlite_edition(session, storage, page_count=1)
        page_id, job_id = pages[0].id, jobs[0].id
        stored = storage.store_bytes("pages/test/sample.png", _make_png_bytes())
        page = session.get(NewspaperPage, page_id)
        page.rendered_image_key, page.rendered_image_sha256 = stored.asset_key, stored.sha256
        assert NewspaperOutboxDispatcher().dispatch_pending_jobs(session, settings=cfg,
            publisher=lambda _, task_id: task_id).dispatched_jobs == 1
    from test_newspaper_phase4d_paddle_ocr import _make_fake_pipeline, _ok_runtime_probe
    if after_model:
        engine = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(), storage=storage, settings=cfg,
            runtime_probe=_ok_runtime_probe, pipeline_factory=lambda _: _make_fake_pipeline(
                lambda _: pytest.fail("Prediction must not start after the cold-model resource check")))
        gpu_checks = iter([5500, 1100])
        def snapshot(**kwargs):
            available = next(gpu_checks) if kwargs.get("include_gpu") else 5500
            return HardwareSnapshot(12, 7794, available, 4096, 3979, 74, 0.1)
        monkeypatch.setattr(tasks, "probe_hardware", snapshot)
    else:
        engine = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(), storage=storage, settings=cfg,
            runtime_probe=lambda _: pytest.fail("Model must not load under resource pressure"))
        monkeypatch.setattr(tasks, "probe_hardware", lambda **_: HardwareSnapshot(12, 7794, 4800, 4096, 3979, 74, 0.1))
    result = tasks.process_newspaper_page_task.run(str(page_id), str(job_id), session_factory=sessions,
        storage=storage, engine=engine, settings=cfg)
    assert result["status"] == "resource_wait" and result["reason"] == "low_ram_headroom"
    with sessions() as session:
        page = session.get(NewspaperPage, page_id)
        assert page.attempt_count == 0 and page.status == "RETRY_ELIGIBLE"
        assert page.rendered_image_sha256 == stored.sha256
    monkeypatch.setattr(tasks, "probe_hardware", lambda **_: HardwareSnapshot(12, 7794, 500))
    assert tasks.dispatch_newspaper_outbox_task.run(settings=cfg, session_factory=sessions)["status"] == "resource_wait"


def test_cgroup_limits_are_respected(monkeypatch):
    from eureka.newspaper import hardware_resources as hardware
    files = {"/proc/meminfo": "MemTotal: 33554432 kB\nMemAvailable: 25165824 kB\n",
             "/sys/fs/cgroup/memory.max": str(8 * 1024**3),
             "/sys/fs/cgroup/memory.current": str(6 * 1024**3),
             "/sys/fs/cgroup/cpu.max": "150000 100000"}
    monkeypatch.setattr(hardware, "_read", files.get)
    monkeypatch.setattr(hardware.os, "cpu_count", lambda: 32)
    assert hardware._linux_memory() == (8192, 2048)
    assert hardware._cpu_count() == 1


def test_gpu_memory_error_reduces_tile_ceiling_without_new_model(monkeypatch):
    from eureka.newspaper import hardware_resources as hardware
    from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
    from eureka.newspaper.ocr.base import RetryableOCRError
    from test_newspaper_phase4d_paddle_ocr import _FakeImage, _make_fake_pipeline, _make_request, _ok_runtime_probe

    snapshot = HardwareSnapshot(32, 65536, 30000, 24576, 20000, 55, 0.1)
    monkeypatch.setattr(hardware, "probe_hardware", lambda **_: snapshot)
    cfg = Settings(NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=True)
    calls, loaded = [], []

    def predict(images):
        count = len(images) if isinstance(images, list) else 1
        calls.append(count)
        if count > 1:
            raise MemoryError("simulated GPU out of memory")
        return [{"res": {"rec_texts": ["मराठी"], "rec_scores": [0.95], "rec_boxes": [[8, 8, 30, 18]]}}]

    def factory(_):
        loaded.append(True)
        return _make_fake_pipeline(predict)

    engine = PaddleOCRGPUEngine(settings=cfg, config=PaddleOCRGPUConfig(tile_batch_size=2,
        tile_trigger_max_side_px=80, tile_max_width_px=64, tile_max_height_px=64,
        tile_overlap_x_px=8, tile_overlap_y_px=8, save_extraction_evidence=False),
        payload_loader=lambda _: (b"mock", "image/png"), runtime_probe=_ok_runtime_probe,
        pipeline_factory=factory, image_decoder=lambda _: _FakeImage(120, 100))
    with pytest.raises(RetryableOCRError):
        engine.infer_page(_make_request())
    engine.infer_page(_make_request())
    assert calls == [2, 1, 1, 1, 1]
    assert len(loaded) == 1
