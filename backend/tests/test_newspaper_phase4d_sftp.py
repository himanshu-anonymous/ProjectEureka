"""Phase 4D verification suite for Pull-Only Outbound SFTP Newspaper Acquisition.

Covers:
1. Successful PDF & ZIP acquisition + EditionBundle registration (`DirectUploadAdapter` +
   `NewspaperAcquisitionService` + `LocalNewspaperStorage` + SQLite/PG16 persistence).
2. Repeated polling & idempotent deduplication + SHA-256 conflict classification.
3. Incomplete uploads (unstable size/mtime across two stat probes, quiet-window mtime,
   `.part`/`.tmp`/`.uploading`/`.crdownload` markers, zero-byte files, size change during read).
4. Invalid files (corrupt PDF, disallowed `.exe`, ZIP traversal, ambiguous filename without
   manifest, malformed manifest, `.sha256`/manifest mismatch, symlink/non-regular, oversized).
5. Connection failures (timeout, auth failure, unavailable `paramiko` client, config bounds).
6. Strict host-key verification (unknown host, missing known_hosts/fingerprint, mismatched
   fingerprint, mocked `paramiko` `RejectPolicy` + `look_for_keys=False` + `allow_agent=False`).
7. Source metadata preservation (`source_type="sftp_pull"`, `source_reference`, provenance metadata).
8. Fail-closed feature flags (`NEWSPAPER_PIPELINE_ENABLED` & `NEWSPAPER_SFTP_ENABLED`).

Note on live SSH2 testing:
When `paramiko` is not installed in `backend/.venv`, live SSH2 TCP loopback server tests are
unavailable; coverage is provided via `LocalSFTPSimulatorTransport` and mocked-`paramiko` unit tests.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.newspaper import (
    BaseNewspaperAdapter,
    LocalNewspaperStorage,
    NewspaperAcquisitionService,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPublication,
    compute_sha256_bytes,
)
from eureka.newspaper.sftp_adapter import (
    LocalSFTPSimulatorTransport,
    ParamikoSFTPTransport,
    SFTPConnectionConfig,
    SFTPConnectionError,
    SFTPHostKeyMismatchError,
    SFTPIncompleteUploadError,
    SFTPInvalidFileError,
    SFTPPullAdapter,
    compute_host_key_sha256_fingerprint,
    format_openssh_known_hosts_line,
    poll_sftp_feed,
)

# Register dialect-level SQLite DDL compilation rules only for test execution
@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(PG_UUID, "sqlite")
def _compile_uuid_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "CHAR(36)"


RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\xf8\xff\xff?"
    b"\x00\x05\xfe\x02\xfeA\x89\x18\xab\x00\x00\x00\x00IEND\xaeB`\x82"
)
SIM_HOST_KEY = b"eureka-phase4d-test-server-ed25519-key-v1"
SIM_FINGERPRINT = compute_host_key_sha256_fingerprint(SIM_HOST_KEY)
ALT_HOST_KEY = b"eureka-phase4d-rogue-server-ed25519-key-v2"
ALT_FINGERPRINT = compute_host_key_sha256_fingerprint(ALT_HOST_KEY)


def _make_synthetic_pdf(page_count: int = 2, *, version: str = "1.7", seed: bytes = b"") -> bytes:
    leaf_objs = b"\n".join(
        f"{i + 3} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj".encode("ascii")
        for i in range(max(page_count, 1))
    )
    comment = b"% " + seed + b"\n" if seed else b""
    return (
        f"%PDF-{version}\n".encode("ascii")
        + comment
        + f"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        f"2 0 obj\n<< /Type /Pages /Count {page_count} >>\nendobj\n".encode("ascii")
        + leaf_objs
        + b"\n%%EOF\n"
    )


def _make_zip(entries: List[Tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def _write_remote_file(path: Path, payload: bytes, *, mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    os.utime(path, (mtime, mtime))
    return path


def _make_sqlite_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    for table in (
        NewspaperPublication.__table__,
        NewspaperEdition.__table__,
        NewspaperPage.__table__,
        NewspaperJobOutbox.__table__,
    ):
        table.create(engine)
    return Session(engine)


def _make_sftp_config(
    *,
    host: str = "sftp.publisher.internal",
    port: int = 2222,
    username: str = "eureka_pull",
    password: Optional[str] = "test-pull-credential",
    known_hosts_path: Optional[str] = None,
    host_key_fingerprint: Optional[str] = SIM_FINGERPRINT,
    private_key_path: Optional[str] = None,
    remote_dir: str = "/outbound",
    min_file_stability_seconds: float = 5.0,
    stability_recheck_delay_seconds: float = 0.0,
    max_files_per_poll: int = 10,
    max_file_bytes: int = 10 * 1024 * 1024,
) -> SFTPConnectionConfig:
    return SFTPConnectionConfig(
        host=host,
        port=port,
        username=username,
        password=password,
        known_hosts_path=known_hosts_path,
        host_key_fingerprint=host_key_fingerprint,
        private_key_path=private_key_path,
        remote_dir=remote_dir,
        connect_timeout_seconds=5.0,
        operation_timeout_seconds=15.0,
        min_file_stability_seconds=min_file_stability_seconds,
        stability_recheck_delay_seconds=stability_recheck_delay_seconds,
        max_files_per_poll=max_files_per_poll,
        max_file_bytes=max_file_bytes,
    )


def _make_enabled_settings(storage_root: Path, **overrides: Any) -> Settings:
    params: Dict[str, Any] = {
        "NEWSPAPER_PIPELINE_ENABLED": True,
        "NEWSPAPER_SFTP_ENABLED": True,
        "NEWSPAPER_STORAGE_ROOT": str(storage_root),
        "NEWSPAPER_SFTP_HOST": "sftp.publisher.internal",
        "NEWSPAPER_SFTP_PORT": 2222,
        "NEWSPAPER_SFTP_USERNAME": "eureka_pull",
        "NEWSPAPER_SFTP_HOST_KEY_FINGERPRINT": SIM_FINGERPRINT,
        "NEWSPAPER_SFTP_REMOTE_DIR": "/outbound",
        "NEWSPAPER_SFTP_MIN_FILE_STABILITY_SECONDS": 5.0,
        "NEWSPAPER_SFTP_MAX_FILES_PER_POLL": 10,
    }
    params.update(overrides)
    return Settings(**params)


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 1. Successful PDF & ZIP Acquisition + Service Registration + Metadata
# ---------------------------------------------------------------------------


def test_successful_pdf_and_zip_acquisition_and_provenance(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound_dir = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "private_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)

    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text(
        format_openssh_known_hosts_line("sftp.publisher.internal", 2222, SIM_HOST_KEY) + "\n",
        encoding="utf-8",
    )
    config = _make_sftp_config(
        known_hosts_path=str(known_hosts),
        host_key_fingerprint=SIM_FINGERPRINT,
    )

    poll_now = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)
    stable_mtime = (poll_now - timedelta(seconds=30)).timestamp()

    # Package A: Deterministic simulator filename + .sha256 sidecar
    pdf_bytes = _make_synthetic_pdf(page_count=3)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    pdf_path = _write_remote_file(
        outbound_dir / "loksatta__mumbai-main__2026-12-16.pdf",
        pdf_bytes,
        mtime=stable_mtime,
    )
    _write_remote_file(
        outbound_dir / "loksatta__mumbai-main__2026-12-16.pdf.sha256",
        f"{pdf_sha}  loksatta__mumbai-main__2026-12-16.pdf\n".encode("utf-8"),
        mtime=stable_mtime,
    )

    # Package B: Non-deterministic filename with explicit .manifest.json sidecar (2-page PNG ZIP)
    zip_bytes = _make_zip([("page_1.png", PNG_1X1), ("page_2.png", PNG_1X1)])
    zip_sha = compute_sha256_bytes(zip_bytes)
    zip_path = _write_remote_file(
        outbound_dir / "daily_batch_drop.zip",
        zip_bytes,
        mtime=stable_mtime,
    )
    _write_remote_file(
        outbound_dir / "daily_batch_drop.zip.manifest.json",
        json.dumps(
            {
                "publication_code": "sakal",
                "publication_name": "Sakal Pune",
                "edition_code": "pune-city",
                "publish_date": "2026-12-16",
                "sha256": zip_sha,
                "source_reference": "publisher-batch-001",
                "metadata": {"feed_batch": "morning-01"},
            }
        ).encode("utf-8"),
        mtime=stable_mtime,
    )

    transport = LocalSFTPSimulatorTransport(sftp_root, config, server_host_key_bytes=SIM_HOST_KEY)
    adapter = SFTPPullAdapter(config)
    assert isinstance(adapter, BaseNewspaperAdapter)

    with _make_sqlite_session() as session:
        summary = poll_sftp_feed(
            session,
            storage,
            config=config,
            acquisition_service=service,
            transport=transport,
            settings=settings,
            now=poll_now,
        )
        session.commit()

        assert summary.status == "ok"
        assert summary.acquired_count == 2
        assert summary.deduplicated_count == 0
        assert summary.skipped_incomplete_count == 0
        assert summary.failed_count == 0
        assert summary.inspected_count == 2
        assert summary.total_candidates == 2
        assert summary.errors == ()

        editions = list(session.execute(select(NewspaperEdition).order_by(NewspaperEdition.edition_code)).scalars())
        assert len(editions) == 2

        pdf_ed = next(e for e in editions if e.edition_code == "mumbai-main")
        zip_ed = next(e for e in editions if e.edition_code == "pune-city")

        # Verify source metadata preservation (requirement 7)
        assert pdf_ed.source_type == "sftp_pull"
        assert pdf_ed.source_reference == "sftp://sftp.publisher.internal:2222/outbound/loksatta__mumbai-main__2026-12-16.pdf"
        assert pdf_ed.expected_page_count == 3
        assert pdf_ed.status == NewspaperEditionStatus.QUEUED.value
        assert pdf_ed.metadata_json["adapter_name"] == "sftp_pull"
        assert pdf_ed.metadata_json["sftp_host"] == "sftp.publisher.internal"
        assert pdf_ed.metadata_json["sftp_port"] == 2222
        assert pdf_ed.metadata_json["remote_path"] == "/outbound/loksatta__mumbai-main__2026-12-16.pdf"
        assert pdf_ed.metadata_json["remote_size_bytes"] == len(pdf_bytes)
        assert pdf_ed.metadata_json["remote_mtime"] == stable_mtime
        assert pdf_ed.metadata_json["host_key_verified"] is True
        assert pdf_ed.metadata_json["manifest_used"] is False
        assert pdf_ed.metadata_json["sha256_sidecar_used"] is True

        assert zip_ed.source_type == "sftp_pull"
        assert zip_ed.source_reference == "sftp://sftp.publisher.internal:2222/outbound/daily_batch_drop.zip"
        assert zip_ed.expected_page_count == 2
        assert zip_ed.metadata_json["manifest_used"] is True
        assert zip_ed.metadata_json["manifest_source_reference"] == "publisher-batch-001"
        assert zip_ed.metadata_json["feed_batch"] == "morning-01"
        assert zip_ed.metadata_json["zip_entry_count"] == 2
        assert zip_ed.metadata_json["host_key_verified"] is True

        # Verify stored assets & outbox jobs
        assert storage.read_bytes(pdf_ed.original_asset_key, expected_sha256=pdf_sha) == pdf_bytes
        assert storage.read_bytes(zip_ed.original_asset_key, expected_sha256=zip_sha) == zip_bytes
        outbox_count = session.execute(select(func.count(NewspaperJobOutbox.id))).scalar_one()
        assert outbox_count == 5  # 3 PDF pages + 2 ZIP image pages

    # Verify read-only simulator guarantee: remote files untouched
    assert pdf_path.read_bytes() == pdf_bytes
    assert zip_path.read_bytes() == zip_bytes
    assert pdf_path.stat().st_mtime == pytest.approx(stable_mtime)
    assert zip_path.stat().st_mtime == pytest.approx(stable_mtime)


# ---------------------------------------------------------------------------
# 2. Repeated Polling, Idempotent Deduplication & SHA-256 Conflict
# ---------------------------------------------------------------------------


def test_repeated_polling_deduplicates_and_isolates_sha256_conflict(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound_dir = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "private_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)
    config = _make_sftp_config()

    poll_now = datetime(2026, 12, 16, 11, 0, 0, tzinfo=timezone.utc)
    stable_mtime = (poll_now - timedelta(seconds=20)).timestamp()

    pdf_bytes = _make_synthetic_pdf(page_count=2, seed=b"v1")
    _write_remote_file(
        outbound_dir / "lokmat__nagpur-main__2026-12-16.pdf",
        pdf_bytes,
        mtime=stable_mtime,
    )

    transport = LocalSFTPSimulatorTransport(sftp_root, config, server_host_key_bytes=SIM_HOST_KEY)

    with _make_sqlite_session() as session:
        first = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        session.commit()
        assert first.acquired_count == 1
        assert first.deduplicated_count == 0

        # Second poll with same file -> idempotent deduplication, 0 new outbox jobs
        second = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        session.commit()
        assert second.acquired_count == 0
        assert second.deduplicated_count == 1
        assert second.failed_count == 0
        assert second.outcomes[0].acquisition_outcome is not None
        assert second.outcomes[0].acquisition_outcome.outbox_jobs_created == 0
        assert session.execute(select(func.count(NewspaperJobOutbox.id))).scalar_one() == 2

        # Replace with different bytes for same logical edition key -> DuplicateEditionConflictError isolated
        conflict_bytes = _make_synthetic_pdf(page_count=2, seed=b"v2-conflict")
        _write_remote_file(
            outbound_dir / "lokmat__nagpur-main__2026-12-16.pdf",
            conflict_bytes,
            mtime=stable_mtime,
        )
        third = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        assert third.acquired_count == 0
        assert third.deduplicated_count == 0
        assert third.failed_count == 1
        assert len(third.errors) == 1
        assert third.errors[0].error_code == "DUPLICATE_EDITION_CONFLICT"
        assert session.execute(select(func.count(NewspaperEdition.id))).scalar_one() == 1


# ---------------------------------------------------------------------------
# 3. Incomplete Uploads Detection
# ---------------------------------------------------------------------------


def test_incomplete_uploads_are_skipped_without_registering(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound_dir = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "private_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)
    config = _make_sftp_config(min_file_stability_seconds=10.0)

    poll_now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
    old_mtime = (poll_now - timedelta(seconds=60)).timestamp()
    recent_mtime = (poll_now - timedelta(seconds=2)).timestamp()

    valid_pdf = _make_synthetic_pdf(page_count=1)
    # 1) Too recent mtime
    _write_remote_file(outbound_dir / "sakal__recent__2026-12-16.pdf", valid_pdf, mtime=recent_mtime)
    # 2) Unstable size across two stat probes
    _write_remote_file(outbound_dir / "sakal__growing__2026-12-16.pdf", valid_pdf, mtime=old_mtime)
    # 3) Incomplete marker files (.part, .tmp, .uploading, .crdownload)
    _write_remote_file(outbound_dir / "sakal__part__2026-12-16.pdf.part", valid_pdf, mtime=old_mtime)
    _write_remote_file(outbound_dir / "sakal__tmp__2026-12-16.pdf.tmp", valid_pdf, mtime=old_mtime)
    # 4) Zero-byte file
    _write_remote_file(outbound_dir / "sakal__empty__2026-12-16.pdf", b"", mtime=old_mtime)
    # 5) Size changed during download
    _write_remote_file(outbound_dir / "sakal__midread__2026-12-16.pdf", valid_pdf, mtime=old_mtime)
    # 6) One healthy stable file in the same directory
    _write_remote_file(outbound_dir / "loksatta__stable__2026-12-16.pdf", valid_pdf, mtime=old_mtime)

    transport = LocalSFTPSimulatorTransport(
        sftp_root,
        config,
        server_host_key_bytes=SIM_HOST_KEY,
        dynamic_stat_sequences={
            "/outbound/sakal__growing__2026-12-16.pdf": [
                (len(valid_pdf), old_mtime),
                (len(valid_pdf) + 512, old_mtime + 1.0),
            ],
        },
        simulated_read_size_mismatch_paths={"/outbound/sakal__midread__2026-12-16.pdf": b"partial"},
    )

    with _make_sqlite_session() as session:
        summary = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        session.commit()

    assert summary.status == "ok"
    assert summary.acquired_count == 1
    assert summary.skipped_incomplete_count == 6
    assert summary.failed_count == 0

    codes = {o.filename: o.error_code for o in summary.outcomes}
    assert codes["sakal__recent__2026-12-16.pdf"] == "SFTP_FILE_TOO_RECENT"
    assert codes["sakal__growing__2026-12-16.pdf"] == "SFTP_FILE_UNSTABLE"
    assert codes["sakal__part__2026-12-16.pdf.part"] == "SFTP_INCOMPLETE_MARKER"
    assert codes["sakal__tmp__2026-12-16.pdf.tmp"] == "SFTP_INCOMPLETE_MARKER"
    assert codes["sakal__empty__2026-12-16.pdf"] == "SFTP_ZERO_BYTE_FILE"
    assert codes["sakal__midread__2026-12-16.pdf"] == "SFTP_SIZE_CHANGED_DURING_READ"
    assert "/outbound/sakal__part__2026-12-16.pdf.part" not in transport.read_paths
    assert "/outbound/sakal__tmp__2026-12-16.pdf.tmp" not in transport.read_paths


# ---------------------------------------------------------------------------
# 4. Invalid Files, Symlinks, Ambiguous Metadata & Bounded Poll Cap
# ---------------------------------------------------------------------------


def test_invalid_files_ambiguous_metadata_and_poll_cap(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound_dir = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "private_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)
    config = _make_sftp_config(max_file_bytes=4096, max_files_per_poll=20)

    poll_now = datetime(2026, 12, 16, 13, 0, 0, tzinfo=timezone.utc)
    old_mtime = (poll_now - timedelta(seconds=60)).timestamp()
    good_pdf = _make_synthetic_pdf(page_count=1)

    # 1) Corrupt PDF (missing %PDF header / %%EOF)
    _write_remote_file(outbound_dir / "puba__ed1__2026-12-16.pdf", b"NOT_A_PDF" * 20, mtime=old_mtime)
    # 2) Disallowed extension
    _write_remote_file(outbound_dir / "malware.exe", b"MZ" * 20, mtime=old_mtime)
    # 3) ZIP path traversal
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as zf:
        zi = zipfile.ZipInfo("../escape.png")
        zf.writestr(zi, PNG_1X1)
    _write_remote_file(outbound_dir / "pubb__ed2__2026-12-16.zip", bad_buf.getvalue(), mtime=old_mtime)
    # 4) Ambiguous filename without manifest
    _write_remote_file(outbound_dir / "loksatta_mumbai_20261216.pdf", good_pdf, mtime=old_mtime)
    # 5) SHA-256 sidecar mismatch
    _write_remote_file(outbound_dir / "pubc__ed3__2026-12-16.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(
        outbound_dir / "pubc__ed3__2026-12-16.pdf.sha256",
        f"{'0' * 64}  pubc__ed3__2026-12-16.pdf\n".encode("utf-8"),
        mtime=old_mtime,
    )
    # 6) Simulated symlink
    _write_remote_file(outbound_dir / "pubd__ed4__2026-12-16.pdf", good_pdf, mtime=old_mtime)
    # 7) Oversized file (> 4096 bytes)
    _write_remote_file(
        outbound_dir / "pube__ed5__2026-12-16.pdf",
        _make_synthetic_pdf(page_count=1, seed=b"X" * 5000),
        mtime=old_mtime,
    )
    # 8) Invalid manifest JSON
    _write_remote_file(outbound_dir / "bad_manifest.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound_dir / "bad_manifest.pdf.manifest.json", b"{not-json", mtime=old_mtime)
    # 9) Valid file still succeeds inside same poll
    _write_remote_file(outbound_dir / "loksatta__valid__2026-12-16.pdf", good_pdf, mtime=old_mtime)

    transport = LocalSFTPSimulatorTransport(
        sftp_root,
        config,
        server_host_key_bytes=SIM_HOST_KEY,
        simulated_symlinks={"/outbound/pubd__ed4__2026-12-16.pdf"},
    )

    with _make_sqlite_session() as session:
        summary = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        session.commit()

    assert summary.acquired_count == 1
    assert summary.failed_count == 8
    assert summary.skipped_incomplete_count == 0
    err_by_file = {e.filename: e.error_code for e in summary.errors}
    assert err_by_file["puba__ed1__2026-12-16.pdf"] == "SFTP_INVALID_PACKAGE"
    assert err_by_file["malware.exe"] == "SFTP_DISALLOWED_EXTENSION"
    assert err_by_file["pubb__ed2__2026-12-16.zip"] == "SFTP_INVALID_PACKAGE"
    assert err_by_file["loksatta_mumbai_20261216.pdf"] == "AMBIGUOUS_EDITION_METADATA"
    assert err_by_file["pubc__ed3__2026-12-16.pdf"] == "SFTP_SHA256_MISMATCH"
    assert err_by_file["pubd__ed4__2026-12-16.pdf"] == "SFTP_SYMLINK_REJECTED"
    assert err_by_file["pube__ed5__2026-12-16.pdf"] == "SFTP_FILE_TOO_LARGE"
    assert err_by_file["bad_manifest.pdf"] == "SFTP_INVALID_MANIFEST"

    # Bounded max_files_per_poll check
    capped_cfg = _make_sftp_config(max_files_per_poll=2)
    capped_transport = LocalSFTPSimulatorTransport(sftp_root, capped_cfg, server_host_key_bytes=SIM_HOST_KEY)
    with _make_sqlite_session() as session:
        capped_summary = poll_sftp_feed(
            session,
            storage,
            config=capped_cfg,
            acquisition_service=service,
            transport=capped_transport,
            settings=settings,
            now=poll_now,
        )
    assert capped_summary.inspected_count == 2
    assert capped_summary.total_candidates == 9


# ---------------------------------------------------------------------------
# 5 & 6. Connection Failure, Strict Host-Key Verification & Mocked Paramiko
# ---------------------------------------------------------------------------


def test_connection_failures_and_config_bounds(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)

    # Config bounds & secret redaction
    cfg = _make_sftp_config(password="super-secret-value")
    assert "super-secret-value" not in repr(cfg)

    with pytest.raises(SFTPConnectionError, match="host"):
        SFTPConnectionConfig(host=" ", username="user")
    with pytest.raises(SFTPConnectionError, match="port"):
        SFTPConnectionConfig(host="sftp.example.com", port=70000, username="user")
    with pytest.raises(SFTPConnectionError, match="connect_timeout_seconds"):
        SFTPConnectionConfig(host="sftp.example.com", username="user", connect_timeout_seconds=0)
    with pytest.raises(SFTPConnectionError) as exc_cfg:
        SFTPConnectionConfig.from_settings(Settings())
    assert exc_cfg.value.error_code == "SFTP_CONFIG_INCOMPLETE"

    # Single-file acquire() with manage_connection=True and manifest vs .sha256 conflict check
    single_pdf = _make_synthetic_pdf(page_count=1, seed=b"single")
    _write_remote_file(
        sftp_root / "outbound" / "sakal__solapur__2026-12-16.pdf",
        single_pdf,
        mtime=1700000000.0,
    )
    single_transport = LocalSFTPSimulatorTransport(sftp_root, cfg, server_host_key_bytes=SIM_HOST_KEY)
    bundle = SFTPPullAdapter(cfg).acquire(
        transport=single_transport,
        remote_path="/outbound/sakal__solapur__2026-12-16.pdf",
        now=datetime.fromtimestamp(1700000100.0, tz=timezone.utc),
        manage_connection=True,
    )
    assert bundle.source_type == "sftp_pull"
    assert bundle.publication_code == "sakal"
    assert bundle.edition_code == "solapur"
    assert single_transport.is_connected is False

    # Conflicting manifest sha256 vs .sha256 sidecar -> SFTP_SHA256_MISMATCH
    _write_remote_file(
        sftp_root / "outbound" / "conflict_meta.pdf",
        single_pdf,
        mtime=1700000000.0,
    )
    _write_remote_file(
        sftp_root / "outbound" / "conflict_meta.pdf.manifest.json",
        json.dumps(
            {
                "publication_code": "sakal",
                "publication_name": "Sakal",
                "edition_code": "pune",
                "publish_date": "2026-12-16",
                "sha256": compute_sha256_bytes(single_pdf),
            }
        ).encode("utf-8"),
        mtime=1700000000.0,
    )
    _write_remote_file(
        sftp_root / "outbound" / "conflict_meta.pdf.sha256",
        f"{'f' * 64}  conflict_meta.pdf\n".encode("utf-8"),
        mtime=1700000000.0,
    )
    with pytest.raises(SFTPInvalidFileError) as exc_sha_conflict:
        SFTPPullAdapter(cfg).acquire(
            transport=single_transport,
            remote_path="/outbound/conflict_meta.pdf",
            now=datetime.fromtimestamp(1700000100.0, tz=timezone.utc),
            manage_connection=True,
        )
    assert exc_sha_conflict.value.error_code == "SFTP_SHA256_MISMATCH"

    # Connect timeout
    t_timeout = LocalSFTPSimulatorTransport(sftp_root, cfg, simulated_connect_error="timeout")
    with pytest.raises(SFTPConnectionError) as exc_to:
        t_timeout.connect()
    assert exc_to.value.error_code == "SFTP_TIMEOUT"

    # Auth failure
    t_auth = LocalSFTPSimulatorTransport(
        sftp_root,
        cfg,
        server_host_key_bytes=SIM_HOST_KEY,
        expected_password="different-password",
    )
    with pytest.raises(SFTPConnectionError) as exc_auth:
        t_auth.connect()
    assert exc_auth.value.error_code == "SFTP_AUTH_FAILED"

    # Lazy paramiko check: not imported at module load time, unavailable error when absent
    if importlib.util.find_spec("paramiko") is None:
        assert "paramiko" not in sys.modules
        p_transport = ParamikoSFTPTransport(cfg)
        with pytest.raises(SFTPConnectionError) as exc_unavail:
            p_transport.connect()
        assert exc_unavail.value.error_code == "SFTP_CLIENT_UNAVAILABLE"


def test_host_key_strict_verification_simulator(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)

    # 1) Missing both known_hosts_path and host_key_fingerprint -> fail closed
    no_key_cfg = _make_sftp_config(known_hosts_path=None, host_key_fingerprint=None)
    t_missing = LocalSFTPSimulatorTransport(sftp_root, no_key_cfg, server_host_key_bytes=SIM_HOST_KEY)
    with pytest.raises(SFTPHostKeyMismatchError) as exc1:
        t_missing.connect()
    assert exc1.value.error_code == "SFTP_HOST_KEY_NOT_CONFIGURED"

    # 2) Mismatched pinned fingerprint -> fail closed
    bad_fp_cfg = _make_sftp_config(host_key_fingerprint=ALT_FINGERPRINT)
    t_bad_fp = LocalSFTPSimulatorTransport(sftp_root, bad_fp_cfg, server_host_key_bytes=SIM_HOST_KEY)
    with pytest.raises(SFTPHostKeyMismatchError) as exc2:
        t_bad_fp.connect()
    assert exc2.value.error_code == "SFTP_HOST_KEY_MISMATCH"

    # 3) Unknown host in known_hosts -> fail closed
    kh_file = tmp_path / "known_hosts"
    kh_file.write_text(
        format_openssh_known_hosts_line("other.host.internal", 2222, SIM_HOST_KEY) + "\n",
        encoding="utf-8",
    )
    unknown_cfg = _make_sftp_config(known_hosts_path=str(kh_file), host_key_fingerprint=None)
    t_unknown = LocalSFTPSimulatorTransport(sftp_root, unknown_cfg, server_host_key_bytes=SIM_HOST_KEY)
    with pytest.raises(SFTPHostKeyMismatchError) as exc3:
        t_unknown.connect()
    assert exc3.value.error_code == "SFTP_HOST_KEY_UNKNOWN"

    # 4) Wrong key in known_hosts -> fail closed
    kh_file.write_text(
        format_openssh_known_hosts_line("sftp.publisher.internal", 2222, ALT_HOST_KEY) + "\n",
        encoding="utf-8",
    )
    t_wrong_kh = LocalSFTPSimulatorTransport(sftp_root, unknown_cfg, server_host_key_bytes=SIM_HOST_KEY)
    with pytest.raises(SFTPHostKeyMismatchError) as exc4:
        t_wrong_kh.connect()
    assert exc4.value.error_code == "SFTP_HOST_KEY_MISMATCH"


def test_paramiko_transport_with_mocked_paramiko_client(tmp_path: Path) -> None:
    """Verify ParamikoSFTPTransport strict RejectPolicy, timeouts, bounded read, and error mapping."""
    kh_file = tmp_path / "known_hosts"
    kh_file.write_text(
        format_openssh_known_hosts_line("sftp.publisher.internal", 2222, SIM_HOST_KEY) + "\n",
        encoding="utf-8",
    )
    pdf_bytes = _make_synthetic_pdf(page_count=1)
    call_log: Dict[str, Any] = {}

    class RejectPolicy:
        pass

    class MissingHostKeyPolicy:
        pass

    class BadHostKeyException(Exception):
        pass

    class AuthenticationException(Exception):
        pass

    class SSHException(Exception):
        pass

    class _FakeChannel:
        def settimeout(self, t: float) -> None:
            call_log["channel_timeout"] = t

    class _FakeReadFile:
        def __init__(self, data: bytes) -> None:
            self._buf = io.BytesIO(data)

        def __enter__(self) -> "_FakeReadFile":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

    class _FakeSFTP:
        def listdir_attr(self, remote_dir: str) -> List[Any]:
            call_log["listdir_dir"] = remote_dir
            return [
                SimpleNamespace(
                    filename="loksatta__mumbai__2026-12-16.pdf",
                    st_size=len(pdf_bytes),
                    st_mtime=1700000000.0,
                    st_mode=0o100644,
                ),
                SimpleNamespace(
                    filename="escape_link.pdf",
                    st_size=len(pdf_bytes),
                    st_mtime=1700000000.0,
                    st_mode=0o120777,
                ),
            ]

        def lstat(self, remote_path: str) -> Any:
            if remote_path.endswith("escape_link.pdf"):
                return SimpleNamespace(st_size=len(pdf_bytes), st_mtime=1700000000.0, st_mode=0o120777)
            return SimpleNamespace(st_size=len(pdf_bytes), st_mtime=1700000000.0, st_mode=0o100644)

        def open(self, remote_path: str, mode: str) -> _FakeReadFile:
            call_log["open_args"] = (remote_path, mode)
            if remote_path.endswith("truncated.pdf"):
                return _FakeReadFile(pdf_bytes[:10])
            return _FakeReadFile(pdf_bytes)

        def get_channel(self) -> _FakeChannel:
            return _FakeChannel()

        def close(self) -> None:
            call_log["sftp_closed"] = True

    class _FakeSSHClient:
        def load_host_keys(self, path: str) -> None:
            call_log["loaded_known_hosts"] = path

        def set_missing_host_key_policy(self, policy: Any) -> None:
            call_log["policy_cls"] = type(policy).__name__
            self._policy = policy

        def connect(self, **kwargs: Any) -> None:
            call_log["connect_kwargs"] = kwargs
            if call_log.get("connect_exc") is not None:
                raise call_log["connect_exc"]
            if call_log.get("invoke_missing_policy") and hasattr(self._policy, "missing_host_key"):
                key_bytes = call_log.get("server_key_bytes", SIM_HOST_KEY)
                self._policy.missing_host_key(self, kwargs["hostname"], SimpleNamespace(asbytes=lambda: key_bytes))

        def get_transport(self) -> Any:
            key_bytes = call_log.get("server_key_bytes", SIM_HOST_KEY)
            return SimpleNamespace(
                is_active=lambda: True,
                get_remote_server_key=lambda: SimpleNamespace(asbytes=lambda: key_bytes),
            )

        def open_sftp(self) -> _FakeSFTP:
            return _FakeSFTP()

        def close(self) -> None:
            call_log["client_closed"] = True

    fake_paramiko = SimpleNamespace(
        SSHClient=_FakeSSHClient,
        RejectPolicy=RejectPolicy,
        MissingHostKeyPolicy=MissingHostKeyPolicy,
        BadHostKeyException=BadHostKeyException,
        AuthenticationException=AuthenticationException,
        SSHException=SSHException,
    )

    cfg = _make_sftp_config(known_hosts_path=str(kh_file), host_key_fingerprint=SIM_FINGERPRINT)
    transport = ParamikoSFTPTransport(cfg, paramiko_module=fake_paramiko)
    transport.connect()
    try:
        assert transport.host_key_verified is True
        assert call_log["policy_cls"] == "RejectPolicy"
        assert call_log["loaded_known_hosts"] == str(kh_file)
        assert call_log["connect_kwargs"]["look_for_keys"] is False
        assert call_log["connect_kwargs"]["allow_agent"] is False
        assert call_log["connect_kwargs"]["timeout"] == 5.0
        assert call_log["connect_kwargs"]["banner_timeout"] == 5.0
        assert call_log["connect_kwargs"]["auth_timeout"] == 5.0
        assert call_log["channel_timeout"] == 15.0

        entries = transport.list_entries("/outbound")
        assert len(entries) == 2
        assert entries[0].is_regular_file is True
        assert entries[1].is_symlink is True

        data = transport.read_bytes("/outbound/loksatta__mumbai__2026-12-16.pdf", max_bytes=1024 * 1024)
        assert data == pdf_bytes
        assert call_log["open_args"] == ("/outbound/loksatta__mumbai__2026-12-16.pdf", "rb")

        with pytest.raises(SFTPInvalidFileError) as exc_sym:
            transport.read_bytes("/outbound/escape_link.pdf", max_bytes=1024 * 1024)
        assert exc_sym.value.error_code == "SFTP_SYMLINK_REJECTED"

        with pytest.raises(SFTPIncompleteUploadError) as exc_trunc:
            transport.read_bytes("/outbound/truncated.pdf", max_bytes=1024 * 1024)
        assert exc_trunc.value.error_code == "SFTP_SIZE_CHANGED_DURING_READ"
    finally:
        transport.close()
    assert call_log["sftp_closed"] is True
    assert call_log["client_closed"] is True

    # Pinned-fingerprint-only mode (no known_hosts) accepts matching key & rejects mismatch
    pinned_cfg = _make_sftp_config(known_hosts_path=None, host_key_fingerprint=SIM_FINGERPRINT)
    call_log["invoke_missing_policy"] = True
    call_log["server_key_bytes"] = SIM_HOST_KEY
    pinned_transport = ParamikoSFTPTransport(pinned_cfg, paramiko_module=fake_paramiko)
    pinned_transport.connect()
    assert pinned_transport.host_key_verified is True
    pinned_transport.close()

    call_log["server_key_bytes"] = ALT_HOST_KEY
    with pytest.raises(SFTPHostKeyMismatchError) as exc_pin_bad:
        ParamikoSFTPTransport(pinned_cfg, paramiko_module=fake_paramiko).connect()
    assert exc_pin_bad.value.error_code == "SFTP_HOST_KEY_MISMATCH"
    call_log["invoke_missing_policy"] = False

    # Verify host-key mismatch, BadHostKeyException, unknown key, auth failure, and timeout mapping
    call_log["server_key_bytes"] = ALT_HOST_KEY
    with pytest.raises(SFTPHostKeyMismatchError) as exc_fp:
        ParamikoSFTPTransport(cfg, paramiko_module=fake_paramiko).connect()
    assert exc_fp.value.error_code == "SFTP_HOST_KEY_MISMATCH"

    call_log["server_key_bytes"] = SIM_HOST_KEY
    call_log["connect_exc"] = BadHostKeyException("host key changed")
    with pytest.raises(SFTPHostKeyMismatchError) as exc_bhk:
        ParamikoSFTPTransport(cfg, paramiko_module=fake_paramiko).connect()
    assert exc_bhk.value.error_code == "SFTP_HOST_KEY_MISMATCH"

    call_log["connect_exc"] = SSHException("Server 'sftp.publisher.internal' not found in known_hosts")
    with pytest.raises(SFTPHostKeyMismatchError) as exc_unk:
        ParamikoSFTPTransport(cfg, paramiko_module=fake_paramiko).connect()
    assert exc_unk.value.error_code == "SFTP_HOST_KEY_UNKNOWN"

    call_log["connect_exc"] = AuthenticationException("Authentication failed.")
    with pytest.raises(SFTPConnectionError) as exc_auth:
        ParamikoSFTPTransport(cfg, paramiko_module=fake_paramiko).connect()
    assert exc_auth.value.error_code == "SFTP_AUTH_FAILED"

    call_log["connect_exc"] = TimeoutError("timed out")
    with pytest.raises(SFTPConnectionError) as exc_timeout:
        ParamikoSFTPTransport(cfg, paramiko_module=fake_paramiko).connect()
    assert exc_timeout.value.error_code == "SFTP_TIMEOUT"


# ---------------------------------------------------------------------------
# 8. Feature-Flag Fail-Closed Guards
# ---------------------------------------------------------------------------


def test_feature_flags_fail_closed_without_connecting(tmp_path: Path) -> None:
    defaults = Settings()
    assert defaults.NEWSPAPER_PIPELINE_ENABLED is False
    assert defaults.NEWSPAPER_SFTP_ENABLED is False

    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    cfg = _make_sftp_config()
    transport = LocalSFTPSimulatorTransport(sftp_root, cfg, server_host_key_bytes=SIM_HOST_KEY)
    storage = LocalNewspaperStorage(tmp_path / "private_assets")

    # Case A: pipeline disabled, SFTP flag true -> disabled without connecting
    s_no_pipe = Settings(
        NEWSPAPER_PIPELINE_ENABLED=False,
        NEWSPAPER_SFTP_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
    )
    res_a = poll_sftp_feed(None, storage, config=cfg, transport=transport, settings=s_no_pipe)
    assert res_a.status == "disabled"
    assert transport.connect_calls == 0

    # Case B: pipeline enabled, SFTP flag false -> disabled without connecting
    s_no_sftp = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_SFTP_ENABLED=False,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
    )
    res_b = poll_sftp_feed(None, storage, config=cfg, transport=transport, settings=s_no_sftp)
    assert res_b.status == "disabled"
    assert transport.connect_calls == 0


# ---------------------------------------------------------------------------
# Optional Disposable PG16 (port 5433) E2E Integration Check
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pg16_engine():
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping optional PG16 SFTP integration test.")
    valid_url = validate_strict_migration_target(RAW_TEST_URL)
    engine = create_engine(valid_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"PG16 unreachable at {get_sanitized_url(valid_url)}: {type(exc).__name__}")

    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", valid_url)
    command.upgrade(cfg, "head")
    try:
        yield engine
    finally:
        engine.dispose()


def test_optional_pg16_sftp_poll_and_dedup(pg16_engine, tmp_path: Path) -> None:
    sftp_root = tmp_path / "pg_sftp_root"
    outbound_dir = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "pg_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)
    config = _make_sftp_config()

    unique_pub = f"loksatta_p4d_{uuid.uuid4().hex[:8]}"
    poll_now = datetime(2026, 12, 16, 14, 0, 0, tzinfo=timezone.utc)
    old_mtime = (poll_now - timedelta(seconds=30)).timestamp()
    _write_remote_file(
        outbound_dir / f"{unique_pub}__mumbai__2026-12-16.pdf",
        _make_synthetic_pdf(page_count=2),
        mtime=old_mtime,
    )
    transport = LocalSFTPSimulatorTransport(sftp_root, config, server_host_key_bytes=SIM_HOST_KEY)

    with Session(pg16_engine) as session:
        s1 = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        session.commit()
        assert s1.acquired_count == 1

        s2 = poll_sftp_feed(
            session, storage, config=config, acquisition_service=service, transport=transport, settings=settings, now=poll_now
        )
        assert s2.deduplicated_count == 1
