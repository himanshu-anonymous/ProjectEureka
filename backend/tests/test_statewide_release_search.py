"""Statewide releases are found by statewide officers only, and distinctive words rank first."""

import importlib.util
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eureka.copilot import hybrid_retriever
from eureka.copilot.tools import CopilotPrincipal
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.models.enums import CanonicalEventStatus, VerificationStatus
from eureka.models.orm import CanonicalEvent, FactCheckTicket

NOW = datetime.now(timezone.utc)
RELEASES = [
    ("लाडकी बहीण योजनेचा हप्ता जमा", "पात्र महिलांच्या खात्यात रक्कम जमा.", None, 20),
    ("लाडकी बहीण लाभार्थी मेळावा", "पुण्यात मेळावा.", "MH-07", 25),
]
RELEASES += [
    (f"{topic} योजना आढावा", "मुख्यमंत्री योजना. " * 8, "MH-07" if number % 2 else "MH-31", number)
    for number, topic in enumerate(["सिंचन", "घरकुल", "क्रीडा", "रस्ते", "वीज", "आरोग्य", "शिक्षण", "पर्यटन", "उद्योग", "वने"], 1)
]


@pytest.fixture(autouse=True)
def releases(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    for model in (CanonicalEvent, FactCheckTicket):
        model.__table__.create(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        for title, summary, district, age in RELEASES:
            published = NOW - timedelta(days=age)
            session.add(CanonicalEvent(
                id=uuid.uuid4(), title=title, summary=summary, district_code=district,
                status=CanonicalEventStatus.APPROVED, verification_status=VerificationStatus.VERIFIED,
                first_detected_at=published, last_updated_at=published,
            ))

    @contextmanager
    def context():
        with sessions() as session:
            yield session

    monkeypatch.setattr(hybrid_retriever, "sync_db_context", context)
    monkeypatch.setattr(hybrid_retriever, "_db_tcp_reachable", lambda *_: True)
    yield
    engine.dispose()


def search(principal, **kwargs):
    return hybrid_retriever.hybrid_retrieve(
        principal, "मुख्यमंत्री लाडकी बहीण योजना", use_dense=False, use_graph=False, use_reranker=False, **kwargs
    )


def titles(result):
    return [hit["title"] for hit in result["hits"]]


STATE = CopilotPrincipal(username="a", role="DG State Admin")


def test_distinctive_words_outrank_common_ones():
    assert set(titles(search(STATE))[:2]) == {RELEASES[0][0], RELEASES[1][0]}


@pytest.mark.parametrize(("principal", "filters"), [
    (CopilotPrincipal(username="b", role="District Collector", district_code="MH-07"), {}),
    (CopilotPrincipal(username="c", role="Division Head", division="Pune"), {}),
    (STATE, {"district_code": "MH-07"}),
])
def test_statewide_release_stays_out_of_a_district_scope(principal, filters):
    result = search(principal, **filters)
    assert RELEASES[1][0] in titles(result)
    assert RELEASES[0][0] not in titles(result)
    assert {hit["district_code"] for hit in result["hits"]} == {"MH-07"}


def test_search_view_lists_the_hits():
    result = search(STATE)
    view = ViewSpecBuilder.build_from_tool_result("hybrid_retriever", result)
    listed = next(part for part in view.components if part.component == "RecordList")
    assert len(listed.items) == len(result["hits"]) > 0
    assert "Statewide" in {item["place"] for item in listed.items}


def test_stored_search_column_uses_the_same_spelling_rules():
    path = Path(__file__).parents[1] / "alembic" / "versions" / "009_event_search_column.py"
    spec = importlib.util.spec_from_file_location("event_search_column", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.FOLD_FROM == hybrid_retriever._FOLD_FROM + hybrid_retriever._FOLD_DROP
    assert migration.FOLD_TO == hybrid_retriever._FOLD_TO
