"""News and mood questions are answered directly, and unverified headlines are marked and kept to state officers."""

import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from eureka.copilot import intent_router, news, records
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.tools import CopilotPrincipal
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, UserRole, VerificationStatus
from eureka.models.orm import (
    MAHASAMVAD_BINDING, CanonicalEvent, EventSourceLink, IngestionRun, NormalizedRecord, RawEvent, SourceRegistry,
)

STATE = CopilotPrincipal(username="dg", role=UserRole.DG_STATE_ADMIN)
PALGHAR = CopilotPrincipal(username="dio", role=UserRole.DIO_DESK, district_code="MH-03")
NOW = datetime(2026, 12, 26, 6, tzinfo=timezone.utc)
MUMBAI_QUESTION = "what is mumbai hot news"
MOOD_QUESTION = "what is current sentiment in palghar and what are its reasons"


@pytest.fixture
def store(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'news.db'}", poolclass=NullPool)
    for model in (SourceRegistry, IngestionRun, RawEvent, NormalizedRecord, CanonicalEvent, EventSourceLink):
        model.__table__.create(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def context():
        with factory() as session:
            yield session

    for module in (news, records):
        monkeypatch.setattr(module, "sync_db_context", context)
        monkeypatch.setattr(module, "_today", lambda: date(2026, 12, 26))

    def add(title, district, tone=None, kind="news", verified=False, days_ago=1):
        approved = verified or kind != "news"
        event_id, raw_id, record_id, when = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), NOW - timedelta(days=days_ago)
        metadata = {} if kind == "sample" else {"ingested_via": "rss", "outlet": "eSakal", "url": f"https://news.example/{raw_id}"}
        with factory() as session:
            session.add_all([
                CanonicalEvent(
                    id=event_id, title=title, summary=title, primary_language=DetectedLanguage.MARATHI, district_code=district,
                    status=CanonicalEventStatus.APPROVED if approved else CanonicalEventStatus.PENDING_REVIEW,
                    verification_status=VerificationStatus.VERIFIED if approved else VerificationStatus.UNVERIFIED,
                    sentiment_label=tone, sentiment_score=0.9 if tone else None, first_detected_at=when, last_updated_at=when,
                ),
                RawEvent(id=raw_id, ingestion_run_id=uuid.uuid4(), source_id=uuid.uuid4(), lane="x", payload_hash=raw_id.hex,
                         raw_content=title, raw_metadata=metadata),
                NormalizedRecord(id=record_id, raw_event_id=raw_id, title=title, cleaned_text=title, normalized_timestamp=when),
                EventSourceLink(id=uuid.uuid4(), canonical_event_id=event_id, normalized_record_id=record_id, similarity_score=1.0,
                                bound_by=MAHASAMVAD_BINDING if kind == "release" else "SemIf-OpenJev"),
            ])
            session.commit()
        return str(event_id)

    add("मुंबई मेट्रोचे उद्घाटन", None, kind="release")
    add("पुणे आरोग्य शिबिर", "MH-07", kind="release")
    add("Mumbai local trains delayed", "Mumbai", "negative")
    add("Mumbai sample event", "MH-01", "positive", kind="sample")
    add("Palghar bridge collapse", "MH-03", "negative")
    add("Palghar water shortage", "MH-03", "negative", days_ago=3)
    add("Palghar school wins award", "MH-03", "positive")
    add("Palghar sample event", "MH-03", "positive", kind="sample")
    yield add
    engine.dispose()


def answer(question, principal=STATE, language="en"):
    tool, _args, result = intent_router.match_fast_path(question, principal)
    return tool, result, ViewSpecBuilder.build_from_tool_result(tool, result, language=language).components


def listed(components):
    return {item["title"]: item["note"] if "note" in item else None for part in components if part.component == "RecordList" for item in part.items}


def test_mumbai_news_is_answered_with_the_news_only(store):
    tool, _result, components = answer(MUMBAI_QUESTION)
    assert tool == "records_overview"
    assert [part.component for part in components] == ["Heading", "Callout", "RecordList", "RecordList"]
    assert listed(components) == {"मुंबई मेट्रोचे उद्घाटन": None, "Mumbai local trains delayed": "Unverified"}
    assert "name Mumbai City in the title" in components[1].message


def test_mood_question_gives_the_mood_then_its_reasons(store):
    tool, _result, components = answer(MOOD_QUESTION)
    assert tool == "sentiment_overview"
    assert [part.component for part in components] == ["Callout", "RecordList", "RecordList", "Text"]
    assert components[0].message.startswith("Too few headlines to judge the public mood: only 3 for Palghar")
    assert [item["title"] for item in components[1].items] == ["Palghar bridge collapse", "Palghar water shortage"]
    assert "3 of these headlines are unverified" in components[3].content


def test_a_weak_tag_counts_as_neutral(store):
    with news.sync_db_context() as session:
        for event in session.query(CanonicalEvent).filter(CanonicalEvent.title == "Palghar school wins award"):
            event.sentiment_score = 0.2
        session.commit()
    assert answer(MOOD_QUESTION)[1]["data"]["counts"] == {"negative": 2, "neutral": 1, "positive": 0}


def test_an_agency_dateline_does_not_make_a_story_about_mumbai(store):
    store("Energy exploration expands", "MH-01", "positive")
    with news.sync_db_context() as session:
        for raw in session.query(RawEvent).filter(RawEvent.raw_content == "Energy exploration expands"):
            raw.raw_metadata = {**raw.raw_metadata, "outlet": news.MUMBAI_DATELINE}
        session.commit()
    assert "Energy exploration expands" not in listed(answer(MUMBAI_QUESTION)[2])


def test_a_mood_with_enough_headlines_gets_a_chart(store):
    for number in range(8):
        store(f"Palghar farmers protest {number}", "MH-03", "negative")
    components = answer(MOOD_QUESTION)[2]
    assert components[0].message.startswith("Mostly negative: 10 of 11 news headlines for Palghar")
    charts = [part for part in components if part.component == "BarChart"]
    assert [row["Headlines"] for row in charts[0].data] == [10, 0, 1]
    assert "LineChart" in [part.component for part in answer("line chart of sentiment in Palghar")[2]]


def test_other_officers_see_only_verified_news(store):
    _tool, result, components = answer(MOOD_QUESTION, PALGHAR)
    assert result["data"]["total"] == 0 and listed(components) == {}
    assert "No news you can see" in components[0].message
    assert news.latest_news(PALGHAR, ["MH-03"], "", None, None) == []
    store("Palghar jetty opened", "MH-03", "positive", verified=True)
    assert listed(answer(MOOD_QUESTION, PALGHAR)[2]) == {"Palghar jetty opened": None}
    assert news.tool_sentiment_overview(PALGHAR, news.SentimentOverviewArgs(district_codes=["MH-07"]))["error"] == "PERMISSION_DENIED"


@pytest.mark.parametrize("question", ["पालघरमधील जनभावना काय आहे?", "पालघर में लोगों का मूड क्या है", "public mood in Palghar this month"])
def test_mood_is_understood_in_three_languages(store, question):
    tool, result, _components = answer(question)
    assert (tool, result["data"]["total"]) == ("sentiment_overview", 3)


@pytest.mark.parametrize(("question", "topics"), [
    ("पुण्यातील जनभावना", []), ("नाशकातील बातम्या", []), ("ठाण्यातील बातम्या", []), ("बारामती बातम्या", ["बारामती"]), ("Baramati news", ["baramati"]),
])
def test_a_district_is_not_its_own_topic_but_a_town_is(question, topics):
    assert records.topic_terms(news._TONE_WORDS.sub(" ", question.lower())) == topics


@pytest.mark.parametrize("question", ["rank districts by sentiment score", "compare sentiment in Pune and Nashik"])
def test_rankings_are_not_mood_questions(question):
    assert not news.asks_for_tone(question)


def test_counts_still_get_a_chart(store):
    assert "MapView" in [part.component for part in answer("how many events per district")[2]]


def test_sample_events_are_marked_and_come_last(store):
    sample, real = store("Sample road event", "MH-07", kind="sample"), store("Road opened", "MH-07", verified=True)
    hits = news.mark_samples([{"source_id": sample, "title": "Sample road event"}, {"source_id": real, "title": "Road opened"}])
    assert [(hit["title"], hit["sample"]) for hit in hits] == [("Road opened", False), ("Sample road event", True)]
    only = ViewSpecBuilder.build_from_tool_result("search_media_and_text", {"data": {"snippets": hits[1:]}, "source_status": "live"})
    assert only.components[0].component == "Callout" and listed(only.components) == {"Sample road event": "Sample"}


def test_unverified_headlines_stay_unverified_in_the_evidence(store):
    tool, result, _components = answer(MOOD_QUESTION)
    pack = build_evidence_pack_from_tool_data(tool, result)
    assert {item.source_status for item in pack.items if item.metric == "title"} == {"unverified"}


def test_a_district_without_a_score_shows_no_empty_cards():
    profile = {"data": {"district_code": "MH-03", "name_en": "Palghar", "name_mr": "पालघर", "composite_index": None, "pillars": {}}}
    components = ViewSpecBuilder.build_from_tool_result("district_profile", profile).components
    assert [part.component for part in components] == ["Heading", "Callout"]


def test_new_tags_are_queued_and_old_ones_can_be_restored(store, monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("retag", Path(__file__).parents[1] / "scripts" / "retag_news_tone.py")
    retag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(retag)
    monkeypatch.setattr(retag, "sync_db_context", news.sync_db_context)
    with news.sync_db_context() as session:
        for raw in session.query(RawEvent).filter(RawEvent.raw_content.startswith("Palghar"), RawEvent.raw_content.notlike("%sample%")):
            raw.raw_metadata = {**raw.raw_metadata, "ingested_via": "rss_connector"}
        session.commit()
    queued = []
    from eureka.processor import muril_tasks
    monkeypatch.setattr(muril_tasks, "process_muril_sentiment_task", SimpleNamespace(delay=queued.append))
    saved = tmp_path / "tags.json"
    assert retag.retag(saved) == len(queued) == 3
    with news.sync_db_context() as session:
        for event_id in queued:
            session.get(CanonicalEvent, uuid.UUID(event_id)).sentiment_label = "neutral"
        session.commit()
    assert retag.restore(saved) == 3
    assert answer(MOOD_QUESTION)[1]["data"]["counts"]["negative"] == 2
    with pytest.raises(FileExistsError):
        retag.retag(saved)


def _activity(role, district=None):
    from fastapi.testclient import TestClient

    from eureka.api.main import app
    from eureka.api.auth import create_access_token

    token = create_access_token("officer", role, district)
    return TestClient(app).get("/api/v1/activity", headers={"Authorization": f"Bearer {token}"})


def test_dashboard_activity_counts_real_records_only(store):
    body = _activity(UserRole.DG_STATE_ADMIN).json()
    districts = {row["district_code"]: row for row in body["districts"]}
    assert len(districts) == 36 and (body["releases"], body["news"], body["unverified"]) == (2, 4, 4)
    assert {key: districts["MH-03"][key] for key in ("releases", "news", "negative", "positive")} == {"releases": 0, "news": 3, "negative": 2, "positive": 1}
    assert districts["MH-07"]["releases"] == 1
    assert body["tone"] == {"negative": 3, "neutral": 0, "positive": 1}
    assert len(body["headlines"]) == 6 and not any("sample" in item["title"] for item in body["headlines"])


def test_dashboard_activity_stays_inside_the_officers_area(store):
    store("Verified Palghar news", "MH-03", "positive", verified=True)
    body = _activity(UserRole.DIO_DESK, district="MH-03").json()
    assert [row["district_code"] for row in body["districts"]] == ["MH-03"]
    assert body["unverified"] == 0 and [item["title"] for item in body["headlines"]] == ["Verified Palghar news"]


def test_dashboard_activity_needs_a_login():
    from fastapi.testclient import TestClient

    from eureka.api.main import app

    assert TestClient(app).get("/api/v1/activity").status_code == 401
