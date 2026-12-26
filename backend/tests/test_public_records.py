"""Published figures keep their source, stay inside the officer's area and answer only what they hold."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eureka.api.auth import create_access_token
from eureka.api.routers import public_records_router
from eureka.copilot import intent_router, public_records
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.tools import CopilotPrincipal
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.models.enums import UserRole
from eureka.public_records import read_dataset, videos

STATE = CopilotPrincipal(username="dg", role=UserRole.DG_STATE_ADMIN)
PUNE = CopilotPrincipal(username="pune", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-07")
FEED = (
    '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015"><entry><yt:videoId>abc</yt:videoId>'
    "<title>Cabinet decisions</title><published>2026-12-26T06:47:21+00:00</published></entry></feed>"
)


def ask(question, principal=STATE, language="en"):
    found = public_records.public_records_for_question(question.lower(), principal)
    if not found:
        return None
    return found[0], found[1], ViewSpecBuilder.build_from_tool_result("public_records", found[1], language=language).components


def test_the_figures_add_up_and_name_their_source():
    departments = read_dataset("grievances_by_department")
    for key in ("total", "resolved", "pending"):
        assert sum(row[key] for row in departments["rows"]) == departments["total"][key]
    districts = read_dataset("grievances_by_district")["rows"]
    assert len({row["district_code"] for row in districts if row["office"] == "collector"}) == 36
    assert len(read_dataset("hoardings")["rows"]) == 113
    for name in ("grievances_by_department", "grievances_by_district", "hoardings", "offices", "accounts"):
        assert {"source", "collected", "rows"} <= set(read_dataset(name))


def test_state_question_gives_department_counts_with_the_source():
    args, result, parts = ask("How many citizen complaints are pending across Maharashtra?")
    assert (args.subject, args.district_codes, args.by_district) == ("grievances", [], False)
    assert "8,42,769 complaints: 7,19,395 resolved and 1,23,374 still pending" in parts[0].message
    assert "Aaple Sarkar" in parts[-1].content and "2026-12-26" in parts[-1].content
    evidence = build_evidence_pack_from_tool_data("public_records", result).items
    assert {item.value for item in evidence} == {842769, 719395, 123374}


@pytest.mark.parametrize("question, language", [("पुणे जिल्ह्यात किती तक्रारी प्रलंबित आहेत?", "mr"), ("How many complaints are pending in Pune?", "en")])
def test_district_question_says_the_figures_are_from_june_2025(question, language):
    args, _result, parts = ask(question, language=language)
    assert args.district_codes == ["MH-07"]
    assert {"mr": "जून 2025", "en": "June 2025"}[language] in parts[0].message
    assert len(parts[1].rows) == 3


def test_one_department_and_district_ranking():
    assert ask("How many agriculture department complaints are pending?")[0].department == "Agriculture"
    args, _result, parts = ask("Which district has the most pending complaints?")
    assert args.by_district and parts[1].component == "BarChart" and len(parts[1].data) == 10


@pytest.mark.parametrize("question", [
    "Show PM-KISAN scheme grievance matrix across Maharashtra districts.",
    "पालघर (MH-03) जिल्ह्याचा सध्याचा एकत्रित निर्देशांक आणि मुख्य तक्रारी सांगा.",
    "Nashik (MH-21) vs Ahilyanagar (MH-25) sentiment polarity and grievance volume comparison.",
    "Assess Jal Jeevan Mission drinking water supply grievances in Palghar (MH-03).",
    "How many complaints about potholes in Pune?",
    "Hoarding collapse in Ghatkopar",
    "Show Palghar profile",
])
def test_questions_the_figures_cannot_answer_go_elsewhere(question):
    assert ask(question) is None


def test_hoardings_are_listed_only_where_an_official_list_exists():
    _args, _result, parts = ask("List the official hoardings in Mira Bhayandar")
    assert "113 hoarding entries" in parts[0].message and len(parts[1].items) == 15
    assert parts[1].items[0]["url"].startswith("https://www.mbmc.gov.in/")
    assert "No official hoarding list" in ask("Show hoardings in Pune")[2][0].message


def test_an_officer_sees_only_their_own_district():
    args, result, _parts = ask("How many complaints are pending?", PUNE)
    assert args.by_district and {row["district_code"] for row in result["data"]["rows"]} == {"MH-07"}
    assert ask("How many complaints are pending in Nagpur?", PUNE)[1]["error"] == "PERMISSION_DENIED"
    refused = public_records.tool_public_records(PUNE, public_records.PublicRecordsArgs(subject="hoardings", district_codes=["MH-04"]))
    assert refused["error"] == "PERMISSION_DENIED" and "data" not in refused


def test_the_fast_path_uses_the_published_figures():
    assert intent_router.match_fast_path("How many complaints are pending in Maharashtra?", STATE)[0] == "public_records"


def client(role, district=None):
    app = FastAPI()
    app.include_router(public_records_router.router)
    return TestClient(app, headers={"Authorization": f"Bearer {create_access_token('someone', role, district)}"})


def test_the_dashboard_data_is_limited_to_the_officers_area():
    everything = client(UserRole.DG_STATE_ADMIN).get("/api/v1/public-records").json()
    assert (len(everything["hoardings"]["rows"]), len(everything["district_grievances"]["rows"])) == (113, 104)
    own = client(UserRole.DIO_DESK, "MH-07").get("/api/v1/public-records").json()
    assert own["hoardings"]["rows"] == []
    assert {row["district_code"] for row in own["district_grievances"]["rows"] + own["offices"]["rows"]} == {"MH-07"}
    app = FastAPI()
    app.include_router(public_records_router.router)
    assert TestClient(app).get("/api/v1/public-records").status_code == 401


def test_a_feed_that_fails_keeps_the_last_list_and_is_not_asked_again_at_once(monkeypatch):
    calls = []

    def read(url, timeout):
        calls.append(url)
        if len(calls) > 2:
            raise videos.httpx.ConnectError("down")
        return videos.httpx.Response(200, text=FEED, request=videos.httpx.Request("GET", url))

    monkeypatch.setattr(videos.httpx, "get", read)
    monkeypatch.setattr(videos, "_latest", {})
    monkeypatch.setattr(videos, "_next_check", float("-inf"))
    first = videos.latest_videos()
    assert [channel["videos"][0]["video_id"] for channel in first] == ["abc", "abc"]
    assert videos.latest_videos() == first and len(calls) == 2
    monkeypatch.setattr(videos, "_next_check", float("-inf"))
    assert videos.latest_videos() == first and len(calls) == 4


def test_private_landowner_names_are_not_stored():
    data = json.loads((Path(videos.__file__).parent / "data" / "hoardings.json").read_text(encoding="utf-8"))
    assert {key for row in data["rows"] for key in row} == {"district_code", "city", "land", "kind", "place", "size_ft", "count"}
