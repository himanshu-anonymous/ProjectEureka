"""SQLAlchemy declarative models for Project EUREKA media events datastore."""

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Float, String, Text
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class MediaEvent(Base):
    __tablename__ = "media_events"

    record_id = Column(String(255), primary_key=True, index=True)
    district = Column(String(100), index=True)
    event_type = Column(String(100), index=True)
    english_content = Column(Text, nullable=True)
    event_timestamp = Column(DateTime(timezone=True))
    turnaround_time_mins = Column(Float)
    sentiment_score = Column(Float)
    crisis_resolved = Column(Boolean)


class MediaEventTotal(Base):
    """Running totals of media_events, maintained by triggers. Empty until the backfill script runs."""

    __tablename__ = "media_event_totals"

    district = Column(String(100), primary_key=True)
    event_type = Column(String(100), primary_key=True)
    records = Column(BigInteger, nullable=False)
    fast = Column(BigInteger, nullable=False)
    resolved = Column(BigInteger, nullable=False)
    sentiment_sum = Column(Float, nullable=False)
    sentiment_rows = Column(BigInteger, nullable=False)
