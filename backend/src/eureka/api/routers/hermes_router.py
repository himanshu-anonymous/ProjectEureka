"""FastAPI router for Hermes DM Pipeline Management, Executive Dossiers & Autonomous Tools."""

import uuid
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Generator, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from eureka.api.auth import TokenData, get_current_user, require_roles, resolve_division_district_codes
from eureka.copilot.policy_guardrail import _extract_district_mentions
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS, DIVISIONS
from eureka.hermes.agent_tools import (
    tool_execute_dm_signoff,
    tool_query_all_36_districts,
    tool_stage_dm_rebuttal,
    tool_sync_neo4j_nodes,
    tool_translate_and_normalize,
)
from eureka.hermes.dm_pipeline_manager import (
    HermesDMPipelineManager,
    MAHARASHTRA_DIVISIONS,
    DISTRICT_LOOKUP,
)
from eureka.hermes.feedback_loop import compute_rebuttal_feedback_loop
from eureka.hermes.orchestrator import get_hermes_orchestrator
from eureka.llm.multilingual_translator import translate_and_normalize_indic
from eureka.models.entities import CanonicalEvent, FactCheckTicket, HumanReviewAction
from eureka.models.enums import UserRole
from eureka.models.orm import DEMO_ORIGIN

router = APIRouter(prefix="/api/v1/hermes", tags=["Hermes: DM Crisis Pipelines & Autonomous Tools"])
settings = get_settings()
logger = logging.getLogger(__name__)


# --- Pydantic Request Schemas ---

class DMActionRequest(BaseModel):
    action: str = Field(..., description="Action: authorize, issue_advisory, request_edits, reject")
    notes: Optional[str] = None


class HermesExecuteRequest(BaseModel):
    task: str = Field(..., description="Administrative directive or autonomous task prompt.")
    district_code: Optional[str] = Field(None, description="Target district code, e.g. MH-04")
    ticket_id: Optional[str] = Field(None, description="Target FactCheckTicket UUID or identifier.")
    context: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Execution parameters.")


class TranslateRequest(BaseModel):
    text: str = Field(
        ...,
        max_length=10_000,
        description="Raw incident, headline, or claim text in any Indic dialect or English.",
    )
    source_hint: Optional[str] = "auto"


_ACTIVE_TICKET_STATUSES = ("OPEN", "IN_PROGRESS", "open", "in_progress", "pending_review")


def _canonical_district_for_user(user: TokenData, requested: Optional[str] = None) -> Optional[str]:
    """Validate a requested district against the authenticated user's scope."""
    from eureka.api.auth import enforce_district_scope

    if requested:
        return enforce_district_scope(user, requested)
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        if not user.district_code:
            raise HTTPException(status_code=403, detail="District-scoped role is missing its district claim.")
        return enforce_district_scope(user, user.district_code)
    return None


def _allowed_district_codes(user: TokenData) -> List[str]:
    """Resolve canonical districts available to this user's role."""
    if user.role == UserRole.DG_STATE_ADMIN:
        return [district[0] for district in DISTRICTS]
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        code = _canonical_district_for_user(user)
        return [code] if code else []
    codes = resolve_division_district_codes(user.division)
    if not codes:
        raise HTTPException(status_code=403, detail="Division-scoped role is missing a valid division claim.")
    return codes


def _limit_to_user_districts(result: Dict[str, Any], user: TokenData) -> Dict[str, Any]:
    """Drop districts, and the statewide totals built from them, that the user may not read."""
    if user.role == UserRole.DG_STATE_ADMIN or "districts" not in result:
        return result
    allowed = set(_allowed_district_codes(user))
    districts = [row for row in result["districts"] if row.get("district_code") in allowed]
    scoped = {key: value for key, value in result.items() if key != "statewide_overview"}
    return {**scoped, "districts": districts, "total_districts": len(districts)}


def _pipeline_response(
    ticket: FactCheckTicket,
    event: CanonicalEvent,
    latest_review: Optional[HumanReviewAction] = None,
) -> Dict[str, Any]:
    """Serialize a database-backed pipeline without invoking an LLM or fixture."""
    district = next((item for item in DISTRICTS if item[0] == event.district_code), None)
    division = next((item for item in DIVISIONS if district and item[0] == district[1]), None)
    timestamp = ticket.event_timestamp
    sla = HermesDMPipelineManager.calculate_sla_status(timestamp)
    state = str(getattr(ticket.status, "value", ticket.status)).lower()
    resolved = state in {"approved", "refuted", "dismissed"}
    return {
        "id": str(ticket.id),
        "district": district[2] if district else event.district_name,
        "districtCode": event.district_code,
        "division": division[1] if division else None,
        "severity": "High" if sla["urgency_level"] in ("AT_RISK", "BREACHED") else "Medium",
        "summary": ticket.claim_text,
        "summaryEn": ticket.resolution_notes or "",
        "summaryMr": "",
        "latestReview": ({
            "reviewer_id": latest_review.reviewer_id,
            "role": str(getattr(latest_review.role, "value", latest_review.role)),
            "action": latest_review.action_taken,
            "comments": latest_review.comments,
            "created_at": latest_review.created_at.isoformat() if latest_review.created_at else None,
        } if latest_review else None),
        "source": "FactCheckTicket",
        "sample": ticket.origin == DEMO_ORIGIN,
        "url": f"/tickets/{ticket.id}",
        "verificationStatus": "Verified & Published" if resolved else "Collector Review Required",
        "slaRemaining": sla["sla_remaining_formatted"],
        "slaMinutes": sla["sla_remaining_seconds"] // 60,
        "urgencyLevel": sla["urgency_level"],
        "authorized": resolved,
        "status": state,
        "source_status": "live",
        "stepperState": {
            "step1_detected": "DONE",
            "step2_verification": "DONE",
            "step3_dm_approval": "DONE" if resolved else "IN_PROGRESS",
            "step4_rebuttal_published": "DONE" if resolved else "PENDING",
        },
    }


# --- Hermes Status & Execution Endpoints ---

@router.get("/health", summary="Check Hermes Agent Status & Connectivity")
async def get_hermes_health():
    """Returns real-time status of the Hermes API Server and local CLI binary."""
    orchestrator = get_hermes_orchestrator()
    return orchestrator.check_health()


def _require_event_in_district(event_id: Any, district_code: Optional[str]) -> None:
    """A task may only name an event that exists in the district it runs for."""
    try:
        exact_id = uuid.UUID(str(event_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Event not found.") from None
    with sync_db_context() as session:
        event = session.get(CanonicalEvent, exact_id)
        if event is None or event.district_code != district_code:
            raise HTTPException(status_code=404, detail="Event not found.")


@router.post("/execute", summary="Execute Orchestrated Hermes Autonomous Task")
def execute_hermes_task(
    payload: HermesExecuteRequest,
    current_user: TokenData = Depends(get_current_user),
):
    """Runs an orchestrated governance task via Hermes Agent API Server with allowlisted guardrails."""
    orchestrator = get_hermes_orchestrator()
    ctx = payload.context or {}
    if payload.ticket_id:
        ctx["ticket_id"] = payload.ticket_id
    ctx["reviewer_id"] = current_user.username
    ctx["role"] = current_user.role
    district_code = _canonical_district_for_user(
        current_user, payload.district_code or ctx.get("district_code")
    )
    if district_code:
        ctx["district_code"] = district_code
    elif current_user.role == UserRole.DIVISION_HEAD:
        raise HTTPException(status_code=422, detail="district_code is required for division-scoped users.")
    if ctx.get("event_id"):
        if current_user.role == UserRole.DIO_DESK:
            raise HTTPException(status_code=403, detail="This role cannot change event records.")
        _require_event_in_district(ctx["event_id"], district_code)

    try:
        result = orchestrator.run_task(prompt=payload.task, context=ctx)
        if isinstance(result.get("tool_result"), dict):
            result["tool_result"] = _limit_to_user_districts(result["tool_result"], current_user)
        if current_user.role != UserRole.DG_STATE_ADMIN:
            named = _extract_district_mentions(str(result.get("agent_response") or ""))
            if named - set(_allowed_district_codes(current_user)):
                result["agent_response"] = None
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PermissionError as perm_err:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(perm_err),
        )
    except Exception as exc:
        logger.exception("Hermes task execution failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Hermes task execution failed.",
        ) from exc


@router.get("/dm-queue/{district_code}", summary="Get Collector's 90-Minute Crisis War Room Queue")
def get_collector_dm_queue(
    district_code: str,
    current_user: TokenData = Depends(
        require_roles([UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR])
    ),
):
    """Returns all pending fact_check_tickets for the Collector's 90-minute War Room desk."""
    d_code = district_code.upper()
    include_all = d_code in {"ALL", "STATE"}
    if include_all:
        if current_user.role != UserRole.DG_STATE_ADMIN:
            raise HTTPException(status_code=403, detail="Only the state administrator can request a statewide queue.")
    else:
        from eureka.api.auth import enforce_district_scope

        d_code = enforce_district_scope(current_user, d_code)

    queue = []

    try:
        with sync_db_context() as session:
            stmt = (
                select(FactCheckTicket)
                .join(CanonicalEvent)
                .where(FactCheckTicket.status.in_(_ACTIVE_TICKET_STATUSES))
                .order_by(FactCheckTicket.origin.is_not_distinct_from(DEMO_ORIGIN), FactCheckTicket.event_timestamp.asc())
                .limit(20)
            )
            if not include_all:
                stmt = stmt.where(CanonicalEvent.district_code == d_code)
            tickets = session.execute(stmt).scalars().all()

            for t in tickets:
                ticket_district = t.canonical_event.district_code
                sla = HermesDMPipelineManager.calculate_sla_status(t.event_timestamp)
                queue.append({
                    "ticket_id": str(t.id),
                    "claim_text": t.claim_text,
                    "district_code": ticket_district,
                    "status": str(t.status),
                    "is_rumor": t.is_rumor,
                    "event_timestamp": t.event_timestamp.isoformat(),
                    "sla_remaining_seconds": sla["sla_remaining_seconds"],
                    "sla_remaining_formatted": sla["sla_remaining_formatted"],
                    "urgency_level": sla["urgency_level"],
                    "is_expired": sla["is_expired"],
                    "resolution_notes": t.resolution_notes,
                    "assigned_to": t.assigned_to,
                })
    except Exception as exc:
        logger.warning("District crisis queue database unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="District crisis queue is unavailable.") from exc

    return {
        "district_code": d_code,
        "queue_count": len(queue),
        "tickets": queue,
        "source_status": "live",
        "war_room_desk": f"Collectorate {d_code} Incident Management Desk",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/translate", summary="Direct Indic Translation & Normalization via Gemini Flash")
def translate_indic_content(payload: TranslateRequest, current_user: TokenData = Depends(get_current_user)):
    """Direct translation endpoint utilizing Google AI Studio (gemini-flash-latest)."""
    result = translate_and_normalize_indic(payload.text, source_hint=payload.source_hint or "auto")
    return result


# --- Existing Pipeline Endpoints (Preserving Contract & RBAC) ---

@router.get("/dm-pipelines")
async def list_dm_pipelines(
    response: Response,
    district: Optional[str] = None,
    current_user: TokenData = Depends(get_current_user),
):
    """List active ticket-backed crisis pipelines within the authenticated user's scope."""
    allowed_codes = set(_allowed_district_codes(current_user))
    if district:
        from eureka.copilot.tools import normalize_district_code

        requested = normalize_district_code(district)
        if not requested or requested not in allowed_codes:
            raise HTTPException(status_code=403, detail="Requested district is outside the authenticated user's scope.")
        allowed_codes = {requested}
    try:
        with sync_db_context() as session:
            rows = session.execute(
                select(FactCheckTicket, CanonicalEvent)
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(
                    CanonicalEvent.district_code.in_(allowed_codes),
                    FactCheckTicket.status.in_(_ACTIVE_TICKET_STATUSES),
                )
                .order_by(FactCheckTicket.event_timestamp.asc(), FactCheckTicket.id.asc())
                .limit(500)
            ).all()
            ticket_ids = [ticket.id for ticket, _ in rows]
            review_rows = session.execute(
                select(HumanReviewAction)
                .where(
                    HumanReviewAction.entity_type == "fact_check_ticket",
                    HumanReviewAction.entity_id.in_(ticket_ids),
                )
                .order_by(HumanReviewAction.created_at.desc())
            ).scalars().all() if ticket_ids else []
    except Exception as exc:
        logger.warning("Hermes /dm-pipelines query unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Crisis pipelines are unavailable.") from exc
    response.headers["X-Source-Status"] = "live"
    latest_reviews: Dict[Any, HumanReviewAction] = {}
    for review in review_rows:
        latest_reviews.setdefault(review.entity_id, review)
    return [
        _pipeline_response(ticket, event, latest_reviews.get(ticket.id))
        for ticket, event in rows
    ]


@router.post("/dm-pipelines/{ticket_id}/action")
async def execute_dm_action(
    ticket_id: str,
    payload: DMActionRequest,
    current_user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR])),
):
    """Record an authenticated human action on one exact, district-authorized ticket."""
    try:
        exact_ticket_id = uuid.UUID(ticket_id)
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=404, detail="Crisis ticket not found.")

    action = payload.action.strip().lower()
    if action not in {"authorize", "issue_advisory", "request_edits", "reject"}:
        raise HTTPException(status_code=422, detail="Unsupported crisis ticket action.")

    try:
        with sync_db_context() as session:
            row = session.execute(
                select(FactCheckTicket, CanonicalEvent)
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(FactCheckTicket.id == exact_ticket_id)
            ).first()
            if not row:
                raise HTTPException(status_code=404, detail="Crisis ticket not found.")
            ticket, event = row
            target_code = event.district_code
            if target_code not in _allowed_district_codes(current_user):
                raise HTTPException(status_code=403, detail="Ticket is outside the authenticated user's district scope.")
            if action in {"authorize", "issue_advisory"}:
                result = tool_execute_dm_signoff(
                    ticket_id=str(exact_ticket_id),
                    reviewer_id=current_user.username,
                    role=current_user.role.value,
                    district_code=target_code,
                    action=action,
                )
                if result.get("status") != "success":
                    raise HTTPException(status_code=404, detail=result.get("message", "Crisis ticket not found."))
                result["source_status"] = "live"
                return result

            previous_state = str(getattr(ticket.status, "value", ticket.status))
            new_state = "IN_PROGRESS" if action == "request_edits" else "DISMISSED"
            ticket.status = new_state
            if payload.notes:
                ticket.resolution_notes = payload.notes
            session.add(HumanReviewAction(
                entity_type="fact_check_ticket",
                entity_id=ticket.id,
                reviewer_id=current_user.username,
                role=current_user.role,
                previous_state=previous_state,
                new_state=new_state,
                action_taken=action,
                comments=payload.notes,
                created_at=datetime.now(timezone.utc),
            ))
            session.commit()
            return {
                "status": "success",
                "ticket_id": str(ticket.id),
                "action_executed": action,
                "authorized_by": current_user.username,
                "district_code": target_code,
                "source_status": "live",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Hermes ticket action failed: %s", exc)
        raise HTTPException(status_code=503, detail="Crisis ticket action is unavailable.") from exc


@router.get("/dossiers/{dossier_type}")
async def get_executive_dossier(
    dossier_type: str,
    district: Optional[str] = None,
    current_user: TokenData = Depends(get_current_user),
):
    """Returns sample Executive Dossiers 1-4. Their figures are fixed examples, not live data."""
    dossier = HermesDMPipelineManager.generate_dossier(dossier_type=dossier_type, district=district)
    if "error" in dossier:
        raise HTTPException(status_code=400, detail=dossier["error"])
    return {**dossier, "source_status": "demo", "is_live_data": False}


@router.get("/stats")
async def get_hermes_stats(current_user: TokenData = Depends(get_current_user)):
    """Returns real-time 90-minute SLA adherence statistics aggregated from FactCheckTicket records."""
    try:
        with sync_db_context() as session:
            stmt = select(FactCheckTicket)
            if current_user.role != UserRole.DG_STATE_ADMIN:
                stmt = stmt.join(CanonicalEvent).where(
                    CanonicalEvent.district_code.in_(_allowed_district_codes(current_user))
                )
            tickets = session.execute(stmt).scalars().all()
            if tickets:
                now = datetime.now(timezone.utc)
                active_statuses = {"OPEN", "IN_PROGRESS", "open", "in_progress", "pending_review"}
                active_rumor_tickets = sum(
                    1
                    for t in tickets
                    if t.is_rumor and str(getattr(t.status, "value", t.status)) in active_statuses
                )
                resolved_within_90m = sum(1 for t in tickets if bool(t.refuted_within_sla_90m))
                refuted_breaches = sum(
                    1
                    for t in tickets
                    if t.refuted_at is not None and not bool(t.refuted_within_sla_90m)
                )
                expired_open_breaches = 0
                turnarounds = []
                for t in tickets:
                    ev_ts = t.event_timestamp
                    if ev_ts is not None and ev_ts.tzinfo is None:
                        ev_ts = ev_ts.replace(tzinfo=timezone.utc)
                    if t.refuted_at is not None and ev_ts is not None:
                        ref_ts = t.refuted_at if t.refuted_at.tzinfo else t.refuted_at.replace(tzinfo=timezone.utc)
                        turnarounds.append(max(0.0, (ref_ts - ev_ts).total_seconds() / 60.0))
                    elif ev_ts is not None and t.is_rumor and str(getattr(t.status, "value", t.status)) in active_statuses:
                        if (now - ev_ts).total_seconds() > (90 * 60):
                            expired_open_breaches += 1

                total_sla_breaches = refuted_breaches + expired_open_breaches
                total_evaluated = resolved_within_90m + total_sla_breaches
                compliance_rate = (
                    round((resolved_within_90m / total_evaluated) * 100.0, 2)
                    if total_evaluated > 0
                    else None
                )
                avg_turnaround = round(sum(turnarounds) / len(turnarounds), 2) if turnarounds else None
                return {
                    "active_rumor_tickets": active_rumor_tickets,
                    "total_resolved_within_90m": resolved_within_90m,
                    "total_sla_breaches": total_sla_breaches,
                    "statewide_sla_compliance_rate": compliance_rate,
                    "average_dm_turnaround_minutes": avg_turnaround,
                    "source_status": "live",
                    "is_live_data": True,
                    "authority": "DGIPR Maha-Command Center, Mantralaya",
                }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Hermes /stats DB query unavailable: %s", exc)

    return {
        "active_rumor_tickets": 0,
        "total_resolved_within_90m": 0,
        "total_sla_breaches": 0,
        "statewide_sla_compliance_rate": None,
        "average_dm_turnaround_minutes": None,
        "source_status": "unavailable",
        "is_live_data": False,
        "authority": "DGIPR Maha-Command Center, Mantralaya",
    }


def get_sync_db() -> Generator[Session, None, None]:
    """Yield a transactional sync DB session for feedback-loop queries."""
    with sync_db_context() as session:
        yield session


@router.get("/feedback-loop", summary="Post-Rebuttal Sentiment Feedback Loop Deltas")
def get_rebuttal_feedback_loop(
    district_code: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_sync_db),
    current_user: TokenData = Depends(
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
    """Return 24h and 72h post-rebuttal district sentiment deltas scoped to user role."""
    scoped_districts = (
        [_canonical_district_for_user(current_user, district_code)]
        if district_code
        else _allowed_district_codes(current_user)
    )
    return compute_rebuttal_feedback_loop(
        db,
        district_codes=scoped_districts,
        page=page,
        page_size=page_size,
    )


@router.get("/districts", summary="Query All 36 Maharashtra Districts Database Data")
def get_all_36_districts(
    division: Optional[str] = Query(None, description="Optional division filter e.g. Konkan, Pune, Nashik"),
    include_metrics: bool = Query(True, description="Whether to include live calculated 100-point governance metrics"),
    sort_by: str = Query("composite_index", description="Sorting field: composite_index, display_order, name_en, volume, sentiment, crisis_sla"),
    current_user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    """Retrieves authoritative PostgreSQL database records and live governance scores for all 36 Maharashtra districts."""
    result = tool_query_all_36_districts(
        division=division,
        include_metrics=include_metrics,
        sort_by=sort_by,
    )
    return _limit_to_user_districts(result, current_user)
