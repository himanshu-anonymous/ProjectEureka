from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from eureka.core.config import Settings
from eureka.newspaper import (
    LocalNewspaperStorage, NewspaperJobOutbox, NewspaperOutboxDispatcher,
    NewspaperPage, NewspaperPageProcessor, NewspaperPageRenderer, PDFRenderConfig,
    recover_expired_leases_and_dispatches,
)
from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
from eureka.newspaper.processing import RECONSTRUCTION_JOB, RECONSTRUCTION_WORKER_PREFIX, RENDER_WORKER_PREFIX
from eureka.newspaper.models import NewspaperEdition, NewspaperPublication
from eureka.newspaper.tasks import (
    prepare_newspaper_page_task, process_newspaper_page_task, reconstruct_newspaper_page_task,
)
from test_newspaper_phase4d2_reliability import _CountingStubRenderBackend, _new_sqlite_engine, _seed_sqlite_edition, pg16_engine
from test_newspaper_phase4d_paddle_ocr import _FakeImage, _make_fake_pipeline, _ok_runtime_probe


@pytest.fixture(params=["sqlite", "postgres"])
def optimized_db(request):
    if request.param == "sqlite":
        db = _new_sqlite_engine()
        try:
            yield db
        finally:
            db.dispose()
        return
    import uuid
    engine = request.getfixturevalue("pg16_engine")
    # Use a unique, transaction-local schema in the explicitly disposable database.
    # The outer transaction rolls back schema and all test rows after the test.
    with engine.connect() as connection:
        transaction = connection.begin()
        schema = f"newspaper_opt_{uuid.uuid4().hex}"
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        NewspaperPublication.metadata.create_all(connection, tables=[NewspaperPublication.__table__,
            NewspaperEdition.__table__, NewspaperPage.__table__, NewspaperJobOutbox.__table__])
        try:
            yield connection
        finally:
            transaction.rollback()


def test_optimized_stages_keep_capacity_and_preserve_page_text(tmp_path, monkeypatch, optimized_db):
    db = optimized_db
    storage = LocalNewspaperStorage(tmp_path / "assets")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
                   NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1, NEWSPAPER_RENDER_PREFETCH_PAGES=1,
                   NEWSPAPER_RECONSTRUCTION_BACKLOG=2, NEWSPAPER_REQUIRE_RENDERED_IMAGE=True,
                   NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=False, NEWSPAPER_WORKER_ROLE="gpu")
    render_cfg = cfg.model_copy(update={"NEWSPAPER_WORKER_ROLE": "render"})
    reconstruct_cfg = cfg.model_copy(update={"NEWSPAPER_WORKER_ROLE": "reconstruct"})

    @contextmanager
    def sessions():
        with Session(db) as session:
            yield session
            session.commit()

    with sessions() as session:
        _, pages, jobs = _seed_sqlite_edition(session, storage, page_count=3)
        ids = [page.id for page in pages]
        jobs[-1].available_at = datetime.now(timezone.utc) + timedelta(hours=1)

    backend = _CountingStubRenderBackend()
    renderer = NewspaperPageRenderer(backend=backend, config=PDFRenderConfig())
    processor = NewspaperPageProcessor()
    dispatcher = NewspaperOutboxDispatcher()
    published = []

    def publish(job, task_id):
        published.append((job.page_id, job.id))
        return task_id

    def dispatch():
        with sessions() as session:
            return dispatcher.dispatch_pending_jobs(session, publisher=publish, settings=cfg)

    def render():
        return prepare_newspaper_page_task.run(session_factory=sessions, storage=storage,
            renderer=renderer, settings=render_cfg)

    def reconstruct():
        return reconstruct_newspaper_page_task.run(session_factory=sessions, storage=storage,
                                                   settings=reconstruct_cfg)

    def fake_predict(_image):
        return [{"res": {"rec_texts": ["मराठी परीक्षण"], "rec_scores": [0.97],
                         "rec_boxes": [[10, 10, 80, 30]]}}]

    gpu_engine = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(save_extraction_evidence=False), storage=storage,
        runtime_probe=_ok_runtime_probe, pipeline_factory=lambda _: _make_fake_pipeline(fake_predict),
        image_decoder=lambda _: _FakeImage(120, 180))
    gpu_engine.ensure_initialized()
    # Dedicated reconstruction must never initialize Paddle or probe a GPU.
    monkeypatch.setattr(PaddleOCRGPUEngine, "verify_gpu_runtime", lambda self: pytest.fail("CPU stage used GPU"))

    assert dispatch().dispatched_jobs == 0
    assert render()["status"] == "prepared"
    assert render()["status"] == "idle"  # bounded prepared buffer
    assert dispatch().dispatched_jobs == 1
    page_id, job_id = published[-1]
    assert page_id == ids[0]
    assert render()["status"] == "prepared"  # CPU prepares page 2 while GPU page 1 is dispatched
    assert dispatch().dispatched_jobs == 0  # prior GPU dispatch still owns capacity
    gpu = process_newspaper_page_task.run(str(page_id), str(job_id), session_factory=sessions,
                engine=gpu_engine, renderer=renderer, storage=storage, settings=cfg)
    assert gpu["status"] == "reconstruction_pending"
    with sessions() as session:
        blocked_cfg = cfg.model_copy(update={"NEWSPAPER_RECONSTRUCTION_BACKLOG": 1})
        assert dispatcher.dispatch_pending_jobs(session, publisher=publish, settings=blocked_cfg).dispatched_jobs == 0
    assert process_newspaper_page_task.run(str(page_id), str(job_id), session_factory=sessions,
                engine=gpu_engine, renderer=renderer, storage=storage, settings=cfg)["status"] == "skipped"
    assert dispatch().dispatched_jobs == 1  # GPU can start page 2 before CPU finishes page 1
    second_page, second_job = published[-1]
    assert second_page == ids[1]
    assert reconstruct()["status"] == "completed"
    assert process_newspaper_page_task.run(str(second_page), str(second_job), session_factory=sessions,
        engine=gpu_engine, renderer=renderer, storage=storage, settings=cfg)["status"] == "reconstruction_pending"
    assert reconstruct()["status"] == "completed"
    assert render()["status"] == "idle"  # future upload remains untouched
    with sessions() as session:
        for id_ in ids[:2]:
            page = session.get(NewspaperPage, id_)
            assert page.status == "COMPLETED" and page.ocr_text == "मराठी परीक्षण"
            assert page.attempt_count == 1 and page.ocr_engine == "paddleocr_gpu"
            assert storage.verify_integrity(page.rendered_image_key, page.rendered_image_sha256)
        assert session.get(NewspaperPage, ids[2]).status == "PENDING"
        for job in session.scalars(select(NewspaperJobOutbox).where(NewspaperJobOutbox.job_type == RECONSTRUCTION_JOB)):
            assert job.status == "PROCESSED" and "inference" not in job.payload
    assert backend.calls == [1, 2]


def test_expired_cpu_stage_lease_requeues_without_losing_page(tmp_path):
    db = _new_sqlite_engine()
    store = LocalNewspaperStorage(tmp_path / "retry")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(store.root_dir),
                   NEWSPAPER_RENDER_PREFETCH_PAGES=1, NEWSPAPER_OCR_LEASE_SECONDS=30)
    processor = NewspaperPageProcessor()
    start = datetime.now(timezone.utc) + timedelta(seconds=1)
    with Session(db) as session:
        _, pages, _ = _seed_sqlite_edition(session, store, page_count=1)
        page_id = pages[0].id
        request, token, _ = processor.claim_render_prefetch(session,
            worker_id=RENDER_WORKER_PREFIX + "test", settings=cfg, now=start)
        assert request is not None and token is not None
        session.commit()
        recovery = recover_expired_leases_and_dispatches(session, settings=cfg, now=start + timedelta(seconds=31))
        assert recovery.expired_leases_requeued == 1
        assert session.get(NewspaperPage, page_id).status == "RETRY_ELIGIBLE"
        assert not processor.finish_render_prefetch(session, page_id=page_id, claim_token=token,
                                                     now=start + timedelta(seconds=31))
        session.commit()
        request, _, _ = processor.claim_render_prefetch(session,
            worker_id=RENDER_WORKER_PREFIX + "replacement", settings=cfg, now=start + timedelta(seconds=32))
        assert request is not None and request.page_id == page_id



def test_reconstruction_crash_releases_capacity_and_requeues_inference(tmp_path):
    db = _new_sqlite_engine()
    store = LocalNewspaperStorage(tmp_path / "recover")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(store.root_dir),
                   NEWSPAPER_RECONSTRUCTION_BACKLOG=1, NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1,
                   NEWSPAPER_OCR_LEASE_SECONDS=30)
    processor = NewspaperPageProcessor()
    start = datetime.now(timezone.utc) + timedelta(seconds=1)
    with Session(db) as session:
        edition, pages, jobs = _seed_sqlite_edition(session, store, page_count=1)
        page_id, edition_id, job_id = pages[0].id, edition.id, jobs[0].id
        asset = store.store_bytes("pages/test/image.png", b"verified image")
        page = session.get(NewspaperPage, page_id)
        page.rendered_image_key, page.rendered_image_sha256 = asset.asset_key, asset.sha256
        session.flush()
        request, token, _ = processor.claim_page(session, page_id=page_id, worker_id="gpu", job_id=job_id,
                                                  settings=cfg, now=start)
        assert processor.handoff_reconstruction(session, page_id=page_id, edition_id=edition_id,
             claim_token=token, job_id=job_id, inference_payload={"private": "raw result"}, now=start)
        session.commit()
        request, cpu_token, cpu_job, _ = processor.claim_reconstruction(session,
             worker_id=RECONSTRUCTION_WORKER_PREFIX + "test", settings=cfg, now=start)
        assert request is not None and cpu_token is not None
        session.commit()
        recovery = recover_expired_leases_and_dispatches(session, settings=cfg, now=start + timedelta(seconds=31))
        assert recovery.expired_leases_requeued == 1
        assert session.get(NewspaperJobOutbox, cpu_job).payload == {"page_id": str(page_id)}
        assert session.get(NewspaperPage, page_id).status == "RETRY_ELIGIBLE"
        assert NewspaperOutboxDispatcher().dispatch_pending_jobs(session, settings=cfg,
            publisher=lambda _, task_id: task_id, now=start + timedelta(seconds=32)).dispatched_jobs == 1


def test_optimized_direct_upload_and_sftp_reach_reader(tmp_path, optimized_db):
    from datetime import date
    import os
    import uuid
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    from eureka.models.enums import UserRole
    from eureka.newspaper.sftp_adapter import (
        LocalSFTPSimulatorTransport, SFTPConnectionConfig, format_openssh_known_hosts_line,
    )
    from eureka.newspaper.tasks import poll_newspaper_sftp_task
    from test_newspaper_phase4d2_reliability import _make_synthetic_pdf
    from test_newspaper_phase4e_api import _auth_headers, _build_mounted_test_app
    from test_newspaper_phase6b_production import verify_edition

    if optimized_db.dialect.name != "postgresql":
        pytest.skip("Reader API acceptance uses PostgreSQL")
    storage = LocalNewspaperStorage(tmp_path / "private")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
                   NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1, NEWSPAPER_RENDER_PREFETCH_PAGES=2,
                   NEWSPAPER_RECONSTRUCTION_BACKLOG=2, NEWSPAPER_REQUIRE_RENDERED_IMAGE=True,
                   NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=False, NEWSPAPER_WORKER_ROLE="gpu")
    session_local = sessionmaker(bind=optimized_db, expire_on_commit=False)

    @contextmanager
    def sessions():
        with session_local.begin() as session:
            yield session

    api = TestClient(_build_mounted_test_app(session_local, cfg, storage),
                     headers=_auth_headers(UserRole.DG_STATE_ADMIN))
    day = date(2026, 12, 23)
    region = f"pune-optimized-{uuid.uuid4().hex[:8]}"
    pdf = _make_synthetic_pdf(2)
    direct = api.post("/api/v1/newspaper/editions/upload", data={
        "publication_code": "lokmat", "publication_name": "Lokmat", "edition_code": region,
        "publish_date": day.isoformat(),
    }, files={"file": ("issue.pdf", pdf, "application/pdf")})
    assert direct.status_code == 202, direct.text
    direct_id = uuid.UUID(direct.json()["edition_id"])
    feed = tmp_path / "sftp"
    outbound = feed / "outbound"
    outbound.mkdir(parents=True)
    incoming = outbound / f"loksatta__{region}__{day.isoformat()}.pdf"
    incoming.write_bytes(pdf)
    modified = (datetime.now(timezone.utc) - timedelta(minutes=2)).timestamp()
    os.utime(incoming, (modified, modified))
    host_key = b"test-optimization-host"
    known = tmp_path / "known_hosts"
    known.write_text(format_openssh_known_hosts_line("sftp.test", 2222, host_key) + "\n")
    key = tmp_path / "id_ed25519"
    key.write_text("SIMULATED_KEY")
    sftp = SFTPConnectionConfig(host="sftp.test", port=2222, username="pull", known_hosts_path=str(known),
                               private_key_path=str(key), stability_recheck_delay_seconds=0)
    acquired = poll_newspaper_sftp_task.run(session_factory=sessions, storage=storage, sftp_config=sftp,
        transport=LocalSFTPSimulatorTransport(feed, sftp, server_host_key_bytes=host_key),
        settings=cfg.model_copy(update={"NEWSPAPER_SFTP_ENABLED": True, "NEWSPAPER_WORKER_ROLE": "control"}))
    assert acquired["acquired"] == 1 and acquired["failed"] == 0
    with sessions() as session:
        sftp_id = session.scalar(select(NewspaperEdition.id).where(NewspaperEdition.source_type == "sftp_pull"))
    renderer = NewspaperPageRenderer(backend=_CountingStubRenderBackend(), config=PDFRenderConfig())
    gpu = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(save_extraction_evidence=False), storage=storage,
        runtime_probe=_ok_runtime_probe, image_decoder=lambda _: _FakeImage(120, 180),
        pipeline_factory=lambda _: _make_fake_pipeline(lambda _image: [
            {"res": {"rec_texts": ["मराठी वृत्तपत्र परीक्षण"], "rec_scores": [0.97], "rec_boxes": [[10, 10, 90, 30]]}},
        ]))
    rendered = cfg.model_copy(update={"NEWSPAPER_WORKER_ROLE": "render"})
    reconstructed = cfg.model_copy(update={"NEWSPAPER_WORKER_ROLE": "reconstruct"})
    for _ in range(4):
        assert prepare_newspaper_page_task.run(session_factory=sessions, storage=storage, renderer=renderer,
                                              settings=rendered)["status"] == "prepared"
        dispatched = []
        with sessions() as session:
            assert NewspaperOutboxDispatcher().dispatch_pending_jobs(session, settings=cfg,
                publisher=lambda job, task_id: (dispatched.append((job.page_id, job.id)) or task_id)).dispatched_jobs == 1
        page_id, job_id = dispatched[0]
        assert process_newspaper_page_task.run(str(page_id), str(job_id), session_factory=sessions,
            engine=gpu, renderer=renderer, storage=storage, settings=cfg)["status"] == "reconstruction_pending"
        assert reconstruct_newspaper_page_task.run(session_factory=sessions, storage=storage,
                                                   settings=reconstructed)["status"] == "completed"
    for edition, source in [(direct_id, "direct_upload"), (sftp_id, "sftp_pull")]:
        evidence = verify_edition(api, edition, source, 1)
        assert evidence["pages"] == evidence["ocr_pages"] == evidence["marathi_ocr_pages"] == 2


def test_parallel_render_claims_respect_shared_capacity(pg16_engine, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import uuid
    from sqlalchemy import create_engine

    # Isolate committed rows in a unique schema on the verified disposable PG database.
    schema = f"newspaper_opt_parallel_{uuid.uuid4().hex}"
    with pg16_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(pg16_engine.url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        NewspaperPublication.metadata.create_all(engine, tables=[NewspaperPublication.__table__,
            NewspaperEdition.__table__, NewspaperPage.__table__, NewspaperJobOutbox.__table__])
        storage = LocalNewspaperStorage(tmp_path / "parallel")
        cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
                       NEWSPAPER_RENDER_PREFETCH_PAGES=2, NEWSPAPER_RENDER_CONCURRENCY=2,
                       NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1)
        with Session(engine) as session:
            _seed_sqlite_edition(session, storage, page_count=5)
        barrier = Barrier(4)

        def claim(index):
            with Session(engine) as session:
                barrier.wait(timeout=10)
                request, _, _ = NewspaperPageProcessor().claim_render_prefetch(session,
                    worker_id=RENDER_WORKER_PREFIX + str(index), settings=cfg)
                session.commit()
                return request.page_id if request else None

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(claim, range(4)))
        claimed = [item for item in results if item is not None]
        assert len(claimed) == len(set(claimed)) == 2
        with Session(engine) as session:
            assert session.query(NewspaperPage).filter_by(status="PROCESSING").count() == 2
            assert session.query(NewspaperPage).filter_by(status="PENDING").count() == 3
            assert session.query(NewspaperJobOutbox).filter_by(status="PENDING").count() == 5
    finally:
        engine.dispose()
        with pg16_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
