"""Server deployment and rendering acceptance with injected OCR; never run inference locally."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from zipfile import ZipFile

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from fastapi.testclient import TestClient

from eureka.core.config import Settings
from eureka.models.enums import UserRole
from eureka.newspaper.enums import NewspaperExtractionMethod
from eureka.newspaper.models import NewspaperEdition, NewspaperJobOutbox, NewspaperPage
from eureka.newspaper.ocr.base import BaseOCREngine, NonRetryableOCRError, OCRPageResult
from eureka.newspaper.processing import NewspaperPageProcessor
from eureka.newspaper.production_worker import validate_configuration
from eureka.newspaper.storage import LocalNewspaperStorage
from eureka.newspaper.tasks import poll_newspaper_sftp_task, process_newspaper_page_task
from eureka.newspaper.sftp_adapter import (
    LocalSFTPSimulatorTransport, SFTPConnectionConfig, format_openssh_known_hosts_line,
)
from test_newspaper_phase4d_integration import pg16_engine
from test_newspaper_phase4e_api import _auth_headers, _build_mounted_test_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))
from verify_newspaper_production import verify_edition


def production_settings(tmp_path, **overrides):
    values = dict(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_CONTROL_QUEUE_ENABLED=True,
        NEWSPAPER_REQUIRE_RENDERED_IMAGE=True,
        NEWSPAPER_STORAGE_ROOT=str(tmp_path),
        NEWSPAPER_WORKER_ROLE="gpu",
        NEWSPAPER_OCR_ENGINE="paddleocr_gpu",
    )
    values.update(overrides)
    return Settings(**values)


def test_gpu_entrypoint_config_requires_rendering_and_private_compute(tmp_path):
    validate_configuration(production_settings(tmp_path), "gpu")
    for changes in (
        {"NEWSPAPER_PDF_RENDER_ENABLED": False},
        {"NEWSPAPER_REQUIRE_RENDERED_IMAGE": False},
        {"NEWSPAPER_OCR_EXTERNAL_ENABLED": True},
        {"NEWSPAPER_CONTROL_QUEUE_ENABLED": False},
        {"NEWSPAPER_OCR_ENGINE": "mock"},
        {"NEWSPAPER_WORKER_ROLE": "non_gpu"},
    ):
        with pytest.raises((RuntimeError, NonRetryableOCRError)):
            validate_configuration(production_settings(tmp_path, **changes), "gpu")


def test_production_sftp_scheduling_and_control_routes():
    env = dict(os.environ, NEWSPAPER_PIPELINE_ENABLED="true", NEWSPAPER_SFTP_ENABLED="true",
               NEWSPAPER_CONTROL_QUEUE_ENABLED="true")
    code = """import json
from eureka.core.celery_app import celery_app
from eureka.newspaper.tasks import poll_newspaper_sftp_task, process_newspaper_page_task
print(json.dumps({'schedule':celery_app.conf.beat_schedule,
                  'routes':celery_app.conf.task_routes,
                  'sftp_queue':poll_newspaper_sftp_task.queue,
                  'ocr_queue':process_newspaper_page_task.queue}))
"""
    output = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)
    conf = json.loads(output.splitlines()[-1])
    assert conf["sftp_queue"] == "newspaper_control"
    assert conf["ocr_queue"] == "newspaper_ocr"
    assert conf["schedule"]["poll-newspaper-sftp"]["options"]["queue"] == "newspaper_control"
    assert conf["schedule"]["dispatch-newspaper-outbox-every-5s"]["options"]["queue"] == "newspaper_control"
    assert conf["schedule"]["recover-newspaper-leases-every-30s"]["options"]["queue"] == "newspaper_control"


def make_issue(extension):
    Image = pytest.importorskip("PIL.Image")
    pages = [Image.new("RGB", (144, 192), color=color) for color in ("red", "blue")]
    out = BytesIO()
    if extension == "pdf":
        pytest.importorskip("pypdfium2")
        pages[0].save(out, format="PDF", resolution=72, save_all=True, append_images=pages[1:])
    else:
        with ZipFile(out, "w") as archive:
            for n, image in enumerate(pages, 1):
                png = BytesIO()
                image.save(png, format="PNG")
                archive.writestr(f"page-{n:02d}.png", png.getvalue())
    for image in pages:
        image.close()
    return out.getvalue()


class InjectedOCR(BaseOCREngine):
    """Test double validates image bytes delivered to the engine; never imports Paddle."""
    def __init__(self, storage):
        self.storage = storage
        self.calls = []

    def process_page(self, request):
        assert request.rendered_image_key and request.rendered_image_sha256
        assert self.storage.verify_integrity(request.rendered_image_key, request.rendered_image_sha256)
        self.calls.append(request.page_number)
        return OCRPageResult(engine_name="paddleocr_gpu", engine_version="test-double",
                             extraction_method=NewspaperExtractionMethod.OCR,
                             extracted_text="मराठी वृत्तपत्र परीक्षण", confidence=0.9)


@pytest.mark.parametrize("extension", ["pdf", "zip"])
def test_officer_and_sftp_render_every_page_before_ocr(pg16_engine, tmp_path, extension):
    root = tmp_path / "private"
    root.mkdir()
    cfg = production_settings(root, NEWSPAPER_RENDER_DPI=144)
    storage = LocalNewspaperStorage(root)
    sessions = sessionmaker(bind=pg16_engine, expire_on_commit=False)

    @contextmanager
    def db_context():
        with sessions.begin() as session:
            yield session

    api = TestClient(_build_mounted_test_app(sessions, cfg, storage),
                     headers=_auth_headers(UserRole.DG_STATE_ADMIN))
    payload = make_issue(extension)
    day = date(2026, 12, 13)
    variant = f"mumbai-city-phase6b-{uuid.uuid4().hex[:8]}"
    direct = api.post("/api/v1/newspaper/editions/upload",
                      data={"publication_code": "lokmat", "publication_name": "Lokmat",
                            "edition_code": variant, "publish_date": day.isoformat()},
                      files={"file": (f"test.{extension}", payload,
                                      "application/pdf" if extension == "pdf" else "application/zip")})
    assert direct.status_code == 202, direct.text
    direct_id = uuid.UUID(direct.json()["edition_id"])

    feed = tmp_path / "feed"
    outbound = feed / "outbound"
    outbound.mkdir(parents=True)
    file = outbound / f"loksatta__{variant}__{day.isoformat()}.{extension}"
    file.write_bytes(payload)
    modified = (datetime.now(timezone.utc) - timedelta(minutes=2)).timestamp()
    os.utime(file, (modified, modified))
    host_key = b"phase6b-pinned-simulator-host"
    known = tmp_path / "known_hosts"
    known.write_text(format_openssh_known_hosts_line("sftp.test", 2222, host_key) + "\n")
    key = tmp_path / "id_ed25519"
    key.write_text("SIMULATED_KEY")
    sftp = SFTPConnectionConfig(host="sftp.test", port=2222, username="pull",
                               known_hosts_path=str(known), private_key_path=str(key),
                               stability_recheck_delay_seconds=0)
    sftp_cfg = cfg.model_copy(update={"NEWSPAPER_SFTP_ENABLED": True})
    acquired = poll_newspaper_sftp_task.run(
        session_factory=db_context, storage=storage, sftp_config=sftp,
        transport=LocalSFTPSimulatorTransport(feed, sftp, server_host_key_bytes=host_key), settings=sftp_cfg)
    assert acquired["acquired"] == 1 and acquired["failed"] == 0
    with sessions() as db:
        sftp_id = db.scalar(select(NewspaperEdition.id).where(
            NewspaperEdition.edition_code == variant, NewspaperEdition.source_type == "sftp_pull"))
        jobs = db.execute(select(NewspaperJobOutbox.id, NewspaperPage.id)
                          .join(NewspaperPage, NewspaperJobOutbox.page_id == NewspaperPage.id)
                          .where(NewspaperPage.edition_id.in_([direct_id, sftp_id]))).all()
    assert len(jobs) == 4
    engine = InjectedOCR(storage)
    for job, page in jobs:
        outcome = process_newspaper_page_task.run(
            str(page), job_id=str(job), session_factory=db_context, storage=storage, engine=engine, settings=cfg)
        assert outcome["status"] == "completed", outcome
    assert sorted(engine.calls) == [1, 1, 2, 2]
    for edition, source in [(direct_id, "direct_upload"), (sftp_id, "sftp_pull")]:
        evidence = verify_edition(api, edition, source, 1)
        assert evidence["pages"] == evidence["ocr_pages"] == evidence["marathi_ocr_pages"] == 2


def test_missing_page_render_cannot_complete_native_or_ocr(tmp_path):
    from eureka.newspaper.ocr.base import PageProcessingRequest
    from hashlib import sha256
    storage = LocalNewspaperStorage(tmp_path)
    payload = b"test source"
    digest = sha256(payload).hexdigest()
    key = "originals/lokmat/2026/12/13/mumbai-city/source-test.pdf"
    storage.store_bytes(key, payload, expected_sha256=digest)
    req = PageProcessingRequest(edition_id=uuid.uuid4(), page_id=uuid.uuid4(), page_number=1,
                                publication_code="lokmat", edition_code="mumbai-city",
                                publish_date=date(2026, 12, 13), original_asset_key=key,
                                original_sha256=digest)
    engine = InjectedOCR(storage)
    with pytest.raises(NonRetryableOCRError, match="verified rendered page image"):
        NewspaperPageProcessor().execute_page_extraction(storage, req, engine,
                                                         settings=production_settings(tmp_path))
    assert engine.calls == []
