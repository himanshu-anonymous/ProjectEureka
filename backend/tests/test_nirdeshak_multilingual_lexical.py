"""Marathi and Hindi lexical recall: folding, inflection and a pool wider than the result limit."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from eureka.copilot import hybrid_retriever
from eureka.copilot.tools import ALIAS_TO_DISTRICT_CODE, CopilotPrincipal
from eureka.ingestion.district_tagger import MULTILINGUAL_DISTRICT_CITY_ALIASES
from eureka.models.orm import Base, CanonicalEvent

NOW = datetime.now(timezone.utc)


def _event(title, district="MH-07", summary="अहवाल सादर", age_days=0, status="approved"):
    return CanonicalEvent(
        id=uuid.uuid4(),
        title=title,
        summary=summary,
        primary_language="mr",
        district_code=district,
        district_name=district,
        status=status,
        verification_status="VERIFIED",
        first_detected_at=NOW,
        last_updated_at=NOW - timedelta(days=age_days),
    )


@pytest.fixture
def search(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def db_context():
        with session_factory() as session:
            yield session

    monkeypatch.setattr(hybrid_retriever, "sync_db_context", db_context)

    def run(query, events, **principal):
        with session_factory() as session:
            session.add_all(events)
            session.commit()
        user = CopilotPrincipal(username="u", **(principal or {"role": "dg_admin"}))
        result = hybrid_retriever.hybrid_retrieve(
            user, query, use_dense=False, use_graph=False, use_reranker=False
        )
        return [hit["title"] for hit in result["hits"]]

    yield run
    engine.dispose()


def test_fold_unifies_spelling_variants():
    fold = hybrid_retriever.fold
    assert fold("शेतकऱ्यांना") == fold("शेतकर्\u200dयांना")
    assert fold("ज़मीन") == fold("\u095bमीन") == "जमीन"
    assert fold("७/१२ Portal") == "7/12 portal"


@pytest.mark.parametrize(
    ("query", "title"),
    [
        ("पाण्याच्या टंचाईची स्थिती", "शहरात पाणी टंचाई"),
        ("शेतकऱ्यांना अनुदानाची मदत", "शेतकरी अनुदान मंजूर"),
        ("पीक विम्याचे पैसे", "पीक विमा वाटप"),
        ("डेंगू की जानकारी", "डेंग्यू नियंत्रण मोहीम"),
        ("हेल्पलाइन १९३०", "Cyber helpline 1930"),
    ],
)
def test_inflected_or_folded_query_finds_record(search, query, title):
    assert search(query, [_event(title), _event("रस्ते बांधणी")]) == [title]


@pytest.mark.parametrize(
    ("query", "title"),
    [
        ("सोन्याचा भाव किती", "मोफत ताप चिकित्सा केंद्र"),
        ("महाराजांचा जन्म", "महारेरा ग्राहक तक्रार"),
        ("महाराष्ट्राच्या राज्यपालांचे वय", "महारेरा ग्राहक तक्रार"),
        ("जिल्ह्यातील सिनेमागृहे", "जिल्हा परिषद शाळा"),
        ("दिल्लीची ट्रेन", "नागरिकांना परत मिळवून दिले"),
        ("परीक्षा निकाल", "पुलाचे परीक्षण पूर्ण"),
        ("a_b", "axb camp"),
    ],
)
def test_single_prefix_or_wildcard_match_is_not_evidence(search, query, title):
    assert search(query, [_event(title)]) == []


def test_joiner_does_not_split_a_keyword():
    assert len(hybrid_retriever.extract_query_keywords("शेतकर्\u200dयांना")) == 1


def test_older_better_match_survives_newer_partial_matches(search):
    newer = [_event(f"पाणी बैठक {n}") for n in range(160)]
    best = _event("पाणी जलवाहिनी दुरुस्ती पूर्ण", age_days=2)
    assert search("पाणी जलवाहिनी दुरुस्ती", [*newer, best])[0] == best.title


def test_inflected_match_stays_inside_officer_scope(search):
    events = [
        _event("शहरात पाणी टंचाई", district="MH-03"),
        _event("ग्रामीण पाणी टंचाई", district="MH-05"),
        _event("पाणी टंचाई मसुदा", district="MH-03", status="pending_review"),
    ]
    assert search("पाण्याच्या टंचाईची स्थिती", events, role="district_collector", district_code="MH-03") == [
        "शहरात पाणी टंचाई"
    ]


def test_district_name_alone_is_not_evidence_for_a_topic(search):
    events = [_event("Metro line inspection in Pune", district="MH-07")]
    assert search("cotton procurement in Pune", events) == []
    assert search("Pune", events) == [events[0].title]


def test_copilot_and_ingestion_agree_on_district_spellings():
    conflicts = [
        (alias, code, ALIAS_TO_DISTRICT_CODE[alias.lower()])
        for code, aliases in MULTILINGUAL_DISTRICT_CITY_ALIASES.items()
        for alias in aliases
        if ALIAS_TO_DISTRICT_CODE.get(alias.lower(), code) != code
    ]
    assert conflicts == []
