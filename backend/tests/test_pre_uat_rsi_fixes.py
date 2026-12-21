"""Regression tests for all 4 pre-UAT RSI hardening fixes."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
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
from eureka.api.routers import alerts_router, hermes_router, predictive_router
from eureka.copilot import evidence_index
from eureka.copilot.config import CopilotSettings
from eureka.copilot.local_embedder import LocalOnnxEmbedder
from eureka.core.celery_app import celery_app
from eureka.core.reference_data import DISTRICTS, REVENUE_DIVISIONS, VALID_DISTRICT_CODES
from eureka.ingestion.district_tagger import extract_district_codes_from_text
from eureka.irf_binding.engine import SemIfOpenJevBindingEngine, TextNormalizer
from eureka.models.base import Base
from eureka.models.enums import DetectedLanguage, SourceLane, UserRole
from eureka.models.orm import (
    CanonicalEvent,
    FactCheckTicket,
    IngestionRun,
    NormalizedRecord,
    OutboxEvent,
    RawEvent,
    SourceRegistry,
)


def _make_sqlite_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, SessionLocal


def _seed_raw_event(session, *, raw_content: str, raw_metadata: dict) -> RawEvent:
    src = SourceRegistry(
        id=uuid.uuid4(),
        name=f"src-{uuid.uuid4().hex[:8]}",
        lane=SourceLane.LANE_3_SCRAPE_WEB,
        base_url="https://example.gov.in/feed.xml",
        is_active=True,
    )
    session.add(src)
    session.flush()

    run = IngestionRun(
        id=uuid.uuid4(),
        source_id=src.id,
        status="completed",
    )
    session.add(run)
    session.flush()

    raw = RawEvent(
        id=uuid.uuid4(),
        ingestion_run_id=run.id,
        source_id=src.id,
        lane=SourceLane.LANE_3_SCRAPE_WEB,
        payload_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        raw_content=raw_content,
        raw_metadata=raw_metadata,
    )
    session.add(raw)
    session.flush()
    return raw


# ---------------------------------------------------------------------------
# Fix 1: SemIfOpenJevBindingEngine.bind_record canonical MH-01..MH-36 binding
# ---------------------------------------------------------------------------


def test_bind_record_normalizes_district_codes_and_preserves_raw_metadata():
    engine, SessionLocal = _make_sqlite_session()
    try:
        with SessionLocal() as session:
            # Case A: raw_metadata carries explicit lowercase/unpadded district_code -> preserve MH-04
            raw_a = _seed_raw_event(
                session,
                raw_content="Drinking water review held today across municipal wards.",
                raw_metadata={"title": "Civic Review", "district_code": "mh-4"},
            )
            norm_a = NormalizedRecord(
                id=uuid.uuid4(),
                raw_event_id=raw_a.id,
                title="Civic Review",
                cleaned_text="Drinking water review held today across municipal wards.",
                detected_language=DetectedLanguage.ENGLISH,
                script="Latin",
                normalized_timestamp=datetime.now(timezone.utc),
                entities={"district": "Mumbai"},
                claims=[],
            )
            session.add(norm_a)
            session.flush()
            canon_a, _ = SemIfOpenJevBindingEngine.bind_record(session, norm_a)
            assert canon_a.district_code == "MH-04"
            assert canon_a.district_name == "Thane"

            # Case B: raw city string in entities ('Mumbai', 'Pune', 'Nagpur', 'Beed') -> canonical MH-XX
            for city, expected_code, expected_name in [
                ("Mumbai", "MH-01", "Mumbai City"),
                ("Pune", "MH-07", "Pune"),
                ("Nagpur", "MH-31", "Nagpur"),
                ("Beed", "MH-20", "Beed"),
            ]:
                raw_city = _seed_raw_event(
                    session,
                    raw_content=f"Distinct {city} administration directive {uuid.uuid4().hex}",
                    raw_metadata={"title": f"{city} update"},
                )
                norm_city = NormalizedRecord(
                    id=uuid.uuid4(),
                    raw_event_id=raw_city.id,
                    title=f"{city} update",
                    cleaned_text=f"Unique {city} administrative briefing {uuid.uuid4().hex}",
                    detected_language=DetectedLanguage.ENGLISH,
                    script="Latin",
                    normalized_timestamp=datetime.now(timezone.utc),
                    entities={"district": city},
                    claims=[],
                )
                session.add(norm_city)
                session.flush()
                canon_city, _ = SemIfOpenJevBindingEngine.bind_record(session, norm_city)
                assert canon_city.district_code == expected_code
                assert canon_city.district_code in VALID_DISTRICT_CODES
                assert canon_city.district_name == expected_name

            # Case C: sentinel 'MH-GENERAL' with no district anywhere -> None (never 'MH-GENERAL')
            raw_gen = _seed_raw_event(
                session,
                raw_content=f"Statewide circular on digital governance {uuid.uuid4().hex}",
                raw_metadata={"title": "Statewide circular"},
            )
            norm_gen = NormalizedRecord(
                id=uuid.uuid4(),
                raw_event_id=raw_gen.id,
                title="Statewide circular",
                cleaned_text=f"Statewide circular on digital governance {uuid.uuid4().hex}",
                detected_language=DetectedLanguage.ENGLISH,
                script="Latin",
                normalized_timestamp=datetime.now(timezone.utc),
                entities={"district": "MH-GENERAL"},
                claims=[],
            )
            session.add(norm_gen)
            session.flush()
            canon_gen, _ = SemIfOpenJevBindingEngine.bind_record(session, norm_gen)
            assert canon_gen.district_code is None
            assert canon_gen.district_name == "Maharashtra"

            outboxes = session.execute(select(OutboxEvent)).scalars().all()
            for ob in outboxes:
                dc = ob.payload.get("district_code")
                assert dc is None or dc in VALID_DISTRICT_CODES
                assert dc not in {"Mumbai", "Pune", "Nagpur", "Beed", "MH-GENERAL"}

        # TextNormalizer preserves raw_metadata['district_code'] and normalizes Marathi text
        norm_res = TextNormalizer.normalize(
            "पुण्यात पाणीपुरवठा आढावा बैठक संपन्न झाली.",
            {"title": "बैठक", "district_code": "MH-07"},
        )
        assert norm_res.entities["district_code"] == "MH-07"
        assert norm_res.entities["district"] == "Pune"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Fix 2: Multilingual district_tagger across 36 districts & collision guards
# ---------------------------------------------------------------------------


def test_district_tagger_jalgaon_parbhani_and_all_36_districts():
    # Exact regression headline: Jalgaon (MH-22) must never falsely collide with Parbhani (MH-19)
    assert extract_district_codes_from_text("जळगावचे तीन पोलिस कर्मचारी निलंबित") == ["MH-22"]
    assert extract_district_codes_from_text("परभणीत पावसाचा इशारा") == ["MH-19"]

    # Compound disambiguation: Jalgaon Jamod (Buldhana MH-27) vs Jalgaon (MH-22)
    assert extract_district_codes_from_text("जळगाव जामोद येथे कृषी मेळावा") == ["MH-27"]
    assert extract_district_codes_from_text("नवी मुंबई महापालिका बैठक") == ["MH-04"]

    # Zero false substring collisions on English/Marathi words containing short taluka names
    assert extract_district_codes_from_text(
        "Municipal management suspended waiting railway inquiry for lokkalyan"
    ) == []

    # Verify Marathi/Hindi/English & taluka coverage across all 36 canonical districts
    representative_samples = {
        "MH-01": "कुलाबा आणि मंत्रालय परिसरात बैठक",
        "MH-02": "अंधेरी व बोरिवली उपनगरात पाणीपुरवठा",
        "MH-03": "वसई-विरार आणि डहाणू येथे आरोग्य शिबिर",
        "MH-04": "ठाण्यात आणि डोंबिवलीत वाहतूक नियंत्रण",
        "MH-05": "अलिबाग आणि पनवेल महामार्ग दुरुस्ती",
        "MH-06": "चिपळूण व रत्नागिरीत पावसाची नोंद",
        "MH-07": "पुण्यात आणि बारामतीत सिंचन आढावा",
        "MH-08": "साताऱ्यात व कराडमध्ये पीक पाहणी",
        "MH-09": "सोलापुरात व पंढरपुरात वारी नियोजन",
        "MH-10": "कोल्हापुरात आणि इचलकरंजीत पूरस्थिती आढावा",
        "MH-11": "मिरज आणि सांगलीत जिल्हाधिकारी बैठक",
        "MH-12": "सावंतवाडी व सिंधुदुर्गात पर्यटन विकास",
        "MH-13": "लातूरात व उदगीरमध्ये रोजगार मेळावा",
        "MH-14": "तुळजापूर आणि धाराशिव येथे स्वच्छता मोहीम",
        "MH-15": "नांदेड आणि किनवट तालुक्यात आरोग्य तपासणी",
        "MH-16": "औंढा नागनाथ व हिंगोलीत विकास कामे",
        "MH-17": "छत्रपति संभाजीनगर आणि पैठण पाणी योजना",
        "MH-18": "जालन्यात व अंबडमध्ये पीक विमा वाटप",
        "MH-19": "जिंतूर आणि परभणीत कृषी प्रदर्शन",
        "MH-20": "बीडच्या परळी आणि अंबाजोगाईत वीज पुरवठा",
        "MH-21": "नासिक व मालेगांव मध्ये कायदा सुव्यवस्था बैठक",
        "MH-22": "भुसावळ आणि जलगांव येथे केळी निर्यात",
        "MH-23": "धुलिया व शिरपूरमध्ये रस्ते बांधकाम",
        "MH-24": "नंदुरबार व शहादा आदिवासी कल्याण योजना",
        "MH-25": "शिर्डी व अहिल्यानगर जिल्ह्यात यात्रा नियोजन",
        "MH-26": "अचलपूर व मेळघाटात आरोग्य अभियान",
        "MH-27": "खामगाव व शेगाव येथे पाणीटंचाई आढावा",
        "MH-28": "वाशिम व कारंजा येथे रब्बी हंगाम बैठक",
        "MH-29": "यवतमाळ व पुसद येथे शेतकरी संवाद",
        "MH-30": "अकोला व अकोट येथे कापूस खरेदी केंद्र",
        "MH-31": "नागपुर व कामठी येथे मेट्रो विस्तार",
        "MH-32": "वर्ध्यात आणि हिंगणघाटमध्ये ग्रामविकास आढावा",
        "MH-33": "भंडाऱ्यात व तुमसरमध्ये धान खरेदी",
        "MH-34": "गोंदिया व तिरोरा येथे सिंचन प्रकल्प",
        "MH-35": "गडचिरोलीत आणि अहेरीमध्ये सुरक्षा आढावा",
        "MH-36": "चंद्रपुरात आणि बल्लारपूरमध्ये ऊर्जा प्रकल्प",
    }
    assert set(representative_samples.keys()) == VALID_DISTRICT_CODES
    for expected_code, text in representative_samples.items():
        extracted = extract_district_codes_from_text(text)
        assert expected_code in extracted, f"Expected {expected_code} for {text!r}, got {extracted}"


# ---------------------------------------------------------------------------
# Fix 3: GET /api/v1/predictive/stgnn RBAC, Celery dispatch & Division claim
# ---------------------------------------------------------------------------


def test_predictive_stgnn_endpoint_rbac_contract_and_division_claim(monkeypatch):
    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        ev = CanonicalEvent(
            id=uuid.uuid4(),
            title="Thane civic update",
            summary="Routine update in Thane",
            primary_language=DetectedLanguage.ENGLISH,
            district_code="MH-04",
            district_name="Thane",
            sentiment_label="negative",
            sentiment_score=-0.5,
            first_detected_at=now,
            last_updated_at=now,
        )
        session.add(ev)
        session.flush()
        session.add(
            FactCheckTicket(
                id=uuid.uuid4(),
                canonical_event_id=ev.id,
                claim_text="Unverified Thane water rumor",
                is_rumor=True,
                event_timestamp=now,
                status="OPEN",
            )
        )
        session.commit()

    def override_get_db():
        with SessionLocal() as session:
            yield session

    dispatched_calls = []

    def fake_apply_async(*, kwargs=None, queue=None, **_rest):
        dispatched_calls.append({"kwargs": kwargs, "queue": queue})
        matrix = [
            {
                "district_code": code,
                "district_name": name_en,
                "risk_score": round(0.8 if code == "MH-04" else 0.35, 4),
                "forecasted_volume_6h": 42.0 if code == "MH-04" else 12.0,
                "forecasted_rumors_6h": 3.0 if code == "MH-04" else 0.5,
            }
            for code, _div, name_en, *_ in DISTRICTS
        ]
        payload = {
            "status": "success",
            "model": "stgnn-a3tgcn-onnx",
            "provenance": "local_onnx",
            "attention_weights": [round(1.0 / 12, 4)] * 12,
            "district_risk_matrix": matrix,
        }
        return SimpleNamespace(get=lambda timeout=None: payload)

    from contextlib import contextmanager

    @contextmanager
    def fake_sync_db_ctx():
        with SessionLocal() as session:
            yield session

    monkeypatch.setattr(predictive_router.infer_stgnn_onnx_task, "apply_async", fake_apply_async)
    monkeypatch.setattr(hermes_router, "sync_db_context", fake_sync_db_ctx)
    app.dependency_overrides[predictive_router.get_db] = override_get_db
    app.dependency_overrides[alerts_router.get_db] = override_get_db
    app.dependency_overrides[hermes_router.get_sync_db] = override_get_db

    try:
        client = TestClient(app)

        # Unauthenticated rejected
        assert client.get("/api/v1/predictive/stgnn").status_code in (401, 403)

        # 1. DG State Admin sees all 36 districts & PR #24 JSON contract
        admin_tok = create_access_token("state_admin", UserRole.DG_STATE_ADMIN)
        admin_resp = client.get(
            "/api/v1/predictive/stgnn",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert admin_resp.status_code == 200
        admin_body = admin_resp.json()
        assert admin_body["provenance"] == "local_onnx"
        assert admin_body["source_status"] == "live"
        assert admin_body["model"] == "stgnn-a3tgcn-onnx"
        assert admin_body["forecast_horizon_hours"] == 6
        assert admin_body["total_districts_monitored"] == 36
        assert len(admin_body["district_risk_matrix"]) == 36
        assert len(admin_body["attention_weights"]) == 12
        assert set(admin_body["dgipr_5_zone_summary"].keys()) == {
            "Konkan",
            "Pune",
            "Nashik",
            "Chhatrapati Sambhajinagar",
            "Vidarbha",
        }
        assert admin_body["top_critical_districts"][0]["district_code"] == "MH-04"
        assert admin_body["top_critical_districts"][0]["risk_level"] == "CRITICAL"

        assert dispatched_calls[-1]["queue"] == "ml_inference"
        feats = np.asarray(dispatched_calls[-1]["kwargs"]["node_features"], dtype=np.float32)
        assert feats.shape == (36, 3, 12)
        # MH-04 (idx 3) populated from seeded CanonicalEvent + FactCheckTicket
        assert feats[3, 0, -1] >= 1.0
        assert feats[3, 2, -1] >= 1.0

        # 2. Division Head token carries division claim -> scoped to Konkan's 7 districts
        konkan_tok = create_access_token("director_konkan", UserRole.DIVISION_HEAD, division="Konkan")
        div_resp = client.get(
            "/api/v1/predictive/stgnn",
            headers={"Authorization": f"Bearer {konkan_tok}"},
        )
        assert div_resp.status_code == 200
        div_body = div_resp.json()
        assert div_body["total_districts_monitored"] == len(REVENUE_DIVISIONS["Konkan"])
        assert {row["district_code"] for row in div_body["district_risk_matrix"]} == set(
            REVENUE_DIVISIONS["Konkan"]
        )
        # Cross-division request -> 403
        assert (
            client.get(
                "/api/v1/predictive/stgnn?district_code=MH-07",
                headers={"Authorization": f"Bearer {konkan_tok}"},
            ).status_code
            == 403
        )
        # Verify Division Head token also works on alerts_router and hermes_router without missing-division 403
        assert (
            client.get(
                "/api/v1/alerts/active",
                headers={"Authorization": f"Bearer {konkan_tok}"},
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/hermes/dm-pipelines",
                headers={"Authorization": f"Bearer {konkan_tok}"},
            ).status_code
            == 200
        )

        # 3. District Collector scoped strictly to MH-03
        palghar_tok = create_access_token("collector_palghar", UserRole.DISTRICT_COLLECTOR, district_code="MH-03")
        coll_resp = client.get(
            "/api/v1/predictive/stgnn",
            headers={"Authorization": f"Bearer {palghar_tok}"},
        )
        assert coll_resp.status_code == 200
        assert [r["district_code"] for r in coll_resp.json()["district_risk_matrix"]] == ["MH-03"]
        assert (
            client.get(
                "/api/v1/predictive/stgnn?district_code=MH-04",
                headers={"Authorization": f"Bearer {palghar_tok}"},
            ).status_code
            == 403
        )

        # 4. Dev token endpoint mints division claim when enabled in dev/test
        from eureka.api import main as api_main

        monkeypatch.setattr(api_main.settings, "ENVIRONMENT", "test")
        monkeypatch.setattr(api_main.settings, "ALLOW_DEV_TOKEN_MINT", True)
        minted = client.post(
            "/api/v1/auth/token",
            json={"username": "director_konkan", "role": "Division Head", "division": "Konkan"},
        )
        assert minted.status_code == 200
        assert minted.json()["division"] == "Konkan"
        assert (
            client.get(
                "/api/v1/alerts/active",
                headers={"Authorization": f"Bearer {minted.json()['access_token']}"},
            ).status_code
            == 200
        )

        # 5. Fail-closed 503 when ml_inference worker times out
        monkeypatch.setattr(
            predictive_router.infer_stgnn_onnx_task,
            "apply_async",
            lambda **_kw: SimpleNamespace(get=lambda timeout=None: (_ for _ in ()).throw(TimeoutError("worker timeout"))),
        )
        assert (
            client.get(
                "/api/v1/predictive/stgnn",
                headers={"Authorization": f"Bearer {admin_tok}"},
            ).status_code
            == 503
        )
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ---------------------------------------------------------------------------
# Fix 4: evidence_index local ONNX vs remote ml_inference delegation
# ---------------------------------------------------------------------------


def test_evidence_index_delegates_to_ml_inference_when_local_onnx_absent(tmp_path, monkeypatch):
    LocalOnnxEmbedder.reset_instance()

    missing_dir = tmp_path / "missing_embeddings"
    settings = CopilotSettings(
        COPILOT_EVIDENCE_INDEX_ENABLED=True,
        COPILOT_EMBEDDER_BACKEND="local_onnx",
        EMBEDDINGS_MODEL_DIR=str(missing_dir),
        QDRANT_URL="http://qdrant.local",
        THESYS_API_KEY=None,
    )
    monkeypatch.setattr(evidence_index, "get_copilot_settings", lambda: settings)

    assert "eureka.copilot.evidence_index.embed_query_local_onnx_task" in celery_app.tasks
    assert celery_app.conf.task_routes["eureka.copilot.evidence_index.*"]["queue"] == "ml_inference"

    remote_calls = []
    expected_vec = [0.25] * 768

    def fake_apply_async(*, args=None, kwargs=None, queue=None, **_rest):
        remote_calls.append({"args": args, "kwargs": kwargs, "queue": queue})
        return SimpleNamespace(get=lambda timeout=None: expected_vec)

    monkeypatch.setattr(evidence_index.embed_query_local_onnx_task, "apply_async", fake_apply_async)

    search_payloads = []

    class FakeResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeHttpxClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def post(self, _url, **kwargs):
            search_payloads.append(kwargs.get("json"))
            return FakeResp({"result": []})

    monkeypatch.setattr(evidence_index.httpx, "Client", FakeHttpxClient)
    monkeypatch.setattr(evidence_index, "_ensure_collection", lambda _dim: None)

    evidence_index.search_verified_evidence("crop insurance status", ["MH-20"], 5)
    assert len(remote_calls) == 1
    assert remote_calls[0]["args"] == ["crop insurance status"]
    assert remote_calls[0]["queue"] == "ml_inference"
    assert search_payloads[0]["vector"] == expected_vec

    # Also test embed_query_local_onnx_task itself with a local fake ONNX model dir
    emb_dir = tmp_path / "local_emb"
    emb_dir.mkdir()
    (emb_dir / "model.onnx").write_bytes(b"fake")
    (emb_dir / "tokenizer.json").write_text("{}", encoding="utf-8")
    (emb_dir / "manifest.json").write_text(
        json.dumps({"model_file": "model.onnx", "tokenizer_file": "tokenizer.json", "dimension": 768}),
        encoding="utf-8",
    )

    class FakeEncoded:
        ids = [101, 200, 201, 0]
        attention_mask = [1, 1, 1, 0]

    class FakeTok:
        def encode_batch(self, _texts):
            return [FakeEncoded()]

    class FakeSess:
        def get_inputs(self):
            return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

        def run(self, _out, feed):
            b, s = feed["input_ids"].shape
            arr = np.zeros((b, s, 768), dtype=np.float32)
            arr[:, :3, 0] = 1.0
            return [arr]

    monkeypatch.setattr("eureka.copilot.local_embedder.create_cpu_session", lambda *_a, **_kw: FakeSess())
    monkeypatch.setattr("eureka.copilot.local_embedder.load_hf_tokenizer", lambda *_a, **_kw: FakeTok())

    local_settings = CopilotSettings(
        COPILOT_EVIDENCE_INDEX_ENABLED=True,
        COPILOT_EMBEDDER_BACKEND="local_onnx",
        EMBEDDINGS_MODEL_DIR=str(emb_dir),
        QDRANT_URL="http://qdrant.local",
        THESYS_API_KEY=None,
    )
    monkeypatch.setattr(evidence_index, "get_copilot_settings", lambda: local_settings)
    LocalOnnxEmbedder.reset_instance()

    vec = evidence_index.embed_query_local_onnx_task("जळगाव कापूस विमा")
    assert len(vec) == 768
    assert pytest.approx(np.linalg.norm(vec), rel=1e-5) == 1.0
    LocalOnnxEmbedder.reset_instance()
