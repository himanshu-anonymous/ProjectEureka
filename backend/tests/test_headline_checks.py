"""The accuracy check hides the program's tags, uses only untrained headlines and reports after the last one."""

import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from eureka.api.auth import create_access_token
from eureka.api.routers import headline_check_router as checks
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, UserRole, VerificationStatus
from eureka.models.orm import (
    CanonicalEvent, EventSourceLink, HeadlineCheck, IngestionRun, NormalizedRecord, RawEvent, SourceRegistry, VerificationOfficer,
)

URL = "/api/v1/verification/headline-checks"
LATER = checks.TRAINED_AT + timedelta(days=1)


def _login(name, role=UserRole.DG_STATE_ADMIN, district=None):
    return {"Authorization": f"Bearer {create_access_token(name, role, district)}"}


DG, SECOND = _login("dg"), _login("second")


@pytest.fixture
def site(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'checks.db'}", poolclass=NullPool)
    for model in (SourceRegistry, IngestionRun, RawEvent, NormalizedRecord, CanonicalEvent, EventSourceLink, VerificationOfficer, HeadlineCheck):
        model.__table__.create(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def context():
        with factory() as session:
            yield session

    monkeypatch.setattr(checks, "sync_db_context", context)
    monkeypatch.setattr(checks, "SAMPLE_SIZE", 3)
    with factory() as session:
        session.add_all([VerificationOfficer(username=name, granted_by="dg") for name in ("dg", "second", "dio")])
        session.commit()

    def add(title, collected=LATER, label="NEGATIVE", score=-0.9, district="MH-03"):
        with factory() as session:
            event_id, raw_id, record_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            session.add_all([
                CanonicalEvent(
                    id=event_id, title=title, summary=title, primary_language=DetectedLanguage.ENGLISH, district_code=district,
                    status=CanonicalEventStatus.PENDING_REVIEW, verification_status=VerificationStatus.UNVERIFIED,
                    sentiment_label=label, sentiment_score=score, first_detected_at=collected, last_updated_at=collected,
                ),
                RawEvent(
                    id=raw_id, ingestion_run_id=uuid.uuid4(), source_id=uuid.uuid4(), lane="x", payload_hash=raw_id.hex, raw_content=title,
                    raw_metadata={"ingested_via": "rss_connector", "outlet": "Paper"}, ingested_at=collected,
                ),
                NormalizedRecord(id=record_id, raw_event_id=raw_id, title=title, cleaned_text=title, normalized_timestamp=collected),
                EventSourceLink(id=uuid.uuid4(), canonical_event_id=event_id, normalized_record_id=record_id, similarity_score=1.0),
            ])
            session.commit()

    app = FastAPI()
    app.include_router(checks.router)
    yield TestClient(app), add
    engine.dispose()


def answer(client, headline, district="MH-03", tone="negative", who=DG):
    return client.post(f"{URL}/{headline}", json={"district": district, "tone": tone}, headers=who)


def test_only_headlines_the_model_never_saw_are_drawn(site):
    client, add = site
    add("Used in training", collected=checks.TRAINED_AT - timedelta(hours=1))
    add("New one")
    add("New two")
    assert client.get(URL, headers=DG).json()["available"] == 2
    assert client.post(URL, headers=DG).status_code == 409
    add("New three")
    assert client.post(URL, headers=DG).status_code == 201
    assert client.post(URL, headers=DG).status_code == 409


def test_the_officer_never_sees_the_programs_answer_and_the_result_waits_for_the_last_one(site):
    client, add = site
    add("Bridge collapse")
    add("Weak tag", label="POSITIVE", score=0.2)
    add("School award", label="POSITIVE", score=0.9, district=None)
    client.post(URL, headers=DG)
    # What the officer answers per headline; the last one is opposite to the program's tag.
    truth = {"Bridge collapse": ("MH-03", "negative"), "Weak tag": ("MH-07", "neutral"), "School award": ("state", "negative")}
    for number in range(3):
        page = client.get(URL, headers=DG).json()
        assert page["done"] == number and page["result"] is None
        assert set(page["next"]) == {"id", "title", "summary", "outlet", "source_url", "published_at"}
        assert answer(client, page["next"]["id"], *truth[page["next"]["title"]]).status_code == 200
    page = client.get(URL, headers=DG).json()
    assert page["next"] is None
    assert page["result"]["tone"] == {"checked": 3, "right": 67, "opposite": 1}
    assert page["result"]["district"] == {"checked": 3, "named": 2, "right_when_named": 50, "found": 50}


def test_answers_belong_to_the_officer_who_gave_them_and_close_at_the_end(site):
    client, add = site
    for number in range(3):
        add(f"Story {number}")
    client.post(URL, headers=DG)
    first = client.get(URL, headers=DG).json()["next"]["id"]
    assert answer(client, first).status_code == 200
    assert answer(client, first, tone="positive").status_code == 200
    assert answer(client, first, who=SECOND).status_code == 409
    assert answer(client, first, district="MH-99").status_code == 422
    for _ in range(2):
        last = client.get(URL, headers=SECOND).json()["next"]["id"]
        assert answer(client, last, "unsure", "unsure", SECOND).status_code == 200
    assert answer(client, last, who=SECOND).status_code == 409
    assert client.get(URL, headers=DG).json()["result"]["checked_by"] == 2


@pytest.mark.parametrize("who", [_login("stranger"), _login("dio", UserRole.DIO_DESK, "MH-03")])
def test_others_cannot_open_the_check(site, who):
    client, _add = site
    assert client.get(URL, headers=who).status_code == 403
    assert client.post(URL, headers=who).status_code == 403
