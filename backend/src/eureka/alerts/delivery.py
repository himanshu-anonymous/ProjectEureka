"""Emails new critical alerts to approved recipients."""

from __future__ import annotations

import json
import logging
import re
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.models.orm import AlertDelivery, StoredAlert

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
# How long after the first try each retry is due, so a server outage does not use them all in a few minutes.
RETRY_AFTER = {1: timedelta(minutes=5), 2: timedelta(minutes=35)}
MAX_AGE = timedelta(hours=24)
SEEN_WITHIN = timedelta(minutes=15)
TIMEOUT_SECONDS = 20
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")
_NAMES = {code: (name_en, name_mr) for code, _division, name_en, name_mr, _former in DISTRICTS}


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _recipients(raw: str) -> List[Tuple[str, Optional[Set[str]]]]:
    """Approved addresses with their districts; None means the whole state."""
    try:
        entries = json.loads(raw)
    except ValueError:
        entries = None
    if not isinstance(entries, list):
        logger.warning("ALERT_EMAIL_RECIPIENTS_JSON is not a JSON list.")
        return []
    found: Dict[str, Optional[Set[str]]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        address = str(entry.get("email") or "").strip().lower()
        if len(address) > 255 or not _ADDRESS.fullmatch(address):
            continue
        districts = None
        if "districts" in entry:
            # An empty or mistyped list must not widen to the whole state.
            listed = entry["districts"] if isinstance(entry["districts"], list) else []
            districts = {code for code in listed if code in _NAMES}
            if not districts:
                continue
        if address in found:
            districts = None if districts is None or found[address] is None else districts | found[address]
        found[address] = districts
    return list(found.items())


def _is_due(alert: StoredAlert, now: datetime) -> bool:
    """Critical for under a day, and not a rumour that had already waited longer than that."""
    since = alert.details.get("critical_since")
    since = datetime.fromisoformat(since) if since else alert.first_seen_at
    return now - _aware(since) <= MAX_AGE and alert.details.get("minutes_open", 0) <= MAX_AGE.total_seconds() / 60


def _lines(alert: StoredAlert) -> str:
    name_en, name_mr = _NAMES.get(alert.district_code, ("Maharashtra", "महाराष्ट्र"))
    details = alert.details
    if alert.rule_id == "negative_sentiment_spike":
        english = (
            f"{details['negative']} of {details['total']} recent news stories with a tone are negative. "
            "The count includes unverified news."
        )
        marathi = (
            f"अलीकडील भावनानिश्चिती झालेल्या {details['total']} पैकी {details['negative']} बातम्या नकारात्मक आहेत. "
            "या संख्येत पडताळणी न झालेल्या बातम्यांचाही समावेश आहे."
        )
    else:
        english = f"A rumour report has been open for {details['minutes_open']} minutes without an answer."
        marathi = f"अफवेची एक नोंद {details['minutes_open']} मिनिटांपासून उत्तराविना आहे."
    return f"{name_en}: {english}\n{name_mr}: {marathi}\n"


def _message(alerts: List[StoredAlert], sender: str, recipient: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = f"Critical alerts: {len(alerts)} / अतिगंभीर सूचना: {len(alerts)}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content("\n".join(map(_lines, alerts)) + "\nSee the Notifications page for details.\n")
    return message


def _claim(session: Session, alert: StoredAlert, recipient: str, now: datetime) -> Optional[AlertDelivery]:
    """Mark the row before sending, so neither a crash nor a second worker can send it again."""
    where = (AlertDelivery.alert_id == alert.id, AlertDelivery.channel == "email", AlertDelivery.recipient == recipient)
    row = session.scalar(select(AlertDelivery).where(*where))
    if row is None:
        row = AlertDelivery(alert_id=alert.id, channel="email", recipient=recipient, status="sending", attempts=1)
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return None
        return row
    if (
        row.status not in ("pending", "failed")
        or row.attempts >= MAX_ATTEMPTS
        or now - _aware(row.created_at) < RETRY_AFTER.get(row.attempts, timedelta())
    ):
        return None
    claimed = session.execute(
        update(AlertDelivery)
        .where(*where, AlertDelivery.status.in_(("pending", "failed")), AlertDelivery.attempts == row.attempts)
        .values(status="sending", attempts=AlertDelivery.attempts + 1)
    )
    session.commit()
    return row if claimed.rowcount else None


def _deliver(settings: Any, message: EmailMessage) -> Tuple[str, Optional[str]]:
    """The delivery status and the error type. SMTP errors quote addresses, so only the type is kept."""
    server = None
    sending = False
    try:
        server = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=TIMEOUT_SECONDS)
        server.starttls(context=ssl.create_default_context())
        if settings.SMTP_USERNAME:
            server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        sending = True
        server.send_message(message)
    except Exception as exc:
        # A dropped line or timeout may follow an accepted message, so that one is never sent again.
        lost = isinstance(exc, smtplib.SMTPServerDisconnected) or (
            isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException)
        )
        return ("unknown" if sending and lost else "failed"), type(exc).__name__
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                server.close()
    return "sent", None


@celery_app.task(name="eureka.alerts.delivery.send_alert_emails_task")
def send_alert_emails_task() -> Dict[str, Any]:
    settings = get_settings()
    if not (settings.ALERT_EMAIL_ENABLED and settings.ALERT_STORE_ENABLED):
        return {"status": "disabled"}
    recipients = _recipients(settings.ALERT_EMAIL_RECIPIENTS_JSON)
    if not (settings.SMTP_HOST and _ADDRESS.search(settings.SMTP_FROM) and recipients):
        return {"status": "not_configured"}

    sent = failed = 0
    now = datetime.now(timezone.utc)
    with sync_db_context() as session:
        alerts = session.scalars(
            select(StoredAlert).where(
                StoredAlert.severity == "critical",
                StoredAlert.closed_at.is_(None),
                StoredAlert.last_seen_at >= now - SEEN_WITHIN,
            ).order_by(StoredAlert.first_seen_at)
        ).all()
        # Detached, so that the commits below do not reload them.
        session.expunge_all()
        due = [alert for alert in alerts if _is_due(alert, now)]
        for address, districts in recipients:
            claimed = [
                (alert, row)
                for alert in due
                if districts is None or alert.district_code in districts
                if (row := _claim(session, alert, address, now)) is not None
            ]
            if not claimed:
                continue
            status, error = _deliver(settings, _message([alert for alert, _ in claimed], settings.SMTP_FROM, address))
            for _, row in claimed:
                row.status, row.last_error = status, error
                row.sent_at = datetime.now(timezone.utc) if status == "sent" else None
            session.commit()
            if status == "sent":
                sent += 1
            else:
                failed += 1
                logger.warning("Alert email %s: %s", status, error)
    return {"status": "done", "sent": sent, "failed": failed}
