"""FastAPI router for RBAC-scoped Custom Governance Alerts."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Generator, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eureka.alerts.rules_engine import DEFAULT_ALERT_RULES, evaluate_alert_rules
from eureka.api.auth import (
    TokenData,
    enforce_district_scope,
    require_roles,
    resolve_division_district_codes,
)
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.models.enums import UserRole
from eureka.models.orm import AlertRead, StoredAlert

router = APIRouter(prefix="/api/v1/alerts", tags=["Governance Alerts"])


def get_db() -> Generator[Session, None, None]:
    """Yield a transactional sync DB session (overridable in tests)."""
    with sync_db_context() as session:
        yield session


class AlertEvaluateRequest(BaseModel):
    """On-demand alert evaluation parameters."""

    district_code: Optional[str] = Field(default=None, max_length=16)
    lookback_hours: Optional[int] = Field(default=None, ge=1, le=168)
    negative_ratio_threshold: Optional[float] = Field(default=None, ge=0.1, le=1.0)
    min_events: Optional[int] = Field(default=None, ge=1, le=50)
    sla_warning_minutes: Optional[int] = Field(default=None, ge=10, le=90)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


def _resolve_scoped_districts(user: TokenData, requested_district: Optional[str]) -> List[str]:
    if requested_district:
        return [enforce_district_scope(user, requested_district)]
    if user.role == UserRole.DG_STATE_ADMIN:
        return [d[0] for d in DISTRICTS]
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        if not user.district_code:
            raise HTTPException(status_code=403, detail="District-scoped role is missing its district claim.")
        return [enforce_district_scope(user, user.district_code)]
    codes = resolve_division_district_codes(user.division)
    if not codes:
        raise HTTPException(status_code=403, detail="Division-scoped role is missing a valid division claim.")
    return codes


def _min_stories(user: TokenData, requested: Optional[int]) -> Optional[int]:
    """Only the state administrator may ask for a share over fewer stories than the approved minimum."""
    if requested is None or user.role == UserRole.DG_STATE_ADMIN:
        return requested
    return max(requested, get_settings().ALERT_MIN_STORIES)


def _paginate_alerts(evaluation: Dict[str, Any], *, page: int, page_size: int) -> Dict[str, Any]:
    alerts = evaluation["alerts"]
    total = len(alerts)
    start = (page - 1) * page_size
    end = start + page_size
    return {
        "evaluated_at": evaluation["evaluated_at"],
        "lookback_hours": evaluation["lookback_hours"],
        "thresholds": evaluation["thresholds"],
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_next": end < total,
        "critical_count": evaluation["critical_count"],
        "high_count": evaluation["high_count"],
        "items": alerts[start:end],
    }


@router.get("/rules")
def list_alert_rules(
    user: TokenData = Depends(
        require_roles(
            [
                UserRole.DG_STATE_ADMIN,
                UserRole.DIVISION_HEAD,
                UserRole.DISTRICT_COLLECTOR,
                UserRole.DIO_DESK,
            ]
        )
    ),
) -> Dict[str, Any]:
    """Return active alert rule definitions and current thresholds."""
    settings = get_settings()
    return {
        "rules": DEFAULT_ALERT_RULES,
        "thresholds": {
            "negative_ratio_threshold": settings.ALERT_NEGATIVE_RATIO_THRESHOLD,
            "lookback_hours": settings.ALERT_LOOKBACK_HOURS,
            "sla_warning_minutes": settings.ALERT_SLA_WARNING_MINUTES,
            "sla_deadline_minutes": 90,
        },
        "role": user.role.value,
    }


@router.get("/active")
def get_active_alerts(
    district_code: Optional[str] = Query(default=None),
    lookback_hours: Optional[int] = Query(default=None, ge=1, le=168),
    min_events: Optional[int] = Query(default=None, ge=1, le=50),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: TokenData = Depends(
        require_roles(
            [
                UserRole.DG_STATE_ADMIN,
                UserRole.DIVISION_HEAD,
                UserRole.DISTRICT_COLLECTOR,
                UserRole.DIO_DESK,
            ]
        )
    ),
) -> Dict[str, Any]:
    """Return active district-scoped alerts in a paginated mobile-friendly envelope."""
    scoped_districts = _resolve_scoped_districts(user, district_code)
    evaluation = evaluate_alert_rules(
        db,
        district_codes=scoped_districts,
        lookback_hours=lookback_hours,
        min_events=_min_stories(user, min_events),
    )
    return _paginate_alerts(evaluation, page=page, page_size=page_size)


@router.post("/evaluate")
def trigger_alert_evaluation(
    payload: AlertEvaluateRequest,
    db: Session = Depends(get_db),
    user: TokenData = Depends(
        require_roles([UserRole.DG_STATE_ADMIN, UserRole.DIVISION_HEAD])
    ),
) -> Dict[str, Any]:
    """On-demand director/admin evaluation of governance alert rules."""
    scoped_districts = _resolve_scoped_districts(user, payload.district_code)
    evaluation = evaluate_alert_rules(
        db,
        district_codes=scoped_districts,
        lookback_hours=payload.lookback_hours,
        negative_ratio_threshold=payload.negative_ratio_threshold,
        min_events=_min_stories(user, payload.min_events),
        sla_warning_minutes=payload.sla_warning_minutes,
    )
    return _paginate_alerts(evaluation, page=payload.page, page_size=payload.page_size)


_officer = require_roles(
    [UserRole.DG_STATE_ADMIN, UserRole.DIVISION_HEAD, UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK]
)


def _in_area(user: TokenData) -> List[Any]:
    """Conditions limiting stored alerts to the officer's area. Alerts without a district are for the state only."""
    if user.role == UserRole.DG_STATE_ADMIN:
        return []
    return [StoredAlert.district_code.in_(_resolve_scoped_districts(user, None))]


def _unread(user: TokenData) -> Any:
    return ~select(AlertRead.alert_id).where(
        AlertRead.alert_id == StoredAlert.id, AlertRead.username == user.username
    ).exists()


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _mark_read(db: Session, alert_id: uuid.UUID, username: str) -> None:
    if db.get(AlertRead, (alert_id, username)):
        return
    try:
        with db.begin_nested():
            db.add(AlertRead(alert_id=alert_id, username=username))
    except IntegrityError:
        pass  # A second click got there first.


@router.get("/inbox")
def get_alert_inbox(
    status: Literal["open", "all"] = Query(default="open"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: TokenData = Depends(_officer),
) -> Dict[str, Any]:
    """Stored alerts in the officer's area, unread first."""
    if not get_settings().ALERT_STORE_ENABLED:
        return {"enabled": False, "unread": 0, "alerts": []}
    where = _in_area(user)
    if status == "open":
        where.append(StoredAlert.closed_at.is_(None))
    unread = _unread(user)
    rows = db.execute(
        select(StoredAlert, unread.label("unread"))
        .where(*where)
        .order_by(unread.desc(), StoredAlert.first_seen_at.desc(), StoredAlert.id)
        .limit(limit)
    ).all()
    return {
        "enabled": True,
        "unread": db.scalar(select(func.count(StoredAlert.id)).where(*where, unread)),
        "alerts": [
            {
                "id": str(alert.id), "rule_id": alert.rule_id, "severity": alert.severity,
                "district_code": alert.district_code, "department_code": alert.department_code, "details": alert.details,
                "first_seen_at": _iso(alert.first_seen_at), "last_seen_at": _iso(alert.last_seen_at),
                "closed_at": _iso(alert.closed_at), "read": not is_unread,
            }
            for alert, is_unread in rows
        ],
    }


@router.post("/inbox/read-all")
def mark_all_alerts_read(db: Session = Depends(get_db), user: TokenData = Depends(_officer)) -> Dict[str, Any]:
    ids = db.scalars(select(StoredAlert.id).where(*_in_area(user), _unread(user))).all()
    for alert_id in ids:
        _mark_read(db, alert_id, user.username)
    db.commit()
    return {"marked": len(ids)}


@router.post("/inbox/{alert_id}/read")
def mark_alert_read(alert_id: str, db: Session = Depends(get_db), user: TokenData = Depends(_officer)) -> Dict[str, Any]:
    try:
        exact_id = uuid.UUID(alert_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Alert not found.") from None
    if db.scalar(select(StoredAlert.id).where(StoredAlert.id == exact_id, *_in_area(user))) is None:
        raise HTTPException(status_code=404, detail="Alert not found.")
    _mark_read(db, exact_id, user.username)
    db.commit()
    return {"id": alert_id, "read": True}
