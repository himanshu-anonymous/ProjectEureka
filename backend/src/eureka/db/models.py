"""SQLAlchemy declarative models for Project EUREKA media events datastore."""

from sqlalchemy import Boolean, Column, DateTime, Float, String, Text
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
