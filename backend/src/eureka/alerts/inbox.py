"""Keeps one row per continuing problem for the Notifications page."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eureka.models.orm import AlertRead, StoredAlert

# A negative share must stay away this long before its alert closes, so a figure near the threshold does not flap.
CLOSE_AFTER = timedelta(minutes=30)


def _details(alert: Dict[str, Any]) -> Dict[str, Any]:
    """Numbers only. The screen and the email write the words, so no story text is stored."""
    if alert["rule_id"] == "negative_sentiment_spike":
        return {"negative": alert["negative_count"], "total": alert["event_count"], "share": alert["metric_value"]}
    return {"ticket_id": alert["related_ids"][0], "minutes_open": int(alert["metric_value"])}


def _mark_critical(alert: Dict[str, Any], details: Dict[str, Any], since: Any, now: datetime) -> Dict[str, Any]:
    """Keep the moment the alert first turned critical."""
    since = since or (now.isoformat() if alert["severity"] == "critical" else None)
    return {**details, "critical_since": since} if since else details


def store_alerts(session: Session, alerts: List[Dict[str, Any]], now: datetime) -> None:
    """Record one successful evaluation: update what continues, add what is new, close what has ended."""
    open_rows = {
        row.alert_key: row
        for row in session.scalars(select(StoredAlert).where(StoredAlert.closed_at.is_(None)).with_for_update())
    }
    for alert in alerts:
        row = open_rows.pop(alert["alert_id"], None)
        if row is None:
            try:
                with session.begin_nested():
                    session.add(StoredAlert(
                        alert_key=alert["alert_id"], rule_id=alert["rule_id"], severity=alert["severity"],
                        district_code=alert["district_code"], details=_mark_critical(alert, _details(alert), None, now),
                        first_seen_at=now, last_seen_at=now,
                    ))
            except IntegrityError:
                pass  # Another worker opened it first.
            continue
        since = row.details.get("critical_since")
        if alert["severity"] == "critical" and not since:
            session.execute(delete(AlertRead).where(AlertRead.alert_id == row.id))  # Worse now: unread again.
        row.severity, row.last_seen_at = alert["severity"], now
        row.details = _mark_critical(alert, _details(alert), since, now)

    for row in open_rows.values():
        seen = row.last_seen_at if row.last_seen_at.tzinfo else row.last_seen_at.replace(tzinfo=timezone.utc)
        # A rumour only drops out once its ticket is answered, so there is nothing to wait for.
        if row.rule_id == "rumor_sla_breach_risk" or now - seen >= CLOSE_AFTER:
            row.closed_at = now
