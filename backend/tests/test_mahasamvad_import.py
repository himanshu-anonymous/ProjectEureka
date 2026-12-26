"""Official releases keep their date, source and district, and an import can be undone."""

import json
import uuid
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from eureka.core.celery_app import celery_app
from eureka.core.reference_data import DISTRICTS
from eureka.ingestion import mahasamvad as importer
from eureka.models.orm import (
    BindingDecision, CanonicalEvent, EntityMention, EventSourceLink, ExtractedEntity, ExtractedRelation,
    FactCheckTicket, HumanReviewAction, IngestionRun, NormalizedRecord, OutboxEvent, RawEvent, SourceRegistry,
)

# Category names as published by the portal on 2026-12-26.
PORTAL_NAMES = {
    224: "ठाणे", 225: "पालघर", 226: "रायगड", 227: "रत्नागिरी", 230: "कोल्हापूर", 231: "सिंधुदुर्ग", 232: "सांगली",
    234: "सातारा", 235: "पुणे", 236: "सोलापूर", 238: "छत्रपती संभाजीनगर", 240: "जालना", 241: "बीड", 243: "नाशिक",
    244: "अहिल्यानगर", 245: "धुळे", 246: "जळगाव", 247: "नंदुरबार", 249: "लातूर", 250: "नांदेड", 251: "धाराशिव",
    252: "परभणी", 254: "अमरावती", 255: "यवतमाळ", 256: "अकोला", 257: "वाशिम", 258: "बुलढाणा", 261: "नागपूर",
    262: "वर्धा", 263: "चंद्रपूर", 264: "गडचिरोली", 265: "भंडारा", 266: "गोंदिया", 275: "हिंगोली",
}
MODELS = (SourceRegistry, IngestionRun, RawEvent, NormalizedRecord, CanonicalEvent, EventSourceLink,
          BindingDecision, FactCheckTicket, HumanReviewAction, OutboxEvent, ExtractedEntity, EntityMention,
          ExtractedRelation)


def post(post_id, title, categories=(16,), body="<p>शासनाचा&nbsp;निर्णय</p><script>x()</script>"):
    return {"id": post_id, "date_gmt": "2020-03-04T05:06:07", "link": f"https://mahasamvad.in/{post_id}/",
            "title": {"rendered": title}, "content": {"rendered": body}, "categories": list(categories)}


@pytest.fixture
def sessions(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    for model in MODELS:
        model.__table__.create(engine)
    factory = sessionmaker(engine)

    @contextmanager
    def context():
        with factory() as session:
            yield session

    monkeypatch.setattr(importer, "sync_db_context", context)
    yield factory
    engine.dispose()


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "releases.jsonl"
    posts = [post(1, "जलसंधारण आढावा", [222, 257]), post(2, "मुंबईत बैठक"), post(3, "मुंबईत बैठक"), post(4, "रिकामे", body="")]
    path.write_text("\n".join(json.dumps(p) for p in posts), encoding="utf-8")
    return path


def count(sessions, model):
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_category_map_matches_the_portal_names():
    codes = {name_mr: code for code, _division, _name, name_mr, *_ in DISTRICTS}
    assert importer.CATEGORY_DISTRICTS == {number: codes[name] for number, name in PORTAL_NAMES.items()}


@pytest.mark.parametrize(("categories", "title", "expected"), [
    ([222, 256], "नागपूर येथे बैठक", "MH-30"),
    ([16], "नाशिकमधील रस्त्यांची कामे", "MH-21"),
    ([16], "नाशिक आणि धुळे जिल्ह्यांना निधी", None),
    ([235, 243], "संयुक्त बैठक", None),
    ([233], "विभागीय आढावा", None),
    ([16], "मुंबई येथे मंत्रिमंडळ बैठक", None),
    ([16], "बीडीओ पदांची भरती", None),
    ([16], "कबड्डी स्पर्धेत कोल्हापूर विभाग प्रथम", None),
    ([16], "अमरावती विभागातील कार्यालये", None),
    ([16], "मुंबई-पुणे महानगर पाणीपुरवठा", None),
])
def test_district_is_known_or_left_empty(categories, title, expected):
    assert importer.release_district(categories, title) == expected


def test_report_writes_nothing(sessions, archive):
    counts = importer.import_file(archive, apply=False)
    assert (counts["read"], counts["new"], counts["duplicate"], counts["empty"]) == (4, 2, 1, 1)
    assert [count(sessions, model) for model in MODELS] == [0] * len(MODELS)


def test_import_keeps_provenance_and_skips_repeats(sessions, archive):
    assert importer.import_file(archive, apply=True)["new"] == 2
    assert importer.import_file(archive, apply=True)["already stored"] == 2
    with sessions() as session:
        event = session.scalar(select(CanonicalEvent).where(CanonicalEvent.district_code == "MH-28"))
        assert (event.status, event.verification_status) == ("approved", "VERIFIED")
        assert event.first_detected_at.year == event.last_updated_at.year == 2020
        assert event.summary == "शासनाचा निर्णय"
        link = session.scalar(select(EventSourceLink).where(EventSourceLink.canonical_event_id == event.id))
        assert link.bound_by == "source-approved:mahasamvad"
        raw = session.scalar(select(RawEvent).join(NormalizedRecord).where(NormalizedRecord.id == link.normalized_record_id))
        assert raw.raw_metadata["url"] == "https://mahasamvad.in/1/"


def test_removing_a_run_leaves_other_events(sessions, archive):
    importer.import_file(archive, apply=True)
    with sessions.begin() as session:
        run_id = session.scalar(select(IngestionRun.id))
        event = session.scalars(select(CanonicalEvent)).first()
        session.add(CanonicalEvent(id=uuid.uuid4(), title="Other", summary="Other",
                                   first_detected_at=event.first_detected_at, last_updated_at=event.last_updated_at))
    assert importer.remove_run(run_id, apply=False) == 2
    assert count(sessions, CanonicalEvent) == 3
    assert importer.remove_run(run_id, apply=True) == 2
    assert [count(sessions, m) for m in (IngestionRun, RawEvent, NormalizedRecord, EventSourceLink, CanonicalEvent)] == [0, 0, 0, 0, 1]
    with pytest.raises(ValueError):
        importer.remove_run(uuid.uuid4(), apply=True)


def snapshot(sessions):
    with sessions() as session:
        return {m.__tablename__: session.execute(select(m.__table__).order_by(m.id)).all() for m in MODELS}


@pytest.mark.parametrize("dependency", [
    "shared_event", "shared_record", "ticket", "decision_event", "decision_record",
    "review", "outbox", "mention", "relation", "missing_link", "changed_owner", "incomplete",
])
def test_rollback_refuses_dependencies_without_changing_any_rows(sessions, archive, dependency):
    importer.import_file(archive, apply=True)
    with sessions() as session:
        run_id = session.scalar(select(IngestionRun.id))
    # A separate run supplies a genuinely unrelated record and event.
    archive.write_text(json.dumps(post(99, "Other release")), encoding="utf-8")
    importer.import_file(archive, apply=True)
    with sessions.begin() as session:
        links = select(EventSourceLink).join(NormalizedRecord).join(RawEvent)
        own = session.scalar(links.where(RawEvent.ingestion_run_id == run_id))
        other = session.scalar(links.where(RawEvent.ingestion_run_id != run_id))
        eid, nid = own.canonical_event_id, own.normalized_record_id
        if dependency in ("shared_event", "shared_record"):
            session.add(EventSourceLink(
                canonical_event_id=eid if dependency == "shared_event" else other.canonical_event_id,
                normalized_record_id=nid if dependency == "shared_record" else other.normalized_record_id,
                similarity_score=0.8,
            ))
        elif dependency == "ticket":
            session.add(FactCheckTicket(canonical_event_id=eid, claim_text="Check",
                                        event_timestamp=session.get(CanonicalEvent, eid).first_detected_at))
        elif dependency.startswith("decision"):
            session.add(BindingDecision(
                canonical_event_id=eid if dependency == "decision_event" else None,
                normalized_record_id=nid if dependency == "decision_record" else other.normalized_record_id,
                similarity_score=0.5, decision_type="review", logic_primitive="Score", reasoning="Check",
            ))
        elif dependency == "review":
            session.add(HumanReviewAction(entity_type="canonical_event", entity_id=eid, reviewer_id="reviewer",
                                          role="admin", previous_state="pending", new_state="approved",
                                          action_taken="approve"))
        elif dependency == "outbox":
            session.add(OutboxEvent(aggregate_id=str(eid), aggregate_type="canonical_event",
                                    event_type="UPDATED", payload={}))
        elif dependency in ("mention", "relation"):
            session.add(ExtractedEntity(id="e", name="Example", category="place"))
            session.flush()
            source = {"source_table": "normalized_records", "source_id": str(nid)}
            if dependency == "mention":
                session.add(EntityMention(entity_id="e", mention_text="Example", **source))
            else:
                session.add(ExtractedRelation(source_entity_id="e", target_entity_id="e",
                                              relation_type="related", **source))
        elif dependency == "missing_link":
            session.delete(own)
        elif dependency == "changed_owner":
            own.bound_by = "SemIf-OpenJev"
        else:
            session.get(IngestionRun, run_id).status = "IN_PROGRESS"
    before = snapshot(sessions)
    for apply in (False, True):
        with pytest.raises(ValueError, match="Rollback refused"):
            importer.remove_run(run_id, apply)
        assert snapshot(sessions) == before


def test_rollback_is_atomic_across_batches(sessions, archive, monkeypatch):
    monkeypatch.setattr(importer, "BATCH_SIZE", 1)
    importer.import_file(archive, apply=True)
    with sessions() as session:
        run_id = session.scalar(select(IngestionRun.id))
        engine = session.get_bind()
    before = snapshot(sessions)
    deletes = 0

    @event.listens_for(engine, "before_cursor_execute")
    def fail_second_batch(conn, cursor, statement, parameters, context, executemany):
        nonlocal deletes
        if statement.startswith("DELETE FROM event_source_links"):
            deletes += 1
            if deletes == 2:
                raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        importer.remove_run(run_id, apply=True)
    assert snapshot(sessions) == before


def test_poll_adds_only_new_releases(sessions, archive, monkeypatch):
    importer.import_file(archive, apply=True)
    edited = post(1, "जलसंधारण आढावा (सुधारित)", [222, 257])
    monkeypatch.setattr(importer, "fetch_recent", lambda days: [edited, post(9, "नवीन निर्णय")])
    assert importer.poll_mahasamvad_task() == {"read": 2, "new": 1, "already stored": 1}
    assert importer.poll_mahasamvad_task() == {"read": 2, "new": 0, "already stored": 2}
    assert count(sessions, IngestionRun) == 2
    assert count(sessions, CanonicalEvent) == 3


def test_recent_releases_are_read_page_by_page(monkeypatch):
    pages = {"1": [post(1, "a")], "2": [post(2, "b")]}

    def respond(request):
        assert "after" in request.url.params
        return httpx.Response(200, json=pages[request.url.params["page"]], headers={"X-WP-TotalPages": "2"})

    client = httpx.Client
    monkeypatch.setattr(importer.httpx, "Client", lambda **options: client(transport=httpx.MockTransport(respond), **options))
    assert [item["id"] for item in importer.fetch_recent(7)] == [1, 2]


def test_poll_is_off_until_configured():
    assert "import-new-official-releases" not in celery_app.conf.beat_schedule
    assert celery_app.conf.task_routes["eureka.ingestion.mahasamvad.*"]["queue"] == "quad_ingestion"
