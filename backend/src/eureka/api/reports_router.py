"""FastAPI router for the district performance report."""

import logging
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from eureka.api.auth import (
    TokenData,
    enforce_district_scope,
    require_roles,
    resolve_division_district_codes,
)
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICT_ALIASES, DISTRICTS
from eureka.models.enums import UserRole
from eureka.scoring.media_totals import DistrictMediaTotals, district_media_totals

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/reports", tags=["System Reports"])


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


def _score_row(district: str, totals: DistrictMediaTotals) -> Dict[str, Any]:
    resolved_ratio = totals.resolved_crises / totals.crises if totals.crises else 1.0
    net_sentiment = totals.average_sentiment
    volume = min(35.0, totals.releases / 300.0 * 35.0)
    crisis = resolved_ratio * 30.0
    sentiment = None if net_sentiment is None else (net_sentiment + 1.0) / 2.0 * 35.0
    return {
        "district": district,
        "raw_metrics": {
            "total_releases": totals.releases,
            "net_sentiment": None if net_sentiment is None else round(net_sentiment, 3),
            "crisis_resolution_rate": f"{round(resolved_ratio * 100, 1)}%" if totals.crises else None,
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
            totals = district_media_totals(session, None if codes is None else _stored_district_names(codes))
    except SQLAlchemyError as exc:
        logger.warning("District performance report query failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="District performance data is temporarily unavailable.") from exc

    if not totals:
        raise HTTPException(status_code=404, detail="No district performance data is available.")

    leaderboard = [_score_row(district, entry) for district, entry in totals.items()]
    leaderboard.sort(key=lambda item: (item["total_index"] is None, -(item["total_index"] or 0.0)))
    return {
        "status": "success",
        "datastore": datastore,
        "evaluated_rows": sum(entry.records for entry in totals.values()),
        "leaderboard": leaderboard,
    }
