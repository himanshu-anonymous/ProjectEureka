"""Unit tests for multimodal Print OCR ml_inference delegation and offline INT8 Whisper."""

from __future__ import annotations

import base64
import sys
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
from eureka.ingestion import print_ocr
from eureka.models.base import Base
from eureka.models.enums import UserRole
from eureka.models.orm import Clipping
from eureka.processor import multimodal_tasks


def _make_sqlite_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, SessionLocal


def test_dockerfile_ml_has_multimodal_packages_and_api_stays_lean():
    dockerfile_api = (BACKEND_ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerfile_ml = (BACKEND_ROOT / "Dockerfile.ml").read_text(encoding="utf-8")

    for pkg in (
        "tesseract-ocr",
        "tesseract-ocr-mar",
        "tesseract-ocr-hin",
        "tesseract-ocr-eng",
        "pytesseract",
        "Pillow",
        "faster-whisper",
    ):
        assert pkg in dockerfile_ml
        assert pkg not in dockerfile_api


def test_celery_multimodal_tasks_routed_to_ml_inference():
    routes = celery_app.conf.task_routes
    assert routes["eureka.processor.multimodal_tasks.*"]["queue"] == "ml_inference"
    assert "eureka.processor.multimodal_tasks.extract_print_ocr_task" in celery_app.tasks
    assert "eureka.processor.multimodal_tasks.transcribe_audio_local_task" in celery_app.tasks


def test_extract_print_ocr_task_on_ml_worker_with_mocked_tesseract(monkeypatch):
    class FakeImageCtx:
        size = (1024, 768)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_pil_image = SimpleNamespace(
        MAX_IMAGE_PIXELS=None,
        open=lambda _buf: FakeImageCtx(),
    )
    captured_langs = []

    def fake_image_to_string(_img, lang=""):
        captured_langs.append(lang)
        return "पुणे आणि सातारा जिल्ह्यात मुसळधार पाऊस."

    fake_pytesseract = SimpleNamespace(image_to_string=fake_image_to_string)
    monkeypatch.setattr(
        print_ocr.PrintOcrExtractor,
        "_import_ocr_libs",
        staticmethod(lambda: (fake_pil_image, fake_pytesseract)),
    )
    monkeypatch.setattr(print_ocr.PrintOcrExtractor, "_has_tesseract_binary", staticmethod(lambda: True))

    img_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake-png").decode("ascii")
    res = multimodal_tasks.extract_print_ocr_task(
        image_base64=img_b64,
        mime_type="image/png",
        languages="mar+hin+eng",
    )
    assert captured_langs == ["mar+hin+eng"]
    assert res["ocr_available"] is True
    assert res["ocr_status"] == "ok"
    assert "पुणे" in res["text"]
    assert res["language"] == "mr"
    assert "MH-07" in res["district_codes"]
    assert res["provenance"] == "print_clipping_ocr"


def test_print_clipping_delegates_to_ml_inference_when_local_tesseract_missing(monkeypatch):
    engine, SessionLocal = _make_sqlite_session()

    def override_get_db():
        with SessionLocal() as session:
            yield session

    dispatched = []
    remote_calls = []
    import eureka.irf_binding.binding_tasks as binding_tasks

    monkeypatch.setattr(
        binding_tasks.normalize_and_bind_task,
        "delay",
        lambda raw_id: dispatched.append(raw_id),
    )
    monkeypatch.setattr(print_ocr.PrintOcrExtractor, "_has_tesseract_binary", staticmethod(lambda: False))

    def fake_apply_async(*, kwargs=None, queue=None, **_rest):
        remote_calls.append({"kwargs": kwargs, "queue": queue})
        return SimpleNamespace(
            get=lambda timeout=None: {
                "ocr_available": True,
                "ocr_status": "ok",
                "text": "पालघर जिल्हा खरीप पीक विमा मदत जाहीर.",
                "language": "mr",
                "district_codes": ["MH-03"],
                "detail": None,
                "provenance": "print_clipping_ocr",
            }
        )

    monkeypatch.setattr(print_ocr.extract_print_ocr_task, "apply_async", fake_apply_async)
    app.dependency_overrides[print_ocr.get_db] = override_get_db
    try:
        client = TestClient(app)
        token = create_access_token("collector_palghar", UserRole.DISTRICT_COLLECTOR, district_code="MH-03")
        img_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nclipping-scan").decode("ascii")

        resp = client.post(
            "/api/v1/ingestion/print-clipping",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "outlet": "Sakal Print",
                "district_code": "MH-03",
                "image_base64": img_b64,
                "mime_type": "image/png",
                "languages": "mar+hin+eng",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ingested"
        assert body["provenance"] == "print_clipping_ocr"
        assert body["ocr"]["available"] is True
        assert body["ocr"]["status"] == "ok"
        assert "पालघर" in body["text"]
        assert body["district_code"] == "MH-03"
        assert body["dispatched"] is True

        assert len(remote_calls) == 1
        assert remote_calls[0]["queue"] == "ml_inference"
        assert remote_calls[0]["kwargs"]["languages"] == "mar+hin+eng"

        with SessionLocal() as session:
            saved = session.execute(select(Clipping)).scalar_one()
            assert saved.provenance == "print_clipping_ocr"
            assert "पालघर" in saved.summary
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_print_clipping_falls_back_gracefully_on_ml_inference_timeout(monkeypatch):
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

    def fake_timeout_apply_async(*, kwargs=None, queue=None, **_rest):
        def _raise_timeout(timeout=None):
            raise TimeoutError(f"ml_inference timed out after {timeout}s")

        return SimpleNamespace(get=_raise_timeout)

    monkeypatch.setattr(print_ocr.extract_print_ocr_task, "apply_async", fake_timeout_apply_async)
    app.dependency_overrides[print_ocr.get_db] = override_get_db
    try:
        client = TestClient(app)
        token = create_access_token("collector_palghar", UserRole.DISTRICT_COLLECTOR, district_code="MH-03")
        img_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nclipping-scan").decode("ascii")

        resp = client.post(
            "/api/v1/ingestion/print-clipping",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "headline": "पालघर पाणीपुरवठा आढावा बैठक",
                "outlet": "Loksatta",
                "district_code": "MH-03",
                "image_base64": img_b64,
                "mime_type": "image/png",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ingested"
        assert body["provenance"] == "print_clipping_degraded"
        assert body["ocr"]["available"] is False
        assert body["ocr"]["status"] == "unavailable"
        assert body["dispatched"] is True
        assert len(dispatched) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_offline_whisper_engine_int8_local_files_only_and_fail_closed(tmp_path, monkeypatch):
    multimodal_tasks.OfflineWhisperEngine.reset_instance()

    # 1. Fail closed when WHISPER_MODEL_DIR is missing or empty
    missing_dir = tmp_path / "missing_whisper"
    monkeypatch.setenv("WHISPER_MODEL_DIR", str(missing_dir))
    not_ready = multimodal_tasks.check_whisper_offline_ready()
    assert not_ready["ready"] is False
    assert not_ready["model_files_present"] is False
    assert not_ready["compute_type"] == "int8"
    assert not_ready["local_files_only"] is True

    engine_missing = multimodal_tasks.OfflineWhisperEngine(model_dir=missing_dir)
    with pytest.raises(FileNotFoundError, match="Offline Whisper model directory missing"):
        engine_missing.transcribe_audio_bytes(b"RIFF0000WAVEfmt")

    task_unavailable = multimodal_tasks.transcribe_audio_local_task(
        audio_base64=base64.b64encode(b"RIFF0000WAVEfmt").decode("ascii"),
        model_dir=str(missing_dir),
    )
    assert task_unavailable["status"] == "unavailable"
    assert task_unavailable["compute_type"] == "int8"
    assert task_unavailable["local_files_only"] is True
    assert task_unavailable["segments"] == []

    # 2. Populated model dir with mocked faster_whisper loads compute_type="int8" & local_files_only=True
    model_dir = tmp_path / "models_whisper"
    model_dir.mkdir()
    (model_dir / "model.bin").write_bytes(b"ct2-int8-weights")
    monkeypatch.setenv("WHISPER_MODEL_DIR", str(model_dir))
    monkeypatch.setattr(multimodal_tasks.importlib.util, "find_spec", lambda name: object() if name == "faster_whisper" else None)

    ready = multimodal_tasks.check_whisper_offline_ready()
    assert ready["ready"] is True
    assert ready["model_files_present"] is True
    assert ready["package_installed"] is True

    init_calls = []

    class FakeWhisperModel:
        def __init__(self, model_path, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True):
            init_calls.append(
                {
                    "model_path": model_path,
                    "device": device,
                    "compute_type": compute_type,
                    "cpu_threads": cpu_threads,
                    "local_files_only": local_files_only,
                }
            )

        def transcribe(self, _audio_path, language=None, vad_filter=True):
            return (
                [
                    SimpleNamespace(
                        start=0.0,
                        end=4.5,
                        text="नाशिक आणि जळगाव जिल्ह्यांसाठी सिंचन योजना मंजूर.",
                    )
                ],
                SimpleNamespace(language="mr"),
            )

    monkeypatch.setattr(multimodal_tasks, "_import_whisper_model_cls", lambda: FakeWhisperModel)

    audio_b64 = base64.b64encode(b"RIFF0000WAVEfmt-audio").decode("ascii")
    res = multimodal_tasks.transcribe_audio_local_task(
        audio_base64=audio_b64,
        stream_id="sahaydri_live",
        model_dir=str(model_dir),
    )
    assert res["status"] == "completed"
    assert res["provider"] == "faster_whisper"
    assert res["compute_type"] == "int8"
    assert res["local_files_only"] is True
    assert len(res["segments"]) == 1
    assert res["segments"][0]["language"] == "mr"
    assert "MH-21" in res["segments"][0]["district_codes"]  # Nashik
    assert "MH-22" in res["segments"][0]["district_codes"]  # Jalgaon

    assert len(init_calls) == 1
    assert init_calls[0]["model_path"] == str(model_dir)
    assert init_calls[0]["device"] == "cpu"
    assert init_calls[0]["compute_type"] == "int8"
    assert init_calls[0]["local_files_only"] is True

    multimodal_tasks.OfflineWhisperEngine.reset_instance()
