"""Unit tests for Phase 3 multi-channel ingestion (RSS, Print OCR, Whisper STT)."""

from __future__ import annotations

import base64
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = BACKEND_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from eureka.api.auth import create_access_token
from eureka.api.main import app
from eureka.core.celery_app import celery_app
from eureka.ingestion import print_ocr, rss_connector, whisper_stt
from eureka.models.base import Base
from eureka.models.enums import UserRole
from eureka.models.orm import Clipping, RawEvent, TranscriptSegment


def _make_sqlite_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, SessionLocal


def test_rss_parse_multilingual_district_tagging_and_xxe_guard():
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Maharashtra News</title>
        <item>
          <title>बीड जिल्ह्यात खरीप पीक विमा वाटपाला गती</title>
          <link>https://example.gov.in/beed-crop-insurance</link>
          <description>बीड आणि धाराशिव मधील शेतकऱ्यांना मोठा दिलासा मिळाला आहे.</description>
          <pubDate>Mon, 21 Dec 2026 09:00:00 GMT</pubDate>
        </item>
        <item>
          <title>Pune metro Phase-3 expansion approved</title>
          <link>https://example.gov.in/pune-metro</link>
          <description>Cabinet clears corridor improvements across Pune and Palghar.</description>
          <pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate>
        </item>
      </channel>
    </rss>"""
    items = rss_connector.parse_rss_feed(rss_xml, default_language="mr", outlet="TestOutlet")
    assert len(items) == 2

    assert items[0].language == "mr"
    assert "MH-20" in items[0].district_codes  # Beed
    assert "MH-14" in items[0].district_codes  # Dharashiv
    assert items[0].primary_district_code == "MH-20"

    assert items[1].language == "en"
    assert "MH-07" in items[1].district_codes  # Pune
    assert "MH-03" in items[1].district_codes  # Palghar

    with pytest.raises(ValueError, match="DOCTYPE"):
        rss_connector.parse_rss_feed("<!DOCTYPE foo><rss><channel></channel></rss>")


def test_rss_ssrf_blocks_private_targets_and_redirects(monkeypatch):
    with pytest.raises(ValueError):
        rss_connector.fetch_rss_xml("http://127.0.0.1:8000/feed.xml")

    with pytest.raises(ValueError):
        rss_connector.fetch_rss_xml("http://169.254.169.254/latest/meta-data/")

    # Public initial URL redirecting to RFC1918 private network must fail on hop 2
    monkeypatch.setattr(
        rss_connector,
        "validate_public_http_url",
        lambda u: (_ for _ in ()).throw(ValueError("blocked private target"))
        if "10.0.0.5" in u
        else u,
    )

    class FakeResponse:
        def __init__(self, status_code: int, headers: dict, text: str = ""):
            self.status_code = status_code
            self.headers = headers
            self.text = text
            self.content = text.encode("utf-8")

        @property
        def is_redirect(self) -> bool:
            return self.status_code in {301, 302, 307, 308}

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            return FakeResponse(302, {"location": "http://10.0.0.5/internal.xml"})

    monkeypatch.setattr(rss_connector.httpx, "Client", FakeClient)
    with pytest.raises(ValueError, match="blocked private target"):
        rss_connector.fetch_rss_xml("https://public.example.gov.in/rss.xml")


def test_rss_ingest_deduplication_and_irf_dispatch(monkeypatch):
    engine, SessionLocal = _make_sqlite_session()
    try:
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <item>
              <title>ठाणे व पालघर पाणीपुरवठा योजना</title>
              <link>https://news.example.org/thane-water</link>
              <description>ठाणे आणि पालघर जिल्ह्यात नवीन जलवाहिनी प्रकल्प.</description>
            </item>
          </channel>
        </rss>"""
        monkeypatch.setattr(rss_connector, "fetch_rss_xml", lambda url: rss_xml)

        dispatched_ids = []
        import eureka.irf_binding.binding_tasks as binding_tasks

        monkeypatch.setattr(
            binding_tasks.normalize_and_bind_task,
            "delay",
            lambda raw_id: dispatched_ids.append(raw_id),
        )

        feed_cfg = {
            "name": "Test Konkan RSS",
            "url": "https://news.example.org/rss.xml",
            "language": "mr",
            "outlet": "Test Konkan",
        }
        with SessionLocal() as session:
            first = rss_connector.ingest_rss_feed(session, feed_cfg, dispatch_pipeline=True)
            second = rss_connector.ingest_rss_feed(session, feed_cfg, dispatch_pipeline=True)
            rows = session.execute(select(RawEvent)).scalars().all()

        assert first["status"] == "completed"
        assert first["ingested"] == 1
        assert first["dispatched_to_irf"] == 1
        assert second["ingested"] == 0
        assert second["duplicates_skipped"] == 1
        assert len(rows) == 1
        # The headline names two districts, so the story is statewide and keeps both.
        assert rows[0].raw_metadata["district_code"] is None
        assert rows[0].raw_metadata["district_codes"] == ["MH-04", "MH-03"]
        assert dispatched_ids == [str(rows[0].id)]
        assert celery_app.conf.task_routes["eureka.ingestion.rss_connector.*"]["queue"] == "quad_ingestion"
        assert "poll-multichannel-rss-feeds" in celery_app.conf.beat_schedule
    finally:
        engine.dispose()


def test_print_ocr_graceful_degradation_and_bounds(monkeypatch):
    extractor = print_ocr.PrintOcrExtractor(max_bytes=128)
    with pytest.raises(ValueError, match="Unsupported image MIME type"):
        extractor.extract_text(b"abc", mime_type="application/pdf")

    with pytest.raises(ValueError, match="exceeds max allowed"):
        extractor.extract_text(b"x" * 256, mime_type="image/png")

    monkeypatch.setattr(print_ocr.PrintOcrExtractor, "_has_tesseract_binary", staticmethod(lambda: False))
    degraded = extractor.extract_text(b"fake-png-bytes", mime_type="image/png")
    assert degraded.ocr_available is False
    assert degraded.ocr_status == "unavailable"
    assert degraded.text == ""


def test_print_ocr_happy_path_with_mocked_pytesseract(monkeypatch):
    class FakeImageCtx:
        size = (800, 600)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_pil_image = SimpleNamespace(
        MAX_IMAGE_PIXELS=None,
        open=lambda buf: FakeImageCtx(),
    )
    fake_pytesseract = SimpleNamespace(
        image_to_string=lambda img, lang="": "पुणे आणि सातारा जिल्ह्यात मुसळधार पाऊस आणि पूर नियंत्रण उपाय."
    )

    monkeypatch.setattr(
        print_ocr.PrintOcrExtractor,
        "_import_ocr_libs",
        staticmethod(lambda: (fake_pil_image, fake_pytesseract)),
    )
    monkeypatch.setattr(print_ocr.PrintOcrExtractor, "_has_tesseract_binary", staticmethod(lambda: True))

    extractor = print_ocr.PrintOcrExtractor()
    res = extractor.extract_text(b"\x89PNG\r\n\x1a\n...", mime_type="image/png", languages="mar+hin+eng")
    assert res.ocr_available is True
    assert res.ocr_status == "ok"
    assert res.language == "mr"
    assert "MH-07" in res.district_codes
    assert "MH-08" in res.district_codes


def test_print_clipping_endpoint_rbac_scope_and_degraded_persistence(monkeypatch):
    engine, SessionLocal = _make_sqlite_session()

    def override_get_db():
        with SessionLocal() as session:
            yield session

    dispatched = []
    import eureka.irf_binding.binding_tasks as binding_tasks

    monkeypatch.setattr(
        binding_tasks.normalize_and_bind_task,
        "delay",
        lambda raw_id: dispatched.append(raw_id),
    )
    monkeypatch.setattr(print_ocr.PrintOcrExtractor, "_has_tesseract_binary", staticmethod(lambda: False))

    app.dependency_overrides[print_ocr.get_db] = override_get_db
    try:
        client = TestClient(app)

        # Unauthenticated must be rejected
        unauth = client.post("/api/v1/ingestion/print-clipping", json={"headline": "Test", "district_code": "MH-03"})
        assert unauth.status_code in (401, 403)

        collector_palghar = create_access_token("collector_palghar", UserRole.DISTRICT_COLLECTOR, district_code="MH-03")
        admin_token = create_access_token("state_admin", UserRole.DG_STATE_ADMIN)

        # Out-of-scope district (Palghar collector submitting for Thane MH-04) -> 403
        forbidden = client.post(
            "/api/v1/ingestion/print-clipping",
            headers={"Authorization": f"Bearer {collector_palghar}"},
            json={
                "headline": "Thane water review",
                "district_code": "MH-04",
                "outlet": "Lokmat",
            },
        )
        assert forbidden.status_code == 403

        # In-scope clipping with degraded OCR image + Marathi headline -> 200
        img_b64 = base64.b64encode(b"fake-png-bytes").decode("ascii")
        allowed = client.post(
            "/api/v1/ingestion/print-clipping",
            headers={"Authorization": f"Bearer {collector_palghar}"},
            json={
                "headline": "पालघर जिल्हा ग्रामपंचायत डिजिटल सेवा अभियान",
                "outlet": "Sakal Print",
                "district_code": "MH-03",
                "image_base64": img_b64,
                "mime_type": "image/png",
            },
        )
        assert allowed.status_code == 200
        body = allowed.json()
        assert body["district_code"] == "MH-03"
        assert body["ocr"]["status"] == "unavailable"
        assert body["provenance"] == "print_clipping_degraded"
        assert body["dispatched"] is True

        # State admin across another district -> 200
        admin_resp = client.post(
            "/api/v1/ingestion/print-clipping",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={
                "headline": "बीड कृषी मदत शिबिर",
                "outlet": "Divya Marathi",
            },
        )
        assert admin_resp.status_code == 200
        assert admin_resp.json()["district_code"] == "MH-20"

        with SessionLocal() as session:
            clippings = session.execute(select(Clipping)).scalars().all()
            assert len(clippings) == 2
            assert len(dispatched) == 2
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_whisper_stt_fail_closed_and_mocked_persistence(tmp_path, monkeypatch):
    whisper_stt.WhisperSttService.reset_instance()

    # 1. Fail closed when model directory is missing
    missing_dir = tmp_path / "missing_whisper"
    svc_missing = whisper_stt.WhisperSttService(model_dir=str(missing_dir))
    with pytest.raises(whisper_stt.WhisperUnavailableError):
        svc_missing.transcribe_audio_bytes(b"RIFF....", stream_id="tv_marathi_live")

    # 2. Mocked faster_whisper with populated model dir
    model_dir = tmp_path / "whisper_small_int8"
    model_dir.mkdir()
    (model_dir / "model.bin").write_bytes(b"int8-weights")

    class FakeWhisperModel:
        def __init__(self, model_path, device="cpu", compute_type="int8", cpu_threads=4):
            self.model_path = model_path
            self.device = device
            self.compute_type = compute_type
            self.cpu_threads = cpu_threads

        def transcribe(self, path, language=None, vad_filter=True):
            segs = [
                SimpleNamespace(start=0.0, end=5.2, text="पालघर जिल्ह्यातील मच्छीमारांसाठी विशेष मदत जाहीर."),
                SimpleNamespace(start=5.2, end=10.8, text="बीड किसानों के लिए राहत पैकेज जारी किया गया है।"),
            ]
            return segs, SimpleNamespace(language="mr")

    monkeypatch.setattr(whisper_stt, "_import_whisper_model_cls", lambda: FakeWhisperModel)
    svc = whisper_stt.WhisperSttService(model_dir=str(model_dir), model_size="small", compute_type="int8")
    chunks = svc.transcribe_audio_bytes(b"RIFF0000WAVEfmt", stream_id="sahaydri_live", offset_seconds=12.0)

    assert len(chunks) == 2
    assert chunks[0]["start_time"] == 12.0
    assert chunks[0]["end_time"] == 17.2
    assert chunks[0]["language"] == "mr"
    assert chunks[0]["district_codes"] == ["MH-03"]
    assert chunks[1]["language"] == "hi"
    assert chunks[1]["district_codes"] == ["MH-20"]

    engine, SessionLocal = _make_sqlite_session()
    try:
        dispatched_ext = []
        dispatched_irf = []
        import eureka.irf_binding.binding_tasks as binding_tasks
        import eureka.workers.extraction_tasks as extraction_tasks

        monkeypatch.setattr(
            extraction_tasks.extract_transcript_segments_task,
            "delay",
            lambda **kwargs: dispatched_ext.append(kwargs),
        )
        monkeypatch.setattr(
            binding_tasks.normalize_and_bind_task,
            "delay",
            lambda raw_id: dispatched_irf.append(raw_id),
        )

        with SessionLocal() as session:
            outcome = whisper_stt.persist_and_dispatch_whisper_segments(
                session,
                stream_id="sahaydri_live",
                segments=chunks,
                dispatch_pipeline=True,
            )
            persisted = session.execute(select(TranscriptSegment)).scalars().all()

        assert outcome["status"] == "completed"
        assert outcome["segments_persisted"] == 2
        assert outcome["district_codes"] == ["MH-03", "MH-20"]
        assert outcome["dispatched"] == {"extraction": True, "sentiment_binding": True}
        assert len(persisted) == 2
        assert all(row.provider == "faster_whisper" and row.model == "small-int8" for row in persisted)
        assert len(dispatched_ext) == 1
        assert dispatched_irf == [outcome["raw_event_id"]]
        assert celery_app.conf.task_routes["eureka.ingestion.whisper_stt.*"]["queue"] == "ml_inference"
    finally:
        engine.dispose()
        whisper_stt.WhisperSttService.reset_instance()
