"""Per-district media event totals that do not re-read media_events for every request."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from sqlalchemy import case, func, inspect, select, text
from sqlalchemy.orm import Session

from eureka.db.models import MediaEvent, MediaEventTotal

FALLBACK_TIMEOUT_MS = 15_000
FAST_TURNAROUND_MINS = 60.0
PRESS_RELEASE = "Press Release"
FACT_CHECK = "Fact-Check Ticket"
# Production also holds about 7.15M imported headlines under other types ("tv_ocr", "x_regional", ...).
# They are not about Maharashtra, and reading them all takes longer than a request may.
COUNTED_TYPES = (
    PRESS_RELEASE,
    FACT_CHECK,
    "Official Press Release",
    "News Article",
    "News Clipping",
    "Social Media",
    "Social Media Pulse",
    "Citizen Grievance",
)


@dataclass
class DistrictMediaTotals:
    records: int = 0
    releases: int = 0
    fast_releases: int = 0
    crises: int = 0
    resolved_crises: int = 0
    sentiment_sum: float = 0.0
    sentiment_rows: int = 0

    @property
    def average_sentiment(self) -> Optional[float]:
        return self.sentiment_sum / self.sentiment_rows if self.sentiment_rows else None


def _live_totals():
    """Aggregate media_events directly. Used until scripts/backfill_media_totals.py has run."""
    return select(
        func.coalesce(MediaEvent.district, "").label("district"),
        func.coalesce(MediaEvent.event_type, "").label("event_type"),
        func.count().label("records"),
        func.sum(case((MediaEvent.turnaround_time_mins <= FAST_TURNAROUND_MINS, 1), else_=0)).label("fast"),
        func.sum(case((MediaEvent.crisis_resolved.is_(True), 1), else_=0)).label("resolved"),
        func.coalesce(func.sum(MediaEvent.sentiment_score), 0.0).label("sentiment_sum"),
        func.count(MediaEvent.sentiment_score).label("sentiment_rows"),
    ).where(MediaEvent.event_type.in_(COUNTED_TYPES)).group_by(MediaEvent.district, MediaEvent.event_type)


def _totals_ready(session: Session) -> bool:
    if not inspect(session.connection()).has_table(MediaEventTotal.__tablename__):
        return False
    return session.scalar(select(MediaEventTotal.district).limit(1)) is not None


def district_media_totals(
    session: Session, district_names: Optional[Iterable[str]] = None, fold_case: bool = False
) -> Dict[str, DistrictMediaTotals]:
    """Return totals keyed by stored district name, optionally for some districts only."""
    names: Optional[List[str]] = None if district_names is None else list(district_names)
    if _totals_ready(session):
        stmt = select(MediaEventTotal.__table__).where(MediaEventTotal.event_type.in_(COUNTED_TYPES))
        if names is not None:
            stmt = stmt.where(MediaEventTotal.district.in_(names))
    else:
        stmt = _live_totals()
        if names is not None:
            stmt = stmt.where(MediaEvent.district.in_(names))
        if session.get_bind().dialect.name == "postgresql":
            session.execute(text(f"SET LOCAL statement_timeout = {FALLBACK_TIMEOUT_MS}"))

    totals: Dict[str, DistrictMediaTotals] = defaultdict(DistrictMediaTotals)
    for row in session.execute(stmt):
        if not row.district or not row.records:
            continue
        entry = totals[row.district.lower() if fold_case else row.district]
        entry.records += row.records
        entry.sentiment_sum += row.sentiment_sum
        entry.sentiment_rows += row.sentiment_rows
        if row.event_type == PRESS_RELEASE:
            entry.releases += row.records
            entry.fast_releases += row.fast
        elif row.event_type == FACT_CHECK:
            entry.crises += row.records
            entry.resolved_crises += row.resolved
    return dict(totals)
