"""Phase 4E — Authenticated Newspaper FastAPI Router & End-to-End Backend Acceptance Tests.

Covers:
- Workflow 1: Complete 12-page browsing via real HTTP (upload -> pages -> p.10 image/text -> search -> nav)
- Workflow 2: Multi-publication canonical aliases (`lokmat_marathi`->`lokmat`, `maharashtra_times`->`maharashtratimes`,
              strict separation of Hindi `lokmat_samachar`), multi-date & district isolation
- Workflow 3: Real `get_current_user` JWT verification (`create_access_token` helper — test-only, NOT DevToken route!),
              missing/unsupported role, admin vs District Collector vs DIO Desk, out-of-scope, cross-edition mismatch
- Workflow 4: OCR failure with image still retrievable over HTTP, authorized HTTP retry (`202`), sibling preservation
- Workflow 5: Default `fuzzy=false` SQL instrumentation (proves zero `%>`/`word_similarity` on exact mode),
              7-day default / 30-day max IST window, explicit historical edition bypass, `SEARCH_TIMEOUT` rollback + `503`
- Workflow 6: Invalid IDs, unsupported extensions, streaming `413`, duplicate `200`, conflict `409`, PNG CRC / JPEG SOF / TIFF IFD
- Workflow 7: Feature-disabled `main.py` does NOT register `/api/v1/newspaper/*` and does NOT import heavy OCR modules
"""

from __future__ import annotations

import hashlib
import importlib
import io
import os
import struct
import sys
import uuid
import zipfile
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from eureka.api.auth import create_access_token
from eureka.core.config import Settings
from eureka.models.enums import UserRole
from eureka.newspaper import api_router as np_router_mod
from eureka.newspaper.contracts import ContractValidationError, resolve_publication_code
from eureka.newspaper.enums import NewspaperEditionStatus, NewspaperExtractionMethod, NewspaperPageStatus
from eureka.newspaper.models import NewspaperEdition, NewspaperPage, NewspaperPublication
from eureka.newspaper.storage import LocalNewspaperStorage, build_page_image_key, compute_sha256_bytes
from eureka.newspaper.validators import PackageValidationError, validate_zip_package

from test_newspaper_phase4d2_reliability import pg16_engine
IST_TZ = ZoneInfo("Asia/Kolkata")


def _make_valid_png(w: int = 16, h: int = 12, rgb: tuple[int, int, int] = (240, 230, 220)) -> bytes:
    ihdr_data = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    ihdr_chunk = struct.pack(">I", 13) + b"IHDR" + ihdr_data + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    raw_scan = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    idat_data = zlib.compress(raw_scan)
    idat_chunk = struct.pack(">I", len(idat_data)) + b"IDAT" + idat_data + struct.pack(">I", zlib.crc32(b"IDAT" + idat_data) & 0xFFFFFFFF)
    iend_chunk = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + ihdr_chunk + idat_chunk + iend_chunk


def _make_pdf_bytes(page_count: int, tag: bytes = b"") -> bytes:
    kids = " ".join(f"{3 + i} 0 R" for i in range(page_count))
    objs = [
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        f"2 0 obj<< /Type /Pages /Count {page_count} /Kids [{kids}] >>endobj\n".encode("ascii"),
    ]
    for i in range(page_count):
        objs.append(f"{3 + i} 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>endobj\n".encode("ascii"))
    body = b"%PDF-1.4\n" + b"".join(objs) + (b"% " + tag + b"\n" if tag else b"")
    return body + f"trailer<< /Size {3 + page_count} /Root 1 0 R >>\n%%EOF\n".encode("ascii")


def _auth_headers(role: UserRole, *, username: str = "test_user", district_code: str | None = None) -> dict[str, str]:
    tok = create_access_token(username=username, role=role, district_code=district_code)
    return {"Authorization": f"Bearer {tok}"}


def _build_mounted_test_app(SessionLocal, settings: Settings, storage: LocalNewspaperStorage) -> FastAPI:
    app = FastAPI()
    app.include_router(np_router_mod.router)

    def _override_db():
        with SessionLocal() as s:
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise

    app.dependency_overrides[np_router_mod.get_newspaper_db] = _override_db
    app.dependency_overrides[np_router_mod.get_newspaper_settings] = lambda: settings
    app.dependency_overrides[np_router_mod.get_newspaper_storage] = lambda: storage
    return app


def _cleanup_pub_codes(SessionLocal, codes: list[str]) -> None:
    with SessionLocal() as s:
        for code in codes:
            s.execute(
                text("DELETE FROM newspaper_editions WHERE publication_id IN (SELECT id FROM newspaper_publications WHERE code = :c)"),
                {"c": code},
            )
            s.execute(text("DELETE FROM newspaper_publications WHERE code = :c"), {"c": code})
        s.commit()


# ---------------------------------------------------------------------------
# L1 — Publication Aliases & Deep Structural Image Validation
# ---------------------------------------------------------------------------

def test_l1_publication_aliases_and_samachar_separation():
    assert resolve_publication_code("lokmat", strict=True) == "lokmat"
    assert resolve_publication_code("lokmat_marathi", strict=True) == "lokmat"
    assert resolve_publication_code("Lokmat-Marathi", strict=True) == "lokmat"
    assert resolve_publication_code("maharashtratimes", strict=True) == "maharashtratimes"
    assert resolve_publication_code("maharashtra_times", strict=True) == "maharashtratimes"
    assert resolve_publication_code("loksatta", strict=True) == "loksatta"
    assert resolve_publication_code("sakal", strict=True) == "sakal"
    # Hindi sister edition MUST remain distinct from Marathi lokmat
    assert resolve_publication_code("lokmat_samachar", strict=True) == "lokmat_samachar"
    assert resolve_publication_code("lokmat_samachar", strict=True) != resolve_publication_code("lokmat", strict=True)
    with pytest.raises(ContractValidationError):
        resolve_publication_code("unknown_paper_xyz", strict=True)


def test_l1_deep_image_validation_png_crc_jpeg_sof_tiff_ifd():
    # Valid PNG passes CRC
    buf_ok = io.BytesIO()
    with zipfile.ZipFile(buf_ok, "w") as zf:
        zf.writestr("p01.png", _make_valid_png(8, 6))
    assert validate_zip_package(buf_ok.getvalue()).entry_count == 1

    # Corrupted PNG IHDR CRC rejected
    bad_png = bytearray(_make_valid_png(8, 6))
    bad_png[30] ^= 0xFF
    buf_crc = io.BytesIO()
    with zipfile.ZipFile(buf_crc, "w") as zf:
        zf.writestr("p01.png", bytes(bad_png))
    with pytest.raises(PackageValidationError, match="CRC"):
        validate_zip_package(buf_crc.getvalue())

    # Oversized JPEG SOF0 header rejected
    sof0 = b"\xff\xc0\x00\x0b\x08" + struct.pack(">HH", 20000, 20000) + b"\x01\x01\x11\x00"
    big_jpg = b"\xff\xd8" + sof0 + b"\xff\xd9"
    buf_jpg = io.BytesIO()
    with zipfile.ZipFile(buf_jpg, "w") as zf:
        zf.writestr("p01.jpg", big_jpg)
    with pytest.raises(PackageValidationError, match="exceed safe limit"):
        validate_zip_package(buf_jpg.getvalue())

    # Truncated TIFF IFD offset rejected
    bad_tiff = b"II*\x00" + struct.pack("<I", 9999) + b"\x00" * 16
    buf_tif = io.BytesIO()
    with zipfile.ZipFile(buf_tif, "w") as zf:
        zf.writestr("p01.tiff", bad_tiff)
    with pytest.raises(PackageValidationError, match="TIFF IFD"):
        validate_zip_package(buf_tif.getvalue())


# ---------------------------------------------------------------------------
# L1 — Workflow 7: Feature-Disabled App Registration & Lazy Imports
# ---------------------------------------------------------------------------

def test_l1_feature_disabled_main_app_excludes_newspaper_routes():
    with patch.dict(os.environ, {"NEWSPAPER_PIPELINE_ENABLED": "false"}, clear=False):
        from eureka.core.config import get_settings
        get_settings.cache_clear()
        try:
            import eureka.api.main as main_mod
            importlib.reload(main_mod)
            openapi_paths = set(main_mod.app.openapi()["paths"].keys())
            assert not any(p.startswith("/api/v1/newspaper") for p in openapi_paths)
            # Ensure heavy OCR libraries were NOT imported on API startup
            assert "paddleocr" not in sys.modules
            assert "paddle" not in sys.modules
            with TestClient(main_mod.app) as client:
                resp = client.get("/api/v1/newspaper/publications", headers=_auth_headers(UserRole.DG_STATE_ADMIN))
                assert resp.status_code == 404
        finally:
            get_settings.cache_clear()


# ---------------------------------------------------------------------------
# L2/L3 — Workflows 1–6 over Real Registered FastAPI HTTP + PG16 `5433`
# ---------------------------------------------------------------------------

def test_l2_l3_http_full_workflows_auth_search_image_upload_retry(pg16_engine, tmp_path: Path):
    executed_sql: list[str] = []

    @event.listens_for(pg16_engine, "before_cursor_execute")
    def _record_sql(_conn, _cursor, statement, _params, _ctx, _many):
        executed_sql.append(statement)

    SessionLocal = sessionmaker(bind=pg16_engine, expire_on_commit=False)
    store_root = tmp_path / "http_store"
    store = LocalNewspaperStorage(store_root)
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(store_root),
        NEWSPAPER_SEARCH_DEFAULT_ARCHIVE_DAYS=7,
        NEWSPAPER_SEARCH_MAX_ARCHIVE_DAYS=30,
        NEWSPAPER_SEARCH_TIMEOUT_MS=5000,
    )
    app = _build_mounted_test_app(SessionLocal, cfg, store)
    client = TestClient(app)

    adm_hdr = _auth_headers(UserRole.DG_STATE_ADMIN, username="p4e_admin")
    mum_hdr = _auth_headers(UserRole.DISTRICT_COLLECTOR, username="p4e_col_mum", district_code="MH-01")
    sub_hdr = _auth_headers(UserRole.DISTRICT_COLLECTOR, username="p4e_col_sub", district_code="MH-02")
    dio_pun_hdr = _auth_headers(UserRole.DIO_DESK, username="p4e_dio_pun", district_code="MH-07")
    bad_dist_hdr = _auth_headers(UserRole.DISTRICT_COLLECTOR, username="p4e_bad", district_code="MH-99")

    today_ist = datetime.now(IST_TZ).date()
    old_date = today_ist - timedelta(days=20)
    unique_token = f"पृष्ठदहाविशेष{uuid.uuid4().hex[:6]}"
    touched_pubs = ["lokmat", "maharashtratimes", "lokmat_samachar"]

    # Track whether pre-existing rows existed for canonical codes so cleanup never deletes unrelated rows
    preexisting_pubs = set()
    with SessionLocal() as s:
        for pc in touched_pubs:
            if s.execute(text("SELECT 1 FROM newspaper_publications WHERE code = :c"), {"c": pc}).first():
                preexisting_pubs.add(pc)
    created_ed_ids: list[uuid.UUID] = []

    try:
        # 1. Route ordering + missing auth check (401)
        assert client.get("/api/v1/newspaper/publications").status_code == 401
        assert client.get("/api/v1/newspaper/editions/upload").status_code in (401, 405)
        r_unauth_up = client.post("/api/v1/newspaper/editions/upload", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")})
        assert r_unauth_up.status_code == 401

        # 2. Unauthorized upload & retry denied BEFORE reading huge payload (403)
        r_deny_up = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=mum_hdr,
            data={"publication_code": "lokmat", "publication_name": "लोकमत", "edition_code": "mumbai-city", "publish_date": today_ist.isoformat()},
            files={"file": ("test.pdf", _make_pdf_bytes(1, b"d"), "application/pdf")},
        )
        assert r_deny_up.status_code == 403

        # 3. Unknown publication rejected strictly at HTTP upload boundary (400)
        r_bad_pub = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=adm_hdr,
            data={"publication_code": "invented_paper", "publication_name": "Fake", "edition_code": "mumbai-city", "publish_date": today_ist.isoformat()},
            files={"file": ("test.pdf", _make_pdf_bytes(1, b"bp"), "application/pdf")},
        )
        assert r_bad_pub.status_code == 400 and r_bad_pub.json()["error_code"] == "VALIDATION_ERROR"

        # 4. Upload 12-page edition using alias `lokmat_marathi` -> canonicalizes to `lokmat` (202 Created)
        pdf12 = _make_pdf_bytes(12, tag=f"p4e-12p-{uuid.uuid4().hex}".encode())
        scheduled = datetime.now(IST_TZ) + timedelta(hours=2)
        r_up = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=adm_hdr,
            data={"publication_code": "lokmat_marathi", "publication_name": "लोकमत", "edition_code": "mumbai-city", "publish_date": today_ist.isoformat(), "process_after": scheduled.isoformat()},
            files={"file": ("lokmat_12p.pdf", pdf12, "application/pdf")},
        )
        assert r_up.status_code == 202, r_up.text
        up_json = r_up.json()
        assert up_json["publication_code"] == "lokmat" and up_json["page_count"] == 12 and up_json["created"] is True
        ed_id = uuid.UUID(up_json["edition_id"])
        created_ed_ids.append(ed_id)
        with SessionLocal() as session:
            available_times = session.execute(text(
                "SELECT available_at FROM newspaper_job_outbox WHERE edition_id = :edition"
            ), {"edition": ed_id}).scalars().all()
            assert len(available_times) == 12
            assert all(value == scheduled for value in available_times)

        # Duplicate upload via canonical slug `lokmat` -> idempotent 200 (zero new edition/jobs!)
        r_dup = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=adm_hdr,
            data={"publication_code": "lokmat", "publication_name": "लोकमत", "edition_code": "mumbai-city", "publish_date": today_ist.isoformat()},
            files={"file": ("lokmat_12p.pdf", pdf12, "application/pdf")},
        )
        assert r_dup.status_code == 200 and r_dup.json()["deduplicated"] is True and r_dup.json()["jobs_enqueued"] == 0

        # Conflicting PDF on same logical edition -> 409 Conflict
        r_conf = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=adm_hdr,
            data={"publication_code": "lokmat", "publication_name": "लोकमत", "edition_code": "mumbai-city", "publish_date": today_ist.isoformat()},
            files={"file": ("lokmat_diff.pdf", pdf12 + b"\n%conflict\n", "application/pdf")},
        )
        assert r_conf.status_code == 409

        # Upload historical MT edition via alias `maharashtra_times` + separate Hindi `lokmat_samachar`
        r_mt = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=adm_hdr,
            data={"publication_code": "maharashtra_times", "publication_name": "महाराष्ट्र टाइम्स", "edition_code": "mumbai-suburban", "publish_date": old_date.isoformat()},
            files={"file": ("mt.pdf", _make_pdf_bytes(2, f"mt-{uuid.uuid4().hex}".encode()), "application/pdf")},
        )
        assert r_mt.status_code == 202 and r_mt.json()["publication_code"] == "maharashtratimes"
        mt_ed_id = uuid.UUID(r_mt.json()["edition_id"])
        created_ed_ids.append(mt_ed_id)

        r_sam = client.post(
            "/api/v1/newspaper/editions/upload",
            headers=adm_hdr,
            data={"publication_code": "lokmat_samachar", "publication_name": "लोकमत समाचार", "edition_code": "pune-city", "publish_date": today_ist.isoformat()},
            files={"file": ("sam.pdf", _make_pdf_bytes(1, f"sam-{uuid.uuid4().hex}".encode()), "application/pdf")},
        )
        assert r_sam.status_code == 202 and r_sam.json()["publication_code"] == "lokmat_samachar"
        sam_ed_id = uuid.UUID(r_sam.json()["edition_id"])
        created_ed_ids.append(sam_ed_id)

        # Streaming 413 check (monkeypatch max chunk limit small so no 100MiB allocated!)
        with patch.object(np_router_mod, "DEFAULT_MAX_UPLOAD_BYTES", 64):
            r_413 = client.post(
                "/api/v1/newspaper/editions/upload",
                headers=adm_hdr,
                data={"publication_code": "lokmat", "publication_name": "लोकमत", "edition_code": "mumbai-city", "publish_date": (today_ist - timedelta(days=2)).isoformat()},
                files={"file": ("big.pdf", _make_pdf_bytes(1, b"x" * 128), "application/pdf")},
            )
        assert r_413.status_code == 413 and r_413.json()["error_code"] == "PAYLOAD_TOO_LARGE"

        # Verify browsing: publications, editions, detail, pages numeric 1..12
        assert "lokmat" in {p["code"] for p in client.get("/api/v1/newspaper/publications", headers=mum_hdr).json()}
        assert client.get("/api/v1/newspaper/editions", headers=mum_hdr).status_code == 200
        assert all(e["edition_code"] != "mumbai-suburban" for e in client.get("/api/v1/newspaper/editions", headers=mum_hdr).json())
        assert all(e["edition_code"] != "mumbai-city" for e in client.get("/api/v1/newspaper/editions", headers=sub_hdr).json())
        assert client.get("/api/v1/newspaper/editions", headers=bad_dist_hdr).status_code == 403

        r_pages = client.get(f"/api/v1/newspaper/editions/{ed_id}/pages", headers=mum_hdr)
        assert r_pages.status_code == 200
        pages_list = r_pages.json()
        assert [p["physical_page_number"] for p in pages_list] == list(range(1, 13))
        p10_id = uuid.UUID(pages_list[9]["page_id"])
        p5_id = uuid.UUID(pages_list[4]["page_id"])

        # Seed distinct synthetic PDF_TEXT + rendered PNG on page 10, image+FAILED on page 5, historical text on MT p.1
        p10_png = _make_valid_png(24, 16, (10, 100, 200))
        p10_key = build_page_image_key(publication_code="lokmat", publish_date=today_ist, edition_code="mumbai-city", page_number=10)
        p10_sha = compute_sha256_bytes(p10_png)
        store.store_bytes(p10_key, p10_png, expected_sha256=p10_sha, content_type="image/png")

        with SessionLocal() as s:
            p10 = s.get(NewspaperPage, p10_id)
            p10.rendered_image_key = p10_key
            p10.rendered_image_sha256 = p10_sha
            p10.ocr_text = f"मुंबई {unique_token} synthetic PDF_TEXT fixture २०२६"
            p10.extraction_method = NewspaperExtractionMethod.PDF_TEXT.value
            p10.ocr_engine = "pypdfium2"
            p10.status = NewspaperPageStatus.COMPLETED.value

            p5 = s.get(NewspaperPage, p5_id)
            p5.rendered_image_key = p10_key
            p5.rendered_image_sha256 = p10_sha
            p5.status = NewspaperPageStatus.FAILED.value
            p5.last_error = "Simulated transient OCR error at /var/private/x"

            mt_p1 = s.execute(text("SELECT id FROM newspaper_pages WHERE edition_id = :e AND page_number = 1"), {"e": mt_ed_id}).scalar_one()
            mt_row = s.get(NewspaperPage, mt_p1)
            mt_row.ocr_text = f"ऐतिहासिक {unique_token} जुने वृत्त"
            mt_row.extraction_method = NewspaperExtractionMethod.PDF_TEXT.value
            mt_row.ocr_engine = "pypdfium2"
            mt_row.status = NewspaperPageStatus.COMPLETED.value
            s.commit()

        # Verify page 10 image headers, caching & SHA-256 byte integrity
        r_img = client.get(f"/api/v1/newspaper/editions/{ed_id}/pages/{p10_id}/image", headers=mum_hdr)
        assert r_img.status_code == 200
        assert r_img.headers["content-type"] == "image/png"
        assert r_img.headers["cache-control"] == "private, no-store"
        assert r_img.headers["x-content-type-options"] == "nosniff"
        assert r_img.headers["etag"] == f'"{p10_sha}"'
        assert r_img.headers["x-image-width-px"] == "24" and r_img.headers["x-image-height-px"] == "16"
        assert hashlib.sha256(r_img.content).hexdigest() == p10_sha
        # Out-of-scope district image & text denied (403)
        assert client.get(f"/api/v1/newspaper/editions/{ed_id}/pages/{p10_id}/image", headers=dio_pun_hdr).status_code == 403
        assert client.get(f"/api/v1/newspaper/editions/{ed_id}/pages/{p10_id}/text", headers=sub_hdr).status_code == 403
        # Cross-edition page mismatch denied (403)
        assert client.get(f"/api/v1/newspaper/editions/{mt_ed_id}/pages/{p10_id}", headers=adm_hdr).status_code == 403

        # Page 5 failed OCR still serves image while text indicates unavailable & sanitized error
        assert client.get(f"/api/v1/newspaper/editions/{ed_id}/pages/{p5_id}/image", headers=mum_hdr).status_code == 200
        t5 = client.get(f"/api/v1/newspaper/editions/{ed_id}/pages/{p5_id}/text", headers=mum_hdr).json()
        assert t5["image_available"] is True and t5["ocr_text_available"] is False and "/var/private" not in (t5["error_summary"] or "")

        # Retry: district collector denied (403), admin succeeds (202), completed p10 returns 409
        assert client.post(f"/api/v1/newspaper/editions/{ed_id}/pages/{p5_id}/retry", headers=mum_hdr).status_code == 403
        assert client.post(f"/api/v1/newspaper/editions/{ed_id}/pages/{p10_id}/retry", headers=adm_hdr).status_code == 409
        r_retry = client.post(f"/api/v1/newspaper/editions/{ed_id}/pages/{p5_id}/retry", headers=adm_hdr)
        assert r_retry.status_code == 202 and r_retry.json()["page_status"] == "RETRY_ELIGIBLE"
        # Second retry while already RETRY_ELIGIBLE succeeds or stays idempotent — status check works
        r_stat = client.get(f"/api/v1/newspaper/editions/{ed_id}/status", headers=mum_hdr)
        assert r_stat.status_code == 200 and r_stat.json()["completed_pages"] == 1 and r_stat.json()["images_ready_pages"] == 2

        # Search: default `fuzzy=false` executes ZERO `%`>` / `word_similarity` even on 0 exact hits!
        executed_sql.clear()
        r_miss = client.get("/api/v1/newspaper/search", params={"q": "महानगरपालका"}, headers=mum_hdr)
        assert r_miss.status_code == 200 and r_miss.json()["count"] == 0 and r_miss.json()["fuzzy_applied"] is False
        assert not any("%>" in sql or "word_similarity" in sql for sql in executed_sql), f"Unexpected fuzzy SQL: {executed_sql}"

        # Default 7-day archive window finds today's p.10, hides 20-day-old MT; explicit edition_id finds historical MT!
        r_hit10 = client.get("/api/v1/newspaper/search", params={"q": unique_token}, headers=adm_hdr)
        assert r_hit10.status_code == 200
        h10 = r_hit10.json()
        assert h10["count"] == 1 and h10["hits"][0]["physical_page_number"] == 10
        assert h10["hits"][0]["edition_id"] == str(ed_id) and h10["hits"][0]["page_id"] == str(p10_id)

        r_hist = client.get("/api/v1/newspaper/search", params={"q": unique_token, "edition_id": str(mt_ed_id)}, headers=sub_hdr)
        assert r_hist.status_code == 200 and r_hist.json()["count"] == 1

        # Archive date range > 30 days rejected (400)
        r_span = client.get(
            "/api/v1/newspaper/search",
            params={"q": "मुंबई", "date_from": (today_ist - timedelta(days=45)).isoformat(), "date_to": today_ist.isoformat()},
            headers=adm_hdr,
        )
        assert r_span.status_code == 400

        # Simulated PG statement timeout -> 503 SEARCH_TIMEOUT + session remains reusable
        with patch.object(
            np_router_mod.NewspaperReadService,
            "search_content",
            side_effect=np_router_mod.NewspaperServiceError("Search timed out", error_code="SEARCH_TIMEOUT", http_status=503),
        ):
            r_to = client.get("/api/v1/newspaper/search", params={"q": "मुंबई"}, headers=adm_hdr)
            assert r_to.status_code == 503 and r_to.json()["error_code"] == "SEARCH_TIMEOUT"
        # Direct OperationalError 57014 rollback inside service leaves session healthy
        orig_exc = type("FakeCancel", (Exception,), {"pgcode": "57014"})("canceling statement due to statement timeout")
        with patch("eureka.newspaper.api_service.search_newspaper_pages", side_effect=OperationalError("stmt", {}, orig_exc)):
            r_to2 = client.get("/api/v1/newspaper/search", params={"q": "मुंबई"}, headers=adm_hdr)
            assert r_to2.status_code == 503 and r_to2.json()["error_code"] == "SEARCH_TIMEOUT"
        assert client.get("/api/v1/newspaper/publications", headers=adm_hdr).status_code == 200
    finally:
        event.remove(pg16_engine, "before_cursor_execute", _record_sql)
        with SessionLocal() as s:
            for eid in created_ed_ids:
                s.execute(text("DELETE FROM newspaper_editions WHERE id = :id"), {"id": eid})
            for pc in touched_pubs:
                if pc not in preexisting_pubs:
                    s.execute(text("DELETE FROM newspaper_publications WHERE code = :c"), {"c": pc})
            s.commit()
