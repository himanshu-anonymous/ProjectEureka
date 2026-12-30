"""Custom Alert Rules Engine evaluating rolling CanonicalEvent and FactCheckTicket windows.

Strictly queries bounded windows on `canonical_events` and `fact_check_tickets`
and never scans `media_events`.
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from eureka.alerts.inbox import store_alerts
from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import CODE_OF_PLACE, DISTRICTS, validate_district_code
from eureka.models.enums import CanonicalEventStatus, VerificationStatus
from eureka.models.orm import DEMO_ORIGIN, CanonicalEvent, FactCheckTicket

logger = logging.getLogger(__name__)

_DISTRICT_NAME_BY_CODE = {code: name_en for code, _div, name_en, _name_mr, _former in DISTRICTS}
_ACTIVE_TICKET_STATUSES = {"OPEN", "IN_PROGRESS", "open", "in_progress", "pending_review"}
_SLA_DEADLINE_MINUTES = 90

DEFAULT_ALERT_RULES = [
    {
        "rule_id": "negative_sentiment_spike",
        "name": "District Negative Sentiment Spike",
        "description": "Triggers when rolling negative event ratio or polarity drop exceeds policy threshold.",
        "metric": "negative_ratio",
    },
    {
        "rule_id": "rumor_sla_breach_risk",
        "name": "Crisis 90-Minute SLA Breach Risk",
        "description": "Triggers when open rumor tickets approach or breach the 90-minute Collector SLA.",
        "metric": "ticket_age_minutes",
    },
]


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _alert_id(rule_id: str, scope_key: str) -> str:
    digest = hashlib.sha256(f"{rule_id}:{scope_key}".encode("utf-8")).hexdigest()[:12].upper()
    return f"ALT-{digest}"


def _evaluate_sentiment_spikes(
    session: Session,
    *,
    cutoff: datetime,
    now: datetime,
    allowed_set: Optional[set[str]],
    negative_ratio_threshold: float,
    min_events: int,
) -> List[Dict[str, Any]]:
    # The copilot tools import this module, so theirs is imported on use.
    from eureka.copilot.news import MIN_TONE_STRENGTH, MUMBAI_DATELINE, _NAMES_MUMBAI, _collected

    # The same stories the screens count: collected news, verified or still waiting for review.
    rows = session.execute(
        _collected()
        .where(
            CanonicalEvent.first_detected_at >= cutoff,
            or_(
                (CanonicalEvent.verification_status == VerificationStatus.VERIFIED.value)
                & (CanonicalEvent.status == CanonicalEventStatus.APPROVED.value),
                (CanonicalEvent.verification_status == VerificationStatus.UNVERIFIED.value)
                & (CanonicalEvent.status == CanonicalEventStatus.PENDING_REVIEW.value),
            ),
        )
        .order_by(CanonicalEvent.first_detected_at.desc(), CanonicalEvent.id)
    ).all()

    grouped: Dict[str, Dict[str, CanonicalEvent]] = defaultdict(dict)
    for event, metadata in rows:
        code = CODE_OF_PLACE.get(event.district_code)
        if not code or not event.sentiment_label or (allowed_set is not None and code not in allowed_set):
            continue
        if code == "MH-01" and metadata.get("outlet") == MUMBAI_DATELINE and not _NAMES_MUMBAI.search(event.title):
            continue
        # Outlets repeat a headline under several addresses.
        grouped[code].setdefault(event.title.strip(), event)

    alerts: List[Dict[str, Any]] = []
    for code, by_title in sorted(grouped.items()):
        events = list(by_title.values())
        total = len(events)
        if total < max(1, min_events):
            continue
        neg_events = [
            ev
            for ev in events
            if ev.sentiment_label.lower() == "negative" and abs(ev.sentiment_score or 0.0) >= MIN_TONE_STRENGTH
        ]
        neg_ratio = len(neg_events) / total
        scored = [float(ev.sentiment_score) for ev in events if ev.sentiment_score is not None]
        avg_polarity = round(sum(scored) / len(scored), 4) if scored else 0.0

        if neg_ratio >= negative_ratio_threshold:
            severity = "critical" if neg_ratio >= min(0.85, negative_ratio_threshold + 0.15) else "high"
            district_name = _DISTRICT_NAME_BY_CODE.get(code, code)
            alerts.append(
                {
                    "alert_id": _alert_id("negative_sentiment_spike", code),
                    "rule_id": "negative_sentiment_spike",
                    "severity": severity,
                    "district_code": code,
                    "district_name": district_name,
                    "title": f"{district_name}: Negative sentiment spike ({round(neg_ratio * 100, 1)}%)",
                    "metric_value": round(neg_ratio, 4),
                    "threshold": negative_ratio_threshold,
                    "avg_polarity": avg_polarity,
                    "event_count": total,
                    "negative_count": len(neg_events),
                    "triggered_at": now.isoformat(),
                    # Unverified stories are named only to the state administrator, so no reader gets their ids here.
                    "related_ids": [
                        str(ev.id) for ev in neg_events if ev.verification_status == VerificationStatus.VERIFIED.value
                    ][:10],
                }
            )
    return alerts


def _evaluate_sla_breach_risks(
    session: Session,
    *,
    now: datetime,
    allowed_set: Optional[set[str]],
    sla_warning_minutes: int,
) -> List[Dict[str, Any]]:
    rows = session.execute(
        select(FactCheckTicket, CanonicalEvent)
        .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
        .where(FactCheckTicket.is_rumor.is_(True), FactCheckTicket.origin.is_distinct_from(DEMO_ORIGIN))
    ).all()

    alerts: List[Dict[str, Any]] = []
    for ticket, event in rows:
        status_str = str(getattr(ticket.status, "value", ticket.status))
        if status_str not in _ACTIVE_TICKET_STATUSES or ticket.refuted_at is not None:
            continue
        raw_code = event.district_code
        if not raw_code:
            continue
        try:
            code = validate_district_code(raw_code)
        except Exception:
            continue
        if allowed_set is not None and code not in allowed_set:
            continue

        event_ts = _ensure_utc(ticket.event_timestamp)
        if event_ts is None:
            continue
        age_minutes = max(0.0, (now - event_ts).total_seconds() / 60.0)
        if age_minutes < float(sla_warning_minutes):
            continue

        breached = age_minutes >= float(_SLA_DEADLINE_MINUTES)
        severity = "critical" if breached else "high"
        district_name = _DISTRICT_NAME_BY_CODE.get(code, code)
        alerts.append(
            {
                "alert_id": _alert_id("rumor_sla_breach_risk", f"{code}:{ticket.id}"),
                "rule_id": "rumor_sla_breach_risk",
                "severity": severity,
                "district_code": code,
                "district_name": district_name,
                "title": (
                    f"{district_name}: 90m SLA BREACHED ({round(age_minutes, 1)}m open)"
                    if breached
                    else f"{district_name}: 90m SLA risk ({round(age_minutes, 1)}m open)"
                ),
                "metric_value": round(age_minutes, 2),
                "threshold": sla_warning_minutes,
                "sla_breached": breached,
                "triggered_at": now.isoformat(),
                "related_ids": [str(ticket.id)],
            }
        )
    return alerts


def evaluate_alert_rules(
    session: Session,
    *,
    district_codes: Optional[Sequence[str]] = None,
    lookback_hours: Optional[int] = None,
    negative_ratio_threshold: Optional[float] = None,
    min_events: Optional[int] = None,
    sla_warning_minutes: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Evaluate sentiment-spike and SLA-breach rules without touching media_events."""
    settings = get_settings()
    eval_now = _ensure_utc(now) or datetime.now(timezone.utc)
    hours = int(lookback_hours if lookback_hours is not None else settings.ALERT_LOOKBACK_HOURS)
    neg_thresh = float(
        negative_ratio_threshold
        if negative_ratio_threshold is not None
        else settings.ALERT_NEGATIVE_RATIO_THRESHOLD
    )
    sla_warn = int(sla_warning_minutes if sla_warning_minutes is not None else settings.ALERT_SLA_WARNING_MINUTES)
    cutoff = eval_now - timedelta(hours=max(1, hours))
    min_events = settings.ALERT_MIN_STORIES if min_events is None else min_events

    allowed_set = (
        {validate_district_code(c) for c in district_codes}
        if district_codes is not None
        else None
    )

    spike_alerts = _evaluate_sentiment_spikes(
        session,
        cutoff=cutoff,
        now=eval_now,
        allowed_set=allowed_set,
        negative_ratio_threshold=neg_thresh,
        min_events=min_events,
    )
    sla_alerts = _evaluate_sla_breach_risks(
        session,
        now=eval_now,
        allowed_set=allowed_set,
        sla_warning_minutes=sla_warn,
    )

    severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    all_alerts = sorted(
        spike_alerts + sla_alerts,
        key=lambda item: (severity_rank.get(item["severity"], 9), item["district_code"], item["rule_id"]),
    )

    return {
        "evaluated_at": eval_now.isoformat(),
        "lookback_hours": hours,
        "thresholds": {
            "negative_ratio_threshold": neg_thresh,
            "min_events": min_events,
            "sla_warning_minutes": sla_warn,
            "sla_deadline_minutes": _SLA_DEADLINE_MINUTES,
        },
        "total_alerts": len(all_alerts),
        "critical_count": sum(1 for item in all_alerts if item["severity"] == "critical"),
        "high_count": sum(1 for item in all_alerts if item["severity"] == "high"),
        "alerts": all_alerts,
    }


@celery_app.task(
    bind=True,
    name="eureka.alerts.rules_engine.evaluate_alert_rules_task",
    max_retries=2,
    default_retry_delay=15,
)
def evaluate_alert_rules_task(
    self,
    lookback_hours: Optional[int] = None,
    negative_ratio_threshold: Optional[float] = None,
    sla_warning_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """Scheduled alert evaluation; keeps the results for the Notifications page when storing is on."""
    with sync_db_context() as session:
        summary = evaluate_alert_rules(
            session,
            lookback_hours=lookback_hours,
            negative_ratio_threshold=negative_ratio_threshold,
            sla_warning_minutes=sla_warning_minutes,
        )
        # Only reached when the evaluation succeeded, so a failure never closes an alert.
        if get_settings().ALERT_STORE_ENABLED:
            store_alerts(session, summary["alerts"], datetime.fromisoformat(summary["evaluated_at"]))
    if summary["total_alerts"] > 0:
        logger.warning(
            "Governance alert evaluation triggered %d alerts (%d critical)",
            summary["total_alerts"],
            summary["critical_count"],
        )
    return summary
