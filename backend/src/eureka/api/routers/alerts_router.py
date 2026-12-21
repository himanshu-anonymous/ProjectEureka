"""FastAPI router for RBAC-scoped Custom Governance Alerts."""

from __future__ import annotations

from typing import Any, Dict, Generator, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from eureka.alerts.rules_engine import DEFAULT_ALERT_RULES, evaluate_alert_rules
from eureka.api.auth import TokenData, enforce_district_scope, require_roles
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS, DIVISIONS
from eureka.models.enums import UserRole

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
    min_events: int = Field(default=2, ge=1, le=50)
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
    div_key = (user.division or "").strip().casefold()
    division_code = next(
        (item[0] for item in DIVISIONS if item[0].casefold() == div_key or item[1].casefold() == div_key),
        None,
    )
    if not division_code:
        raise HTTPException(status_code=403, detail="Division-scoped role is missing a valid division claim.")
    return [d[0] for d in DISTRICTS if d[1] == division_code]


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
    min_events: int = Query(default=2, ge=1, le=50),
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
        min_events=min_events,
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
        min_events=payload.min_events,
        sla_warning_minutes=payload.sla_warning_minutes,
    )
    return _paginate_alerts(evaluation, page=payload.page, page_size=payload.page_size)
