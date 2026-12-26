"""Copilot answers about news and events come from official releases, inside the officer's area."""

import json
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from eureka.copilot import intent_router, records
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.records import RecordsOverviewArgs, args_for_question, parse_period, tool_records_overview, topic_terms
from eureka.copilot.openui_generator import detect_language
from eureka.copilot.records_view import records_summary, unscored_components
from eureka.copilot.tools import CopilotPrincipal
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.ingestion import mahasamvad as importer
from eureka.models.enums import CanonicalEventStatus, DetectedLanguage, UserRole, VerificationStatus
from eureka.models.orm import (
    CanonicalEvent, EventSourceLink, IngestionRun, NormalizedRecord, RawEvent, SourceRegistry,
)

STATE = CopilotPrincipal(username="dg", role=UserRole.DG_STATE_ADMIN)
PUNE = CopilotPrincipal(username="dm", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-07")
KONKAN = CopilotPrincipal(username="dh", role=UserRole.DIVISION_HEAD, division="Konkan")

# Portal categories: 235 Pune, 243 Nashik, 261 Nagpur, 224 Thane. 16 has no district.
POSTS = [
    (1, "2026-12-20T05:00:00", "पुणे येथे पाणीपुरवठा योजनेचे उद्घाटन", [235]),
    (2, "2026-12-10T05:00:00", "पुणे जिल्ह्यात आरोग्य शिबिर", [235]),
    (3, "2026-10-10T05:00:00", "नाशिक कुंभमेळा तयारी आढावा", [243]),
    (4, "2026-11-30T19:00:00", "नागपूर अधिवेशन", [261]),
    (5, "2026-12-01T05:00:00", "ठाणे पाणीपुरवठा आढावा", [224]),
    (6, "2026-12-05T05:00:00", "मंत्रिमंडळ निर्णय", [16]),
    (7, "2020-03-04T05:00:00", "लातूर जुनी बातमी", [249]),
]


@pytest.fixture
def releases(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'releases.db'}", poolclass=NullPool)
    for model in (SourceRegistry, IngestionRun, RawEvent, NormalizedRecord, CanonicalEvent, EventSourceLink):
        model.__table__.create(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def context():
        with factory() as session:
            yield session

    monkeypatch.setattr(importer, "sync_db_context", context)
    monkeypatch.setattr(records, "sync_db_context", context)
    monkeypatch.setattr(records, "_today", lambda: date(2026, 12, 26))
    archive = tmp_path / "releases.jsonl"
    archive.write_text("\n".join(json.dumps({
        "id": number, "date_gmt": published, "link": f"https://mahasamvad.in/{number}/", "title": {"rendered": title},
        "content": {"rendered": f"<p>{title}</p>"}, "categories": categories,
    }) for number, published, title, categories in POSTS), encoding="utf-8")
    importer.import_file(archive, apply=True)

    # A seeded sample: approved and verified, but not from the portal.
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    with factory() as session:
        session.add(CanonicalEvent(
            id=uuid.uuid4(), title="Sample event", summary="Sample", primary_language=DetectedLanguage.ENGLISH,
            district_code="MH-07", status=CanonicalEventStatus.APPROVED, verification_status=VerificationStatus.VERIFIED,
            first_detected_at=now, last_updated_at=now,
        ))
        session.commit()
    yield
    engine.dispose()


def ask(principal, question):
    return tool_records_overview(principal, args_for_question(question, principal))


def counts(result):
    return {entry["district_code"]: entry["count"] for entry in result["data"]["by_district"] if entry["count"]}


def test_statewide_counts_leave_out_sample_events(releases):
    result = ask(STATE, "How many events per district")
    assert result["data"]["group"] == "district"
    assert counts(result) == {"MH-07": 2, "MH-21": 1, "MH-31": 1, "MH-04": 1}
    assert (result["data"]["total"], result["data"]["statewide"]) == (6, 1)


def test_district_news_lists_the_newest_first_with_sources(releases):
    result = ask(STATE, "Latest news in Pune")
    assert [hit["date"] for hit in result["data"]["hits"]] == ["2026-12-20", "2026-12-10"]
    assert result["data"]["hits"][0]["source_url"] == "https://mahasamvad.in/1/"
    assert sum(point["count"] for point in result["data"]["by_period"]) == 2


def test_dates_are_grouped_by_indian_day(releases):
    result = ask(STATE, "Nagpur news in December 2026")
    assert [hit["date"] for hit in result["data"]["hits"]] == ["2026-12-01"]


def test_a_quiet_district_falls_back_to_its_older_releases(releases):
    result = ask(STATE, "Latest news in Latur")
    assert result["data"]["total"] == 1
    assert result["data"]["start"].startswith("2020-03")


@pytest.mark.parametrize(("principal", "expected"), [(PUNE, {"MH-07": 2}), (KONKAN, {"MH-04": 1})])
def test_officers_see_only_their_area_and_no_statewide_releases(releases, principal, expected):
    result = ask(principal, "How many events per district")
    assert counts(result) == expected
    assert result["data"]["statewide"] == 0
    assert {hit["district_code"] for hit in result["data"]["hits"]} == set(expected)


def test_another_district_is_refused(releases):
    result = tool_records_overview(PUNE, RecordsOverviewArgs(district_codes=["MH-31"]))
    assert result["error"] == "PERMISSION_DENIED"


def test_topic_matches_inflected_words(releases):
    result = ask(STATE, "पाणीपुरवठ्याच्या बातम्या नकाशा")
    assert counts(result) == {"MH-07": 1, "MH-04": 1}


@pytest.mark.parametrize(("word", "root"), [
    ("पाणीपुरवठ्याच्या", "पाणीपुरवठ"), ("पाणीपुरवठा", "पाणीपुरवठ"), ("योजनांच्या", "योजन"), ("योजना", "योजन"),
    ("मुख्यमंत्री", "मुख्यमंत्र"), ("शेतकरी", "शेतकर"), ("health", "health"),
])
def test_counting_uses_the_whole_word_without_its_ending(word, root):
    assert records.word_root(word) == root


@pytest.mark.parametrize("question", ["Map of news about water", "पानी के समाचार का नक्शा"])
def test_topics_asked_in_english_or_hindi_find_marathi_releases(releases, question):
    assert counts(ask(STATE, question)) == {"MH-07": 1, "MH-04": 1}


def test_comparing_news_uses_releases_not_scores(releases):
    question = "Compare news in Pune and Nashik"
    assert intent_router.detect_analytical_plan(question, STATE) is None
    tool, _args, result = intent_router.match_fast_path(question, STATE)
    assert (tool, counts(result)) == ("records_overview", {"MH-07": 2, "MH-21": 1})
    assert intent_router.detect_analytical_plan("Compare scores of Pune and Nashik", STATE)["intent"] == "comparative_multi_district"


def test_missing_topic_is_named_without_mentioning_scores(releases):
    result = {"data": {"composite_index": None}, "source_status": "live"}
    records.add_records_when_unscored(result, "Latest news about submarines in Pune", STATE, ["MH-07"])
    notes = [part.message for part in unscored_components(result["records"]) if part.component == "Callout"]
    assert notes[0].startswith("No release mentions “submarines”")
    assert not any("score" in note for note in notes)


@pytest.mark.parametrize(("principal", "place"), [(STATE, "Maharashtra"), (KONKAN, "your area"), (PUNE, "Pune")])
def test_counts_name_the_area_they_cover(releases, principal, place):
    assert f"for {place}," in records_summary(ask(principal, "How many events per district")["data"])


@pytest.mark.parametrize(("question", "language"), [
    ("पुणे और नासिक के समाचार", "hi"), ("जिलेवार समाचार दिखाओ", "hi"), ("पुणे जिल्ह्यातील बातम्या", "mr"),
])
def test_hindi_and_marathi_are_told_apart(question, language):
    assert detect_language(question) == language


def test_unknown_topic_leaves_the_question_to_other_tools(releases):
    assert records.records_for_question("Latest news about submarines", STATE) is None


def test_an_empty_period_is_stated(releases):
    _args, result = records.records_for_question("Pune news in January 2021", STATE)
    spec = ViewSpecBuilder.build_from_tool_result("records_overview", result)
    assert [component.component for component in spec.components] == ["Heading", "Callout"]
    assert "No official releases were found for Pune, 01-01-2021" in spec.components[1].message


def test_mumbai_news_explains_why_it_is_empty(releases):
    _args, result = records.records_for_question("Latest news in Mumbai", STATE)
    spec = ViewSpecBuilder.build_from_tool_result("records_overview", result)
    assert "files Mumbai news as statewide" in spec.components[1].message


@pytest.mark.parametrize(("question", "period"), [
    ("news in the last 30 days", (date(2026, 11, 27), date(2026, 12, 26))),
    ("news in November 2026", (date(2026, 11, 1), date(2026, 11, 30))),
    ("डिसेंबर 2025 मधील बातम्या", (date(2025, 12, 1), date(2025, 12, 31))),
    ("गेल्या 7 दिवसांतील बातम्या", (date(2026, 12, 20), date(2026, 12, 26))),
    ("news in 2022", (date(2022, 1, 1), date(2022, 12, 31))),
    ("news since 2024", (date(2024, 1, 1), date(2026, 12, 26))),
    ("latest news", (None, None)),
])
def test_periods(monkeypatch, question, period):
    monkeypatch.setattr(records, "_today", lambda: date(2026, 12, 26))
    assert parse_period(question) == period


@pytest.mark.parametrize(("question", "terms"), [
    ("How many events per district", []),
    ("Latest news in Nagpur", []),
    ("नागपूर जिल्ह्यातील ताज्या बातम्या दाखवा", []),
    ("नासिक जिले के ताज़ा समाचार", []),
    ("Show a map of health releases by district", ["health"]),
    ("कुंभमेळा बातम्या", ["कुंभमेळा"]),
    ("बातम्यांचा हीटमॅप", []),
    ("गेल्या 7 दिवसांतील बातम्या", []),
    ("किसानों के समाचार", ["किसानों"]),
    ("Which district has the best news coverage", ["coverage"]),
])
def test_only_the_subject_is_a_topic(question, terms):
    assert topic_terms(question) == terms


@pytest.mark.parametrize(("question", "charts"), [
    ("How many events per district", ["MapView", "BarChart"]),
    ("Latest news in Pune", ["LineChart"]),
    ("Heatmap of news by district", ["Heatmap"]),
    ("Pie chart of news by district", ["PieChart"]),
    ("News in Pune and Nashik", ["BarChart", "LineChart"]),
])
def test_chart_follows_the_shape_of_the_data(releases, question, charts):
    spec = ViewSpecBuilder.build_from_tool_result("records_overview", ask(STATE, question))
    kinds = [component.component for component in spec.components]
    assert kinds == ["Heading", "Callout", *charts, "RecordList"]
    assert spec.to_openui_lang()


def test_labels_follow_the_language(releases):
    result = ask(STATE, "Latest news in Pune")
    marathi = ViewSpecBuilder.build_from_tool_result("records_overview", result, language="mr")
    assert marathi.title == "अधिकृत बातम्या: पुणे"


def test_evidence_quotes_the_counts_and_sources(releases):
    pack = build_evidence_pack_from_tool_data("records_overview", ask(STATE, "Latest news in Pune"))
    assert (pack.items[0].metric, pack.items[0].value) == ("official_releases", 2)
    assert pack.items[1].source_url == "https://mahasamvad.in/1/"


def test_score_questions_without_a_score_show_releases(releases, monkeypatch):
    profile = {"data": {"district_code": "MH-07", "name_en": "Pune", "composite_index": None, "pillars": {}},
               "source_status": "live", "as_of": "2026-12-26T00:00:00Z"}
    monkeypatch.setattr(intent_router, "tool_district_profile", lambda *_: dict(profile))
    tool, _args, result = intent_router.match_fast_path("Show score for Pune", STATE)
    spec = ViewSpecBuilder.build_from_tool_result(tool, result)
    assert tool == "district_profile"
    assert spec.components[1].message.startswith("No performance score yet")
    assert "RecordList" in [component.component for component in spec.components]


def test_a_real_score_is_left_alone(releases):
    result = {"data": {"composite_index": 61.0}, "source_status": "live"}
    records.add_records_when_unscored(result, "Show score for Pune", STATE, ["MH-07"])
    assert "records" not in result


@pytest.mark.parametrize(("officer", "code", "expected"), [
    ({"role": UserRole.DG_STATE_ADMIN}, "MH-07", 200),
    ({"role": UserRole.DISTRICT_COLLECTOR, "district_code": "MH-07"}, "MH-07", 200),
    ({"role": UserRole.DISTRICT_COLLECTOR, "district_code": "MH-07"}, "MH-31", 403),
])
def test_district_page_reads_the_same_releases(releases, officer, code, expected):
    from fastapi.testclient import TestClient

    from eureka.api.auth import create_access_token
    from eureka.api.main import app

    token = create_access_token("officer", **officer)
    response = TestClient(app).get(f"/api/v1/districts/{code}/releases", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == expected
    if expected == 200:
        assert response.json()["hits"][0]["source_url"].startswith("https://mahasamvad.in/")


@pytest.mark.parametrize("module", ["eureka.api.main", "eureka.copilot.hybrid_retriever", "eureka.copilot.records"])
def test_any_module_can_be_loaded_first(module):
    code = f"import {module}, eureka.copilot.router as r; assert 'records_overview' in r.COPILOT_TOOLS_MAP"
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert loaded.returncode == 0, loaded.stderr[-600:]
