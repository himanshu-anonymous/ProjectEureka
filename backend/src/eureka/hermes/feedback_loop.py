"""Post-Rebuttal Sentiment Feedback Loop Evaluator for Project EUREKA Hermes.

Measures 24h and 72h district sentiment deltas before vs. after FactCheckTicket
rebuttal sign-off (`refuted_at`) using `canonical_events`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.core.reference_data import DISTRICTS, validate_district_code
from eureka.models.orm import CanonicalEvent, FactCheckTicket

_DISTRICT_NAME_BY_CODE = {code: name_en for code, _div, name_en, _name_mr, _former in DISTRICTS}
_IMPROVED_DELTA = 0.08
_DETERIORATED_DELTA = -0.08


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _polarity_value(event: CanonicalEvent) -> Optional[float]:
    if event.sentiment_score is not None:
        return float(event.sentiment_score)
    label = str(event.sentiment_label or "").strip().lower()
    if label == "positive":
        return 0.75
    if label == "negative":
        return -0.75
    if label == "neutral":
        return 0.0
    return None


def _classify_delta(delta: Optional[float]) -> str:
    if delta is None:
        return "insufficient_data"
    if delta >= _IMPROVED_DELTA:
        return "improved"
    if delta <= _DETERIORATED_DELTA:
        return "deteriorated"
    return "stable"


def _compute_window_delta(
    district_events: List[tuple[datetime, float]],
    *,
    anchor: datetime,
    hours: int,
) -> Dict[str, Any]:
    window = timedelta(hours=hours)
    pre_scores = [
        score
        for ts, score in district_events
        if (anchor - window) <= ts < anchor
    ]
    post_scores = [
        score
        for ts, score in district_events
        if anchor < ts <= (anchor + window)
    ]

    before_avg = round(sum(pre_scores) / len(pre_scores), 4) if pre_scores else None
    after_avg = round(sum(post_scores) / len(post_scores), 4) if post_scores else None
    delta = (
        round(after_avg - before_avg, 4)
        if before_avg is not None and after_avg is not None
        else None
    )

    return {
        "window_hours": hours,
        "before_count": len(pre_scores),
        "after_count": len(post_scores),
        "before_avg_polarity": before_avg,
        "after_avg_polarity": after_avg,
        "sentiment_delta": delta,
        "effectiveness_status": _classify_delta(delta),
    }


def compute_rebuttal_feedback_loop(
    session: Session,
    *,
    district_codes: Optional[Sequence[str]] = None,
    page: int = 1,
    page_size: int = 20,
) -> Dict[str, Any]:
    """Compute 24h and 72h post-rebuttal district sentiment deltas for refuted tickets."""
    allowed_set = (
        {validate_district_code(c) for c in district_codes}
        if district_codes is not None
        else None
    )

    ticket_rows = session.execute(
        select(FactCheckTicket, CanonicalEvent)
        .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
        .where(FactCheckTicket.refuted_at.is_not(None))
        .order_by(FactCheckTicket.refuted_at.desc())
    ).all()

    scoped_tickets: List[tuple[FactCheckTicket, str, datetime]] = []
    relevant_districts: set[str] = set()
    min_anchor: Optional[datetime] = None
    max_anchor: Optional[datetime] = None

    for ticket, event in ticket_rows:
        refuted_at = _ensure_utc(ticket.refuted_at)
        if refuted_at is None or not event.district_code:
            continue
        try:
            code = validate_district_code(event.district_code)
        except Exception:
            continue
        if allowed_set is not None and code not in allowed_set:
            continue
        scoped_tickets.append((ticket, code, refuted_at))
        relevant_districts.add(code)
        min_anchor = refuted_at if min_anchor is None or refuted_at < min_anchor else min_anchor
        max_anchor = refuted_at if max_anchor is None or refuted_at > max_anchor else max_anchor

    events_by_district: Dict[str, List[tuple[datetime, float]]] = {code: [] for code in relevant_districts}
    if relevant_districts and min_anchor is not None and max_anchor is not None:
        window_rows = session.execute(
            select(CanonicalEvent).where(
                CanonicalEvent.district_code.in_(relevant_districts),
                CanonicalEvent.first_detected_at >= (min_anchor - timedelta(hours=72)),
                CanonicalEvent.first_detected_at <= (max_anchor + timedelta(hours=72)),
            )
        ).scalars().all()
        for ev in window_rows:
            ts = _ensure_utc(ev.first_detected_at)
            pol = _polarity_value(ev)
            if ts is None or pol is None or not ev.district_code:
                continue
            try:
                code = validate_district_code(ev.district_code)
            except Exception:
                continue
            events_by_district.setdefault(code, []).append((ts, pol))

    total = len(scoped_tickets)
    start = (page - 1) * page_size
    end = start + page_size

    all_evaluations: List[Dict[str, Any]] = []
    status_counts = {"improved": 0, "stable": 0, "deteriorated": 0, "insufficient_data": 0}

    for ticket, code, refuted_at in scoped_tickets:
        district_events = events_by_district.get(code, [])
        delta_24h = _compute_window_delta(district_events, anchor=refuted_at, hours=24)
        delta_72h = _compute_window_delta(district_events, anchor=refuted_at, hours=72)
        overall_status = (
            delta_72h["effectiveness_status"]
            if delta_72h["effectiveness_status"] != "insufficient_data"
            else delta_24h["effectiveness_status"]
        )
        status_counts[overall_status] = status_counts.get(overall_status, 0) + 1
        all_evaluations.append(
            {
                "ticket_id": str(ticket.id),
                "district_code": code,
                "district_name": _DISTRICT_NAME_BY_CODE.get(code, code),
                "refuted_at": refuted_at.isoformat(),
                "refuted_within_sla_90m": bool(ticket.refuted_within_sla_90m),
                "effectiveness_status": overall_status,
                "window_24h": delta_24h,
                "window_72h": delta_72h,
            }
        )

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_next": end < total,
        "summary": status_counts,
        "items": all_evaluations[start:end],
    }
