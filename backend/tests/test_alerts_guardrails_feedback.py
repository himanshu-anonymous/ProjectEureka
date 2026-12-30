"""Unit tests for Phase 4 Guardrails, Custom Alerts Rules Engine, and Rebuttal Feedback Loop."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = BACKEND_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from eureka.alerts.rules_engine import evaluate_alert_rules
from eureka.api.auth import create_access_token
from eureka.api.main import app
from eureka.api.routers import alerts_router, hermes_router
from eureka.core.celery_app import celery_app
from eureka.hermes.feedback_loop import compute_rebuttal_feedback_loop
from eureka.models.base import Base
from eureka.models.enums import (
    CanonicalEventStatus,
    DetectedLanguage,
    FactCheckTicketStatus,
    UserRole,
    VerificationStatus,
)
from eureka.models.orm import CanonicalEvent, EventSourceLink, FactCheckTicket, HumanReviewAction
from eureka.processor.guardrails import (
    POLICY_VERSION,
    MlPolicyGuardrail,
    record_label_override,
    scrub_pii,
)
from pipeline_db import normalized_record, raw_event


def _make_sqlite_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, SessionLocal


def test_guardrails_pii_scrubbing_confidence_gating_and_feedback_hook():
    sample = "Contact +91 98765 43210, Aadhaar 1234-5678-9012, email officer@maharashtra.gov.in"
    scrubbed, flags = scrub_pii(sample)
    assert "98765" not in scrubbed
    assert "1234-5678-9012" not in scrubbed
    assert "officer@maharashtra.gov.in" not in scrubbed
    assert "[REDACTED_PHONE]" in scrubbed
    assert "[REDACTED_AADHAAR]" in scrubbed
    assert "[REDACTED_EMAIL]" in scrubbed
    assert flags == ["pii_aadhaar_scrubbed", "pii_email_scrubbed", "pii_phone_scrubbed"]

    guardrail = MlPolicyGuardrail(confidence_threshold=0.55)
    low_conf = guardrail.apply(
        {"label": "negative", "score": 0.41, "polarity_score": -0.25},
        source_text=sample,
    )
    assert low_conf["abstained"] is True
    assert low_conf["requires_human_review"] is True
    assert low_conf["policy_version"] == POLICY_VERSION
    assert "low_confidence_abstained" in low_conf["guardrail_flags"]
    assert "[REDACTED_AADHAAR]" in low_conf["scrubbed_text"]

    high_conf = guardrail.apply({"label": "positive", "score": 0.89, "polarity_score": 0.78})
    assert high_conf["abstained"] is False
    assert high_conf["requires_human_review"] is False
    assert high_conf["guardrail_flags"] == []

    engine, SessionLocal = _make_sqlite_session()
    try:
        ev_id = uuid.uuid4()
        with SessionLocal() as session:
            override = record_label_override(
                session,
                entity_id=ev_id,
                original_label="negative",
                corrected_label="neutral",
                district_code="MH-03",
                reviewer_id="collector_palghar",
                reviewer_role=UserRole.DISTRICT_COLLECTOR,
                text="Call 9876543210 for Palghar tanker helpline",
                notes="Routine administrative notice",
            )
            saved = session.execute(select(HumanReviewAction)).scalars().one()

        assert override["district_code"] == "MH-03"
        assert override["corrected_label"] == "neutral"
        assert "[REDACTED_PHONE]" in override["text"]
        assert saved.action_taken == "LABEL_OVERRIDE"
        assert json.loads(saved.comments)["district_code"] == "MH-03"
    finally:
        engine.dispose()


def _seed_alert_and_feedback_fixture(session, now: datetime):
    # MH-03 Palghar: 5 recent collected negative stories + 1 SLA-breached open ticket
    for idx in range(5):
        ev = CanonicalEvent(
            id=uuid.uuid4(),
            title=f"Palghar water disruption {idx}",
            summary="Drinking water interruption reported across Palghar talukas.",
            primary_language=DetectedLanguage.MARATHI,
            district_code="MH-03",
            district_name="Palghar",
            status=CanonicalEventStatus.PENDING_REVIEW,
            verification_status=VerificationStatus.UNVERIFIED,
            sentiment_label="negative",
            sentiment_score=-0.75,
            first_detected_at=now - timedelta(hours=2 + idx),
            last_updated_at=now - timedelta(hours=2 + idx),
        )
        raw = raw_event(ev.title, ingested_via="rss")
        record = normalized_record(raw)
        session.add_all([ev, raw, record, EventSourceLink(
            id=uuid.uuid4(), canonical_event_id=ev.id, normalized_record_id=record.id, similarity_score=1.0,
        )])

    palghar_rumor_ev = CanonicalEvent(
        id=uuid.uuid4(),
        title="Palghar reservoir rumor",
        summary="False rumor regarding dam gate malfunction in Palghar.",
        primary_language=DetectedLanguage.MARATHI,
        district_code="MH-03",
        district_name="Palghar",
        status=CanonicalEventStatus.PENDING_REVIEW,
        verification_status=VerificationStatus.DISPUTED,
        sentiment_label="negative",
        sentiment_score=-0.65,
        first_detected_at=now - timedelta(minutes=110),
        last_updated_at=now - timedelta(minutes=110),
    )
    session.add(palghar_rumor_ev)
    session.flush()

    palghar_ticket = FactCheckTicket(
        id=uuid.uuid4(),
        canonical_event_id=palghar_rumor_ev.id,
        claim_text="Unverified claim about dam gates in Palghar",
        is_rumor=True,
        event_timestamp=now - timedelta(minutes=95),
        refuted_at=None,
        refuted_within_sla_90m=False,
        status=FactCheckTicketStatus.OPEN,
    )
    session.add(palghar_ticket)

    # MH-04 Thane: 2 positive events (no spike) + 1 refuted ticket with pre/post sentiment delta
    refuted_anchor = now - timedelta(hours=40)
    thane_pre = CanonicalEvent(
        id=uuid.uuid4(),
        title="Thane pre-rebuttal negative rumor chatter",
        summary="Negative rumors ahead of official clarification in Thane.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-04",
        district_name="Thane",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.DISPUTED,
        sentiment_label="negative",
        sentiment_score=-0.60,
        first_detected_at=refuted_anchor - timedelta(hours=6),
        last_updated_at=refuted_anchor - timedelta(hours=6),
    )
    thane_post_24 = CanonicalEvent(
        id=uuid.uuid4(),
        title="Thane post-rebuttal factual clarity",
        summary="Citizens welcomed transparent Thane civic update.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-04",
        district_name="Thane",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.50,
        first_detected_at=refuted_anchor + timedelta(hours=6),
        last_updated_at=refuted_anchor + timedelta(hours=6),
    )
    thane_post_72 = CanonicalEvent(
        id=uuid.uuid4(),
        title="Thane follow-up positive coverage",
        summary="Follow-up progress in Thane municipal services.",
        primary_language=DetectedLanguage.ENGLISH,
        district_code="MH-04",
        district_name="Thane",
        status=CanonicalEventStatus.APPROVED,
        verification_status=VerificationStatus.VERIFIED,
        sentiment_label="positive",
        sentiment_score=0.70,
        first_detected_at=refuted_anchor + timedelta(hours=36),
        last_updated_at=refuted_anchor + timedelta(hours=36),
    )
    session.add_all([thane_pre, thane_post_24, thane_post_72])
    session.flush()

    thane_refuted_ticket = FactCheckTicket(
        id=uuid.uuid4(),
        canonical_event_id=thane_pre.id,
        claim_text="Thane civic shutdown rumor",
        is_rumor=True,
        event_timestamp=refuted_anchor - timedelta(minutes=30),
        refuted_at=refuted_anchor,
        refuted_within_sla_90m=True,
        status=FactCheckTicketStatus.REFUTED,
    )
    session.add(thane_refuted_ticket)
    session.commit()


def test_alert_rules_engine_and_rbac_endpoints():
    engine, SessionLocal = _make_sqlite_session()
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        _seed_alert_and_feedback_fixture(session, now)

    def override_get_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[alerts_router.get_db] = override_get_db
    app.dependency_overrides[hermes_router.get_sync_db] = override_get_db
    try:
        with SessionLocal() as session:
            res = evaluate_alert_rules(session, now=now)
            assert res["total_alerts"] == 2
            rules_found = {item["rule_id"] for item in res["alerts"]}
            assert rules_found == {"negative_sentiment_spike", "rumor_sla_breach_risk"}
            assert all(item["district_code"] == "MH-03" for item in res["alerts"])

        assert celery_app.conf.task_routes["eureka.alerts.rules_engine.*"]["queue"] == "processor"
        assert "evaluate-governance-alerts-every-5m" in celery_app.conf.beat_schedule

        client = TestClient(app)

        # Unauthenticated must fail
        assert client.get("/api/v1/alerts/active").status_code in (401, 403)
        assert client.get("/api/v1/hermes/feedback-loop").status_code in (401, 403)

        collector_palghar = create_access_token("collector_palghar", UserRole.DISTRICT_COLLECTOR, district_code="MH-03")
        collector_thane = create_access_token("collector_thane", UserRole.DISTRICT_COLLECTOR, district_code="MH-04")
        admin_token = create_access_token("state_admin", UserRole.DG_STATE_ADMIN)

        # Palghar collector querying Thane alerts -> 403
        assert (
            client.get(
                "/api/v1/alerts/active?district_code=MH-04",
                headers={"Authorization": f"Bearer {collector_palghar}"},
            ).status_code
            == 403
        )

        # Palghar collector sees only MH-03 alerts
        palghar_alerts = client.get(
            "/api/v1/alerts/active?page=1&page_size=5",
            headers={"Authorization": f"Bearer {collector_palghar}"},
        )
        assert palghar_alerts.status_code == 200
        body = palghar_alerts.json()
        assert body["total"] == 2
        assert len(body["items"]) == 2
        assert body["has_next"] is False

        # District collector cannot trigger admin evaluate endpoint -> 403
        assert (
            client.post(
                "/api/v1/alerts/evaluate",
                headers={"Authorization": f"Bearer {collector_palghar}"},
                json={},
            ).status_code
            == 403
        )

        # State admin can query /rules and trigger /evaluate
        assert (
            client.get(
                "/api/v1/alerts/rules",
                headers={"Authorization": f"Bearer {admin_token}"},
            ).status_code
            == 200
        )
        eval_resp = client.post(
            "/api/v1/alerts/evaluate",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"page": 1, "page_size": 1},
        )
        assert eval_resp.status_code == 200
        assert eval_resp.json()["total"] == 2
        assert eval_resp.json()["has_next"] is True

        # Post-rebuttal feedback loop: Thane improved (+1.1 / +1.2 delta)
        with SessionLocal() as session:
            fb = compute_rebuttal_feedback_loop(session, district_codes=["MH-04"])
            assert fb["total"] == 1
            item = fb["items"][0]
            assert item["district_code"] == "MH-04"
            assert item["effectiveness_status"] == "improved"
            assert item["window_24h"]["before_avg_polarity"] == -0.6
            assert item["window_24h"]["after_avg_polarity"] == 0.5
            assert item["window_24h"]["sentiment_delta"] == 1.1
            assert item["window_72h"]["after_avg_polarity"] == 0.6
            assert item["window_72h"]["sentiment_delta"] == 1.2

        fb_resp = client.get(
            "/api/v1/hermes/feedback-loop",
            headers={"Authorization": f"Bearer {collector_thane}"},
        )
        assert fb_resp.status_code == 200
        fb_json = fb_resp.json()
        assert fb_json["summary"]["improved"] == 1
        assert fb_json["items"][0]["district_code"] == "MH-04"

        # Palghar collector has 0 refuted tickets in MH-03 -> empty scoped result
        fb_palghar = client.get(
            "/api/v1/hermes/feedback-loop",
            headers={"Authorization": f"Bearer {collector_palghar}"},
        )
        assert fb_palghar.status_code == 200
        assert fb_palghar.json()["total"] == 0
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
