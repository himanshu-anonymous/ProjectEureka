"""FastAPI router for the district performance report."""

import logging
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from eureka.api.auth import (
    TokenData,
    enforce_district_scope,
    require_roles,
    resolve_division_district_codes,
)
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICT_ALIASES, DISTRICTS
from eureka.db.models import MediaEvent
from eureka.models.enums import UserRole

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/reports", tags=["System Reports"])

REPORT_STATEMENT_TIMEOUT_MS = 15_000


def _allowed_district_codes(user: TokenData) -> Optional[Set[str]]:
    """Return the district codes the user may read, or None for statewide access."""
    if user.role == UserRole.DG_STATE_ADMIN:
        return None
    if user.role == UserRole.DIVISION_HEAD:
        codes = set(resolve_division_district_codes(user.division))
        if not codes:
            raise HTTPException(status_code=403, detail="Division-scoped role has no valid division claim.")
        return codes
    return {enforce_district_scope(user, user.district_code or "")}


def _stored_district_names(codes: Set[str]) -> List[str]:
    names = {d[2] for d in DISTRICTS if d[0] in codes}
    names.update(alias for alias, code, lang, _ in DISTRICT_ALIASES if code in codes and lang == "en")
    return sorted(names)


def _district_totals(session, codes: Optional[Set[str]]) -> List[Any]:
    is_release = MediaEvent.event_type == "Press Release"
    is_crisis = MediaEvent.event_type == "Fact-Check Ticket"
    stmt = select(
        MediaEvent.district,
        func.count().label("records"),
        func.sum(case((is_release, 1), else_=0)).label("releases"),
        func.avg(MediaEvent.sentiment_score).label("sentiment"),
        func.sum(case((is_crisis, 1), else_=0)).label("crises"),
        func.sum(case((is_crisis & MediaEvent.crisis_resolved.is_(True), 1), else_=0)).label("resolved"),
    ).where(MediaEvent.district.is_not(None)).group_by(MediaEvent.district)
    if codes is not None:
        stmt = stmt.where(MediaEvent.district.in_(_stored_district_names(codes)))
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text(f"SET LOCAL statement_timeout = {REPORT_STATEMENT_TIMEOUT_MS}"))
    return session.execute(stmt).all()


def _score_row(row: Any) -> Dict[str, Any]:
    resolved_ratio = row.resolved / row.crises if row.crises else 1.0
    volume = min(35.0, row.releases / 300.0 * 35.0)
    crisis = resolved_ratio * 30.0
    sentiment = None if row.sentiment is None else (float(row.sentiment) + 1.0) / 2.0 * 35.0
    return {
        "district": row.district,
        "raw_metrics": {
            "total_releases": row.releases,
            "net_sentiment": None if row.sentiment is None else round(float(row.sentiment), 3),
            "crisis_resolution_rate": f"{round(resolved_ratio * 100, 1)}%",
        },
        "pillar_scores": {
            "volume": round(volume, 2),
            "sentiment": None if sentiment is None else round(sentiment, 2),
            "crisis_sla": round(crisis, 2),
        },
        "total_index": None if sentiment is None else round(volume + sentiment + crisis, 2),
    }


@router.get("/district-performance", summary="Generate 100-Point District Leaderboard Report")
def get_district_performance_report(
    user: TokenData = Depends(
        require_roles(
            [UserRole.DG_STATE_ADMIN, UserRole.DIVISION_HEAD, UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK]
        )
    ),
) -> Dict[str, Any]:
    codes = _allowed_district_codes(user)
    try:
        with sync_db_context() as session:
            datastore = "PostgreSQL" if session.get_bind().dialect.name == "postgresql" else "SQLite embedded"
            rows = _district_totals(session, codes)
    except SQLAlchemyError as exc:
        logger.warning("District performance report query failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="District performance data is temporarily unavailable.") from exc

    if not rows:
        raise HTTPException(status_code=404, detail="No district performance data is available.")

    leaderboard = [_score_row(row) for row in rows]
    leaderboard.sort(key=lambda item: (item["total_index"] is None, -(item["total_index"] or 0.0)))
    return {
        "status": "success",
        "datastore": datastore,
        "evaluated_rows": sum(row.records for row in rows),
        "leaderboard": leaderboard,
    }
