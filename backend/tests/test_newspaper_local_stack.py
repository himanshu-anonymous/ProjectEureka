"""Opt-in acceptance over real HTTP, Redis, Celery Beat, workers, PostgreSQL and SFTP.

Run only against the disposable loopback database and broker documented in the runbook.
The worker uses the existing, explicitly marked deterministic mock for scanned pages.
No OCR inference or external service is called.
"""
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.parse import urlparse

import httpx
import pytest
from celery import Celery
from jose import jwt
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eureka.newspaper.models import NewspaperEdition, NewspaperJobOutbox, NewspaperPage
from test_newspaper_phase4d1_sftp_live import (
    LoopbackSFTPServer, LoopbackSFTPState, _generate_ed25519_keypair, _write_known_hosts, _write_remote_file,
)
from test_newspaper_phase6b_production import make_issue

BACKEND = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.getenv("EUREKA_LOCAL_STACK_TEST") != "1",
                                reason="Requires opt-in isolated local acceptance services")


def native_pdf():
    """Create a valid PDF with a real searchable text layer and a physical page."""
    lines = ["Local acceptance integration verifies the newspaper processing workflow.",
             "The authorized officer publishes a document and searches its extracted text.",
             "The independent worker renders each page and records a durable result."]
    stream = ("BT /F1 12 Tf 40 250 Td 16 TL " + " T* ".join(f"({line}) Tj" for line in lines) + " ET").encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 300] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    result = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(result))
        result.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(result)
    result.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    result.extend(b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:]))
    result.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(result)


def start_process(stack, args, env, cwd, logfile):
    log = stack.enter_context(logfile.open("w", encoding="utf-8"))
    process = subprocess.Popen(args, env=env, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)

    def stop():
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)

    stack.callback(stop)
    return process


def wait_until(predicate, processes, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for process, logfile in processes:
            if process.poll() is not None:
                pytest.fail(f"Process {logfile.name} exited: inspect {logfile}")
        result = predicate()
        if result:
            return result
        time.sleep(1)
    pytest.fail("Live acceptance timed out; inspect the process logs in the test directory")


def test_full_local_stack(tmp_path, monkeypatch):
    database_url = os.environ["EUREKA_LOCAL_STACK_DB_URL"]
    parsed = urlparse(database_url)
    assert parsed.hostname == "127.0.0.1" and parsed.port == 5433
    assert parsed.path == "/eureka_acceptance_live", "Use the dedicated disposable acceptance database"
    broker = "redis://127.0.0.1:6381/2"
    result_backend = "redis://127.0.0.1:6381/3"
    # Celery gives inherited environment values precedence over constructor arguments.
    monkeypatch.setenv("CELERY_BROKER_URL", broker)
    monkeypatch.setenv("CELERY_RESULT_BACKEND", result_backend)
    storage = tmp_path / "assets"
    storage.mkdir()
    publish_date = "2026-12-22"
    secret = secrets.token_hex(32)
    frontend_dir = Path(os.environ["EUREKA_LOCAL_STACK_FRONTEND_DIR"])
    assert (frontend_dir / ".next" / "BUILD_ID").is_file(), "Build the isolated frontend for acceptance first"
    api_origin = "http://127.0.0.1:8546"
    frontend_origin = "http://127.0.0.1:3546"
    feed = tmp_path / "feed"
    host_key = _generate_ed25519_keypair(tmp_path / "host_key")
    client_path = tmp_path / "client_key"
    client_key = _generate_ed25519_keypair(client_path)
    _write_remote_file(feed / "outbound" / f"loksatta__mumbai-city__{publish_date}.zip",
                       make_issue("zip"), mtime=time.time() - 120)
    state = LoopbackSFTPState(root_dir=feed, host_key=host_key, expected_password=None,
                              expected_client_key_bytes=client_key.asbytes(), allowed_auth_methods="publickey")

    def headers(role, district=None):
        token = jwt.encode({"sub": "local-acceptance", "role": role, "district_code": district,
                            "exp": datetime.now(timezone.utc) + timedelta(minutes=20)}, secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    admin = headers("DG State Admin")
    collector = headers("District Collector", "MH-01")
    other_district = headers("DIO Desk", "MH-07")
    # MCC verifies its own session before serving the page. The proxy also
    # needs the independently signed backend token when bridging is disabled.
    frontend_secret = secrets.token_hex(32)
    session = jwt.encode({
        "sub": "local-acceptance",
        "iss": "maha-command-center",
        "aud": "maha-gov-officers",
        "user": {"username": "local-acceptance", "role": "dg_admin"},
        "exp": datetime.now(timezone.utc) + timedelta(minutes=20),
    }, frontend_secret, algorithm="HS256")
    cookie = f"maha_auth_token={session}; maha_backend_token=" + admin["Authorization"].split(" ", 1)[1]
    browser_headers = {"Cookie": cookie, "Origin": frontend_origin}

    with ExitStack() as stack:
        sftp = stack.enter_context(LoopbackSFTPServer(state))
        known_hosts = _write_known_hosts(tmp_path / "known_hosts", sftp.host, sftp.port, [host_key])
        env = dict(os.environ, DATABASE_URL=database_url, ENVIRONMENT="production", JWT_SECRET_KEY=secret, CORS_ALLOWED_ORIGINS="",
                   ALLOW_SQLITE_FALLBACK="false", NEO4J_URI="bolt://127.0.0.1:1",
                   CELERY_BROKER_URL=broker, CELERY_RESULT_BACKEND=result_backend,
                   REDIS_URL=broker, CELERY_TASK_ALWAYS_EAGER="false", NEWSPAPER_PIPELINE_ENABLED="true",
                   NEWSPAPER_STORAGE_ROOT=str(storage), NEWSPAPER_CONTROL_QUEUE_ENABLED="true",
                   NEWSPAPER_REQUIRE_RENDERED_IMAGE="true", NEWSPAPER_PDF_RENDER_ENABLED="true",
                   NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED="true", NEWSPAPER_RENDER_DPI="144",
                   NEWSPAPER_OCR_EXTERNAL_ENABLED="false", NEWSPAPER_SFTP_ENABLED="true",
                   NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS="15", NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS="2",
                   NEWSPAPER_SFTP_HOST=sftp.host, NEWSPAPER_SFTP_PORT=str(sftp.port),
                   NEWSPAPER_SFTP_USERNAME=state.expected_username, NEWSPAPER_SFTP_REMOTE_DIR="/outbound",
                   NEWSPAPER_SFTP_PRIVATE_KEY_PATH=str(client_path), NEWSPAPER_SFTP_KNOWN_HOSTS_PATH=str(known_hosts),
                   NEWSPAPER_SFTP_MIN_FILE_STABILITY_SECONDS="5", PYTHONUNBUFFERED="1")
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)
        processes = []

        def launch(name, args, changes=None, cwd=BACKEND):
            logfile = tmp_path / f"{name}.log"
            proc = start_process(stack, args, dict(env, **(changes or {})), cwd, logfile)
            processes.append((proc, logfile))

        python = sys.executable
        celery = [python, "-m", "celery", "-A", "eureka.core.celery_app.celery_app"]
        launch("api", [python, "-m", "uvicorn", "eureka.api.main:app", "--host", "127.0.0.1", "--port", "8546"])
        launch("control", [*celery, "worker", "--pool=solo", "-c", "1", "-Q", "newspaper_control", "-n", "control@%h", "-l", "INFO"],
               {"NEWSPAPER_WORKER_ROLE": "control"})
        launch("ocr-test", [*celery, "worker", "--pool=solo", "-c", "1", "-Q", "newspaper_ocr", "-n", "ocr-test@%h", "-l", "INFO"],
               {"ENVIRONMENT": "test", "NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_OCR_ENGINE": "mock", "NEWSPAPER_SFTP_ENABLED": "false"})
        launch("beat", [*celery, "beat", "-l", "INFO", "--schedule", str(tmp_path / "beat-state")])
        launch("frontend", ["node", str(frontend_dir / "node_modules/next/dist/bin/next"), "start", "--hostname", "127.0.0.1", "--port", "3546"],
               {"BACKEND_URL": api_origin, "JWT_SECRET": frontend_secret,
                "NEWSPAPER_INTEGRATION_ENABLED": "true", "NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED": "false"}, frontend_dir)

        api = stack.enter_context(httpx.Client(base_url=api_origin, timeout=30, trust_env=False))
        web = stack.enter_context(httpx.Client(base_url=frontend_origin, timeout=30, trust_env=False))
        engine = create_engine(database_url)
        stack.callback(engine.dispose)
        prefix = "/api/newspaper"

        def responsive(client, path):
            try:
                return client.get(path, headers=admin).status_code == 200
            except httpx.TransportError:
                return False

        wait_until(lambda: responsive(api, "/api/v1/newspaper/publications"), processes, 150)
        wait_until(lambda: responsive(web, prefix + "/publications"), processes, 150)
        assert web.get("/newspaper").status_code == 307
        assert web.get("/newspaper", headers=browser_headers).status_code == 200
        assert api.post("/api/v1/auth/token", json={"username": "attack", "role": "DG State Admin"}).status_code == 404
        preflight = api.options("/api/v1/newspaper/publications", headers={
            "Origin": "https://untrusted.example", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        })
        assert preflight.status_code == 400 and "access-control-allow-origin" not in preflight.headers
        assert web.get(prefix + "/publications").status_code == 401
        assert api.get("/api/v1/newspaper/publications", headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert web.get(prefix + "/operations", headers=browser_headers).json()["can_manage"] is True
        assert web.get(prefix + "/operations", headers=collector).json() == {"can_manage": False}

        def upload(pub, payload, auth=browser_headers, filename="sample.pdf"):
            return web.post(prefix + "/editions/upload", headers=auth,
                            data={"publication_code": pub, "publication_name": pub.title(),
                                  "edition_code": "mumbai-city", "publish_date": publish_date},
                            files={"file": (filename, payload, "application/pdf")})

        scanned_payload = make_issue("pdf")
        assert upload("lokmat", scanned_payload, collector).status_code == 403
        assert upload("lokmat", b"invalid PDF").status_code in {400, 422}
        scanned = upload("lokmat", scanned_payload)
        assert scanned.status_code == 202, scanned.text
        scanned_id = scanned.json()["edition_id"]
        duplicate = upload("lokmat", scanned_payload)
        assert duplicate.status_code == 200 and duplicate.json()["deduplicated"]
        assert duplicate.json()["jobs_enqueued"] == 0
        native = upload("maharashtratimes", native_pdf())
        assert native.status_code == 202, native.text
        native_id = native.json()["edition_id"]

        def completed():
            editions = web.get(prefix + "/editions", headers=admin, params={"publish_date": publish_date}).json()
            if len(editions) != 3:
                return None
            if all(item["status"] == "COMPLETED" for item in editions):
                return editions
            return None

        # Normal dispatch and transient claim retries must finish well before the
        # production stale-dispatch recovery threshold of 120 seconds.
        editions = wait_until(completed, processes, 90)
        assert {item["source_type"] for item in editions} == {"sftp_pull", "direct_upload"}
        sftp.assert_strictly_read_only()
        for item in editions:
            edition_id = item["edition_id"]
            path = f"{prefix}/editions/{edition_id}"
            detail = web.get(path, headers=admin).json()
            status = web.get(path + "/status", headers=admin).json()
            expected = 1 if edition_id == native_id else 2
            assert status["completed_pages"] == status["images_ready_pages"] == expected
            assert status["mock_pages"] == (0 if edition_id == native_id else expected)
            assert web.get(path, headers=collector).status_code == 200
            assert web.get(path, headers=other_district).status_code == 403
            for page in detail["pages"]:
                page_path = path + f"/pages/{page['page_id']}"
                image = web.get(page_path + "/image", headers=admin)
                assert image.status_code == 200 and image.headers["content-type"].startswith("image/")
                assert sha256(image.content).hexdigest() == page["image_sha256"]
                assert web.get(page_path + "/image", headers=other_district).status_code == 403
                text = web.get(page_path + "/text", headers=admin).json()
                if edition_id == native_id:
                    assert text["extraction_method"] == "PDF_TEXT" and "acceptance" in text["ocr_text"]
                else:
                    assert text["ocr_text"] is None, "Mock text must never leak through public read APIs"
                assert web.get(page_path + "/text", headers=other_district).status_code == 403
                assert web.post(page_path + "/retry", headers={"Cookie": cookie, "Origin": "https://invalid.test"}).status_code == 403

        search = web.get(prefix + "/search", headers=collector, params={"q": "acceptance", "publication_code": "maharashtratimes", "publish_date": publish_date})
        assert search.status_code == 200 and search.json()["count"] == 1
        assert web.get(prefix + "/search", headers=other_district, params={"q": "acceptance", "publish_date": publish_date}).json()["count"] == 0
        with Session(engine) as db:
            day = date.fromisoformat(publish_date)
            rows = db.scalars(select(NewspaperPage).join(NewspaperEdition).where(NewspaperEdition.publish_date == day)).all()
            assert len(rows) == 5 and all(row.rendered_image_sha256 for row in rows)
            assert sum("MOCK_OCR_NOT_ACTUAL_EXTRACTION" in (row.ocr_text or "") for row in rows) == 4
            jobs = db.scalars(select(NewspaperJobOutbox).join(NewspaperEdition, NewspaperJobOutbox.edition_id == NewspaperEdition.id)
                              .where(NewspaperEdition.publish_date == day)).all()
            assert len(jobs) == 5 and all(job.status == "PROCESSED" and job.attempts == 1 for job in jobs)
            job = jobs[0]
            page_id, job_id = job.page_id, job.id

        # Deliver a real duplicate task while a database transaction locks its
        # page. The broker should record a retry, then the worker should reconcile
        # the completed page without another extraction attempt.
        broker_client = Celery("acceptance", broker=broker, backend=result_backend)
        stack.callback(broker_client.close)
        with Session(engine) as locked:
            locked.execute(select(NewspaperPage).where(NewspaperPage.id == page_id).with_for_update()).scalar_one()
            delivery = broker_client.send_task("eureka.newspaper.tasks.process_newspaper_page_task",
                                               kwargs={"page_id": str(page_id), "job_id": str(job_id)},
                                               queue="newspaper_ocr")
            wait_until(lambda: delivery.state == "RETRY", processes, 20)
            locked.rollback()
        outcome = delivery.get(timeout=30)
        assert outcome["status"] == "skipped" and outcome["reason"] == "already_completed"
        with Session(engine) as db:
            assert db.get(NewspaperPage, page_id).attempt_count == 1
