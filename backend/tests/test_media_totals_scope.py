from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eureka.db.models import MediaEvent, MediaEventTotal
from eureka.scoring.media_totals import district_media_totals


def test_imported_headlines_are_not_counted():
    engine = create_engine("sqlite://")
    MediaEvent.__table__.create(engine)
    MediaEventTotal.__table__.create(engine)
    with Session(engine) as session:
        session.add_all([
            MediaEvent(record_id="LAKE-1", district="MH-02", event_type="tv_ocr", sentiment_score=0.9),
            MediaEvent(record_id="a", district="Pune", event_type="News Article", sentiment_score=0.5),
        ])
        session.flush()
        assert {name: entry.records for name, entry in district_media_totals(session).items()} == {"Pune": 1}

        session.add_all([
            MediaEventTotal(district=district, event_type=kind, records=3, fast=0, resolved=0, sentiment_sum=0, sentiment_rows=0)
            for district, kind in [("MH-02", "tv_ocr"), ("Pune", "News Article")]
        ])
        session.flush()
        assert {name: entry.records for name, entry in district_media_totals(session).items()} == {"Pune": 3}
