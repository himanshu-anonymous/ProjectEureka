"""A verification status changes only through a chosen officer, stored proof and a clean recheck."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from eureka.api.auth import create_access_token
from eureka.api.routers import conclusions, verification_router
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, UserRole, VerificationStatus
from eureka.models.orm import (
    CanonicalEvent, EventSourceLink, HumanReviewAction, IngestionRun, NormalizedRecord, OutboxEvent, RawEvent, SourceRegistry,
    VerificationCase, VerificationOfficer, VerificationProof,
)
from eureka.verification import proofs

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
QUOTE = "Palghar bridge opened to traffic"
LETTER = {"kind": "reference", "issuer": "Collector Palghar", "reference": "GR-12", "issued_on": "2026-12-19", "quote": QUOTE}


def _login(name, role, district=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district)}"}


ADMIN = _login("dg", UserRole.DG_STATE_ADMIN)
PALGHAR = _login("dio.palghar", UserRole.DIO_DESK, "MH-03")
PUNE = _login("dio.pune", UserRole.DIO_DESK, "MH-07")


@pytest.fixture
def desk(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'desk.db'}", poolclass=NullPool)
    for model in (
        SourceRegistry, IngestionRun, RawEvent, NormalizedRecord, CanonicalEvent, EventSourceLink, HumanReviewAction, OutboxEvent,
        VerificationOfficer, VerificationCase, VerificationProof,
    ):
        model.__table__.create(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def context():
        with factory() as session:
            yield session

    monkeypatch.setattr(verification_router, "sync_db_context", context)
    monkeypatch.setattr(proofs, "page_text", lambda url: None)

    def add(title, metadata, district="MH-03"):
        with factory() as session:
            event_id, raw_id, record_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            session.add_all([
                CanonicalEvent(
                    id=event_id, title=title, summary=title, primary_language=DetectedLanguage.ENGLISH, district_code=district,
                    status=CanonicalEventStatus.PENDING_REVIEW, verification_status=VerificationStatus.UNVERIFIED,
                    first_detected_at=NOW, last_updated_at=NOW,
                ),
                RawEvent(
                    id=raw_id, ingestion_run_id=uuid.uuid4(), source_id=uuid.uuid4(), lane="x", payload_hash=raw_id.hex,
                    raw_content=title, raw_metadata=metadata,
                ),
                NormalizedRecord(id=record_id, raw_event_id=raw_id, title=title, cleaned_text=title, normalized_timestamp=NOW),
                EventSourceLink(id=uuid.uuid4(), canonical_event_id=event_id, normalized_record_id=record_id, similarity_score=1.0),
            ])
            session.commit()
            return str(event_id)

    app = FastAPI()
    app.include_router(verification_router.router)
    app.include_router(conclusions.router)
    client = TestClient(app)
    client.factory = factory
    client.news = add("New bridge in Palghar opened", {"ingested_via": "rss_connector", "outlet": "eSakal", "url": "https://news.example/1"})
    client.sample = add("Sample bridge event", {"department": "PWD"})
    for name in ("dio.palghar", "dio.pune"):
        assert client.post("/api/v1/verification/officers", headers=ADMIN, json={"username": name}).status_code == 201
    yield client
    engine.dispose()


def call(client, method, path, headers=PALGHAR, **kwargs):
    return client.request(method, f"/api/v1/verification{path}", headers=headers, **kwargs)


def open_case(client, decision="VERIFIED", event=None):
    response = call(client, "POST", f"/events/{event or client.news}/cases", json={"decision": decision, "reason": "Confirmed by the collector"})
    assert response.status_code == 201, response.text
    return f"/cases/{response.json()['id']}"


def status_of(client):
    with client.factory() as session:
        event = session.get(CanonicalEvent, uuid.UUID(client.news))
        return event.verification_status, event.status


def results(case):
    return {check["code"]: check["result"] for check in case["checks"]}


def test_a_status_changes_after_proof_and_recheck(desk):
    case = open_case(desk)
    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).status_code == 409
    assert call(desk, "POST", f"{case}/proofs", data=LETTER).status_code == 201
    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).status_code == 409
    checked = call(desk, "POST", f"{case}/recheck").json()
    assert results(checked) == {"enough_proof": "pass", "read_by_eye": "warn", "same_subject": "pass"}
    assert call(desk, "POST", f"{case}/publish", json={}).status_code == 409
    assert status_of(desk) == ("UNVERIFIED", "pending_review")

    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).json()["state"] == "published"
    assert status_of(desk) == ("VERIFIED", "approved")
    with desk.factory() as session:
        audit = session.scalar(select(HumanReviewAction).where(HumanReviewAction.action_taken == "SET_VERIFICATION"))
        assert (audit.reviewer_id, audit.previous_state, audit.new_state) == ("dio.palghar", "UNVERIFIED", "VERIFIED")
        assert session.scalar(select(OutboxEvent)).payload["verification_status"] == "VERIFIED"
    assert call(desk, "POST", f"{case}/proofs", data=LETTER).status_code == 409


def test_unverifying_needs_proof_too(desk):
    test_a_status_changes_after_proof_and_recheck(desk)
    case = open_case(desk, "UNVERIFIED")
    assert results(call(desk, "POST", f"{case}/recheck").json())["enough_proof"] == "fail"
    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).status_code == 409
    call(desk, "POST", f"{case}/proofs", data={**LETTER, "reference": "GR-13"})
    call(desk, "POST", f"{case}/recheck")
    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).status_code == 200
    assert status_of(desk)[0] == "UNVERIFIED"


def test_only_chosen_officers_in_their_area(desk):
    stranger = _login("dio.other", UserRole.DIO_DESK, "MH-03")
    assert call(desk, "GET", "/events", stranger).status_code == 403
    assert call(desk, "GET", "/events", ADMIN).status_code == 403
    assert call(desk, "GET", "/events", PUNE).json() == []
    assert call(desk, "GET", f"/events/{desk.news}", PUNE).status_code == 404
    case = open_case(desk)
    for path in ("proofs", "recheck", "publish", "withdraw"):
        body = {"data": LETTER} if path == "proofs" else {"json": {}}
        assert call(desk, "POST", f"{case}/{path}", PUNE, **body).status_code == 404
    assert call(desk, "POST", "/officers", PALGHAR, json={"username": "x"}).status_code == 403
    assert call(desk, "DELETE", "/officers/dio.palghar", ADMIN).status_code == 204
    assert call(desk, "POST", f"{case}/recheck").status_code == 403


def test_sample_events_cannot_be_verified(desk):
    assert [event["id"] for event in call(desk, "GET", "/events").json()] == [desk.news]
    response = call(desk, "POST", f"/events/{desk.sample}/cases", json={"decision": "VERIFIED", "reason": "Confirmed by the collector"})
    assert response.status_code == 409


def test_one_open_case_per_content(desk):
    case = open_case(desk)
    body = {"decision": "DISPUTED", "reason": "Another look at this"}
    assert call(desk, "POST", f"/events/{desk.news}/cases", json=body).status_code == 409
    assert call(desk, "POST", f"{case}/withdraw").status_code == 200
    assert call(desk, "POST", f"/events/{desk.news}/cases", json=body).status_code == 201


def test_files_are_judged_by_their_content(desk):
    case = open_case(desk)
    fields = {"kind": "image", "issuer": "Collector Palghar", "quote": QUOTE}
    fake = call(desk, "POST", f"{case}/proofs", data=fields, files={"file": ("photo.png", b"<script>", "image/png")})
    assert fake.status_code == 422
    damaged = call(desk, "POST", f"{case}/proofs", data={**LETTER, "kind": "document"}, files={"file": ("a.pdf", b"%PDF-1.4 junk")})
    assert damaged.status_code == 422
    added = call(desk, "POST", f"{case}/proofs", data=fields, files={"file": ("photo.txt", PNG)})
    assert added.status_code == 201
    assert call(desk, "POST", f"{case}/proofs", data=fields, files={"file": ("again.png", PNG)}).status_code == 409
    proof = added.json()["proofs"][0]
    stored = call(desk, "GET", f"{case}/proofs/{proof['id']}/file")
    assert stored.content == PNG and stored.headers["content-disposition"].startswith("attachment")
    assert stored.headers["x-content-type-options"] == "nosniff"
    assert call(desk, "GET", f"{case}/proofs/{proof['id']}/file", PUNE).status_code == 404


def test_any_later_change_needs_a_new_recheck(desk):
    case = open_case(desk)
    call(desk, "POST", f"{case}/proofs", data=LETTER)
    call(desk, "POST", f"{case}/recheck")
    call(desk, "POST", f"{case}/proofs", data={**LETTER, "reference": "GR-14"})
    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).status_code == 409
    call(desk, "POST", f"{case}/recheck")
    with desk.factory() as session:
        session.get(CanonicalEvent, uuid.UUID(desk.news)).title = "Edited"
        session.commit()
    assert call(desk, "POST", f"{case}/publish", json={"warnings_checked": True}).status_code == 409
    assert results(call(desk, "POST", f"{case}/recheck").json())["content_changed"] == "fail"


def test_links_are_checked_against_their_page(desk, monkeypatch):
    monkeypatch.setattr(proofs, "page_text", lambda url: f"Notice. {QUOTE}." if proofs.is_official(url) else None)
    case = open_case(desk)
    call(desk, "POST", f"{case}/proofs", data={"kind": "link", "url": "https://news.example/1", "quote": QUOTE})
    first = results(call(desk, "POST", f"{case}/recheck").json())
    assert (first["enough_proof"], first["own_source"], first["unofficial_link"]) == ("fail", "fail", "warn")
    proof = call(desk, "GET", f"/events/{desk.news}").json()["cases"][0]["proofs"][0]["id"]
    call(desk, "DELETE", f"{case}/proofs/{proof}")
    call(desk, "POST", f"{case}/proofs", data={"kind": "link", "url": "https://palghar.gov.in/notice", "quote": QUOTE})
    assert set(results(call(desk, "POST", f"{case}/recheck").json()).values()) == {"pass"}
    assert call(desk, "POST", f"{case}/publish", json={}).status_code == 200


@pytest.mark.parametrize(("url", "official"), [
    ("https://palghar.gov.in/a", True), ("https://mahasamvad.in/1", True), ("http://palghar.gov.in", False),
    ("https://gov.in.evil.com", False), ("https://evilgov.in", False), ("https://palghar.gov.in:8080", False),
    ("https://palghar.gov.in@127.0.0.1/", False),
])
def test_only_government_pages_are_opened(url, official):
    assert proofs.is_official(url) is official


def test_the_old_review_route_cannot_change_verification():
    from eureka.api.auth import TokenData
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    event = SimpleNamespace(status=CanonicalEventStatus.PENDING_REVIEW, verification_status=VerificationStatus.UNVERIFIED)
    database = AsyncMock()
    database.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: event)
    body = conclusions.ReviewActionRequest(action="APPROVE", target_state="approved", verification_status="VERIFIED")
    with pytest.raises(conclusions.HTTPException) as refused:
        asyncio.run(conclusions.execute_review_action(uuid.uuid4(), body, database, TokenData(username="dg", role=UserRole.DG_STATE_ADMIN)))
    assert refused.value.status_code == 409
    assert event.status == CanonicalEventStatus.PENDING_REVIEW


def test_text_of_an_official_paper_is_read(desk):
    page = f"BT /F1 12 Tf 20 100 Td ({QUOTE}) Tj ET".encode()
    parts = [
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(page), page), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    paper, index = b"%PDF-1.4\n", b"xref\n0 6\n0000000000 65535 f \n"
    for number, part in enumerate(parts, start=1):
        index += b"%010d 00000 n \n" % len(paper)
        paper += b"%d 0 obj%sendobj\n" % (number, part)
    paper += index + b"trailer<</Root 1 0 R/Size 6>>\nstartxref\n%d\n%%%%EOF" % len(paper)
    case = open_case(desk)
    added = call(desk, "POST", f"{case}/proofs", data={**LETTER, "kind": "document"}, files={"file": ("order.pdf", paper)})
    assert added.status_code == 201, added.text
    assert set(results(call(desk, "POST", f"{case}/recheck").json()).values()) == {"pass"}
