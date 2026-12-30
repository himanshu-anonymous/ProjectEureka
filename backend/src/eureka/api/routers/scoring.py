"""100-Point Composite Index API router."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eureka.api.auth import TokenData, enforce_district_scope, require_roles
from eureka.core.database import get_async_db
from eureka.core.exceptions import DataValidationError
from eureka.models.entities import PillarScoreSnapshot
from eureka.models.enums import UserRole
from eureka.scoring.scoring_engine import CompositeScoringEngine
from eureka.tasks.scoring_tasks import calculate_composite_index_task

router = APIRouter(prefix="/api/v1/scoring", tags=["Three-Pillar Composite Index"])


@router.get("/leaderboard")
async def get_district_leaderboard(
    user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK])),
):
    """Fetch ranked three-pillar performance leaderboard across all 36 Maharashtra districts."""
    leaderboard = CompositeScoringEngine.compute_district_scores_from_csv()
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        if not user.district_code:
            raise HTTPException(status_code=403, detail="District-scoped role is missing its district claim.")
        district_code = enforce_district_scope(user, user.district_code)
        leaderboard = [row for row in leaderboard if row["district_code"] == district_code]
    return {
        "status": "success",
        "source_status": "demo",
        "source": "bundled sample CSV files",
        "total_districts": len(leaderboard),
        "leaderboard": leaderboard,
    }


@router.get("/district/{district_id}")
async def get_district_score_breakdown(
    district_id: int,
    user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK])),
):
    """Fetch full three-pillar score breakdown for a specific district (IDs 1..36)."""
    try:
        district_score = CompositeScoringEngine.get_district_score(district_id)
    except DataValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not district_score:
        raise HTTPException(status_code=404, detail=f"District {district_id} not found")
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        if not district_score.get("district_code"):
            raise HTTPException(status_code=404, detail=f"District {district_id} not found")
        enforce_district_scope(user, district_score["district_code"])
    return {**district_score, "source_status": "demo", "source": "bundled sample CSV files"}


@router.get("/latest")
async def get_latest_scores(
    user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN])),
    db: AsyncSession = Depends(get_async_db),
):
    """Fetch the most recent three-pillar Composite Index snapshot."""
    stmt = select(PillarScoreSnapshot).order_by(PillarScoreSnapshot.created_at.desc()).limit(1)
    result = await db.execute(stmt)
    snapshot = result.scalar_one_or_none()

    if not snapshot:
        raise HTTPException(status_code=404, detail="No scoring snapshots found yet")

    return {
        "id": str(snapshot.id),
        "total_composite_score": snapshot.total_composite_score,
        "score_status": "partial" if snapshot.volume_score is None else "complete",
        "missing_pillars": ["p1_response_velocity_sla"] if snapshot.volume_score is None else [],
        "pillars": {
            "p1_response_velocity_sla": snapshot.volume_score,
            "p2_evidence_grounding": snapshot.sentiment_score,
            "p3_sentiment_risk": snapshot.crisis_sla_score,
        },
        "window_start": snapshot.window_start.isoformat(),
        "window_end": snapshot.window_end.isoformat(),
        "metadata": snapshot.calculation_metadata,
        "created_at": snapshot.created_at.isoformat(),
    }


@router.post("/calculate")
async def trigger_score_calculation(
    window_hours: int = 24,
    user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN])),
):
    """Trigger an immediate Celery task to recalculate 100-point composite index."""
    task = calculate_composite_index_task.delay(window_hours=window_hours)
    return {
        "status": "dispatched",
        "task_id": task.id,
        "window_hours": window_hours,
    }
