"""Questions an officer reported on 27 December 2026, each with the answer it should have had."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from eureka.copilot import intent_router, news, records, router, tools
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.models.enums import UserRole
from eureka.models.orm import FactCheckTicket
from test_copilot_news import PALGHAR, STATE, answer, listed, store  # noqa: F401

DELHI = "how did protest in delhi affected maharashtra"


@pytest.fixture
def tickets(store, monkeypatch):  # noqa: F811
    with news.sync_db_context() as session:
        FactCheckTicket.__table__.create(session.get_bind())
    monkeypatch.setattr(tools, "sync_db_context", news.sync_db_context)

    def add(district, count=1, kind="sample", minutes_old=300):
        for number in range(count):
            event_id = store(f"Claim {district} {number}", district, kind=kind)
            with news.sync_db_context() as session:
                session.add(FactCheckTicket(
                    id=uuid.uuid4(), canonical_event_id=uuid.UUID(event_id), claim_text=f"Claim {district} {number}", is_rumor=True,
                    event_timestamp=datetime.now(timezone.utc) - timedelta(minutes=minutes_old), status="OPEN",
                ))
                session.commit()

    return add


def texts(components):
    return " ".join(part.message for part in components if part.component == "Callout")


@pytest.mark.parametrize("question", ["what is kalyan sentiment as of now", "what is the mood in kalyan right now"])
def test_a_towns_marathi_headlines_answer_its_english_name(store, question):  # noqa: F811
    store("कल्याण स्थानकात गर्दी", "MH-04", "negative")
    store("ठाण्यात नवा पूल", "MH-04", "positive")
    tool, result, components = answer(question)
    assert (tool, result["data"]["topic"], result["data"]["total"]) == ("sentiment_overview", "kalyan", 1)
    assert listed(components) == {"कल्याण स्थानकात गर्दी": "Unverified"}


def test_a_town_without_headlines_gets_its_districts_mood_and_says_so(store):  # noqa: F811
    store("ठाण्यात नवा पूल", "MH-04", "positive")
    _tool, result, components = answer("what is kalyan sentiment as of now")
    assert result["data"]["total"] == 1
    assert texts(components).startswith("No headline names “Kalyan”, so this is the mood for all of Thane.")


@pytest.mark.parametrize("question,code", [
    ("thane sentiment analysis", "MH-04"), ("mumbai sentiment analysis and factors affecting it", "MH-01"),
    ("sambhajinagar sentiment analysis based on reports", "MH-17"), ("give me a detailed sentiment report for pune", "MH-07"),
    ("overall public mood in nashik with explanation", "MH-21"), ("पुणे भावना विश्लेषण", "MH-07"),
])
def test_words_about_the_answer_are_not_a_topic(store, question, code):  # noqa: F811
    store("नवा पूल", code, "positive")
    tool, result, _components = answer(question)
    assert (tool, result["data"]["topic"]) == ("sentiment_overview", "") and result["data"]["total"]


def test_a_word_no_headline_has_does_not_hide_the_districts_mood(store):  # noqa: F811
    store("ठाण्यात नवा पूल", "MH-04", "positive")
    _tool, result, components = answer("thane sentiment zzgauge")
    assert result["data"]["total"] == 1 and "this is the mood for all of Thane" in texts(components)


def test_a_town_with_few_headlines_also_shows_its_district(store):  # noqa: F811
    store("कल्याण स्थानकात गर्दी", "MH-04", "negative")
    store("ठाण्यात नवा पूल", "MH-04", "positive")
    text = texts(answer("what is kalyan sentiment")[2])
    assert "only 1 for Thane" in text and "For all of Thane: 2 headlines, negative 1, neutral 0, positive 1." in text


def test_another_topic_without_headlines_is_not_widened(store):  # noqa: F811
    store("ठाण्यात नवा पूल", "MH-04", "positive")
    assert answer("sentiment about water in thane")[1]["data"]["total"] == 0


@pytest.mark.parametrize("question", [
    "how much percentage of verified news is in palghar", "पालघरमधील किती टक्के बातम्या पडताळलेल्या आहेत?", "पालघर में कितने प्रतिशत समाचार सत्यापित हैं?",
])
def test_the_verified_share_is_counted(store, question):  # noqa: F811
    store("Palghar jetty opened", "MH-03", verified=True)
    store("पालघर विकास आराखडा", "MH-03", kind="release")
    tool, result, components = answer(question)
    assert tool == "verified_share"
    assert {key: result["data"][key] for key in ("headlines", "verified", "percent", "releases")} == {"headlines": 4, "verified": 1, "percent": 25, "releases": 1}
    assert "1 of 4 collected headlines for Palghar are verified (25%)" in texts(components)
    assert "verified_percent" in {item.metric for item in build_evidence_pack_from_tool_data(tool, result).items}


def test_other_officers_are_not_told_how_much_is_unverified(store):  # noqa: F811
    _tool, result, components = answer("what percentage of news is verified in palghar", PALGHAR)
    assert result["data"]["percent"] is None and result["data"]["headlines"] == 0
    assert "Only state administrators can see how many are unverified" in texts(components)
    assert answer("what percentage of news is verified in pune", PALGHAR)[1]["error"] == "PERMISSION_DENIED"


def test_an_event_outside_the_state_needs_records_that_name_it(store, monkeypatch):  # noqa: F811
    monkeypatch.setattr(intent_router, "sort_question", lambda _query: None)
    assert intent_router.match_fast_path(DELHI, STATE) is None
    store("दिल्लीतील आंदोलनाचे राज्यात पडसाद", None, "negative")
    store("दिल्लीत महाराष्ट्र दिन साजरा", None, "positive")
    tool, _result, components = answer(DELHI)
    assert tool == "records_overview" and list(listed(components)) == ["दिल्लीतील आंदोलनाचे राज्यात पडसाद"]
    assert "do not measure its effect" in texts(components)


def test_search_hits_that_only_share_the_place_are_dropped():
    hits = [
        {"title": "राजधानीत महाराष्ट्र दिन साजरा", "text": "New Delhi: farmers affected by rain in Maharashtra"},
        {"title": "दिल्लीत शेतकऱ्यांचे आंदोलन", "text": ""},
    ]
    assert records.keep_on_subject({"hits": hits}, DELHI)["hits"] == hits[1:]
    assert records.keep_on_subject({"hits": hits[:1]}, DELHI)["off_subject"] == "protest delhi"
    unchanged = {"hits": hits}
    assert records.keep_on_subject(unchanged, "crop insurance for farmers in Beed") is unchanged


def test_the_district_with_most_rumours_is_named(tickets):
    tickets("MH-21", 3)
    tickets("MH-20", 1)
    tool, _result, components = answer("which district has the most number of rumors")
    assert tool == "active_rumors"
    assert "4 open rumour tickets for Maharashtra. 4 are past the 90-minute limit. Most: Nashik (3), Beed (1)." in texts(components)
    chart = next(part for part in components if part.component == "BarChart")
    assert [row["name"] for row in chart.data] == ["Nashik", "Beed"]


def test_sample_tickets_are_marked(tickets):
    tickets("MH-21", 2)
    tool, result, components = answer("sla rumors")
    assert "These are sample tickets, not real reports." in texts(components)
    assert {item.source_status for item in build_evidence_pack_from_tool_data(tool, result).items} == {"unverified"}
    tickets("MH-21", 1, kind="news", minutes_old=1)
    assert "2 of these are sample tickets" in texts(answer("sla rumors")[2])
    assert "2 are past the 90-minute limit" in texts(answer("sla rumors")[2])


@pytest.mark.parametrize("language", ["en", "mr", "hi"])
def test_no_rumours_is_one_sentence_without_an_empty_table(tickets, language):
    _tool, _result, components = answer("how many rumors are there in thane", language=language)
    assert [part.component for part in components] == ["Heading", "Callout"]


def test_counted_rumours_are_not_rewritten_by_the_model():
    assert {"active_rumors", "verified_share"} <= router.ANSWERED_FROM_COUNTS


def test_a_failing_new_path_falls_back_to_the_earlier_answer(store, monkeypatch):  # noqa: F811
    def broken(_query, _principal):
        raise RuntimeError("broken")

    monkeypatch.setattr(news, "verified_share_for_question", broken)
    monkeypatch.setattr(news, "outside_event_for_question", broken)
    monkeypatch.setattr(intent_router, "sort_question", lambda _query: None)
    assert answer("how many verified news in palghar")[0] in {"records_overview", "district_profile"}
    assert intent_router.match_fast_path(DELHI, STATE) is None


def test_the_answer_stream_abstains_when_no_record_is_on_the_subject(monkeypatch):
    from fastapi.testclient import TestClient

    from eureka.api.auth import create_access_token
    from eureka.api.main import app

    hit = {"source_type": "canonical_events", "source_id": "1", "title": "राजधानीत महाराष्ट्र दिन", "text": "New Delhi, Maharashtra", "snippet": "New Delhi"}
    monkeypatch.setattr(router, "match_fast_path", lambda *_: None)
    monkeypatch.setattr(router, "hybrid_retrieve", lambda *_args, **_kwargs: {"hits": [hit], "source_status": "live"})
    token = create_access_token("dg", UserRole.DG_STATE_ADMIN, None)
    body = TestClient(app).post("/api/v1/copilot/query", json={"query": DELHI}, headers={"Authorization": f"Bearer {token}"}).text
    done = json.loads(body.split("event: done\ndata: ")[1].split("\n")[0])
    assert done["abstained"] and done["source_status"] == "live"
    assert done["what_is_missing"] == ["No record you can see mentions: protest, delhi."]
