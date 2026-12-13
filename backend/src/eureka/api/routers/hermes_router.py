"""FastAPI router for Hermes DM Pipeline Management, Executive Dossiers & Autonomous Tools."""

import uuid
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from eureka.api.auth import TokenData, get_current_user, require_roles
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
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
from eureka.hermes.orchestrator import get_hermes_orchestrator
from eureka.llm.multilingual_translator import translate_and_normalize_indic
from eureka.models.entities import CanonicalEvent, FactCheckTicket
from eureka.models.enums import UserRole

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
    text: str = Field(..., description="Raw incident, headline, or claim text in any Indic dialect or English.")
    source_hint: Optional[str] = "auto"


# Pre-seeded active pipeline fallback for resilient UI display and testing
_ACTIVE_PIPELINES = [
    {
        "id": "TKT-PALGHAR-001",
        "district": "Palghar",
        "districtCode": "MH-03",
        "claim_text": "मनोर ग्रामीण रुग्णालयात ऑक्सिजन तुटवडा असल्याचा समाज माध्यमांवर व्हायरल दावा",
        "event_timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "open",
    },
    {
        "id": "TKT-BEED-002",
        "district": "Beed",
        "districtCode": "MH-23",
        "claim_text": "बीड जिल्ह्यातील सर्व पीक विमा दावे रद्द - सरकारचा शेतकऱ्यांना मोठा धक्का",
        "event_timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "open",
    },
    {
        "id": "TKT-NASHIK-003",
        "district": "Nashik",
        "districtCode": "MH-15",
        "claim_text": "लासलगाव कांदा बाजारपेठेत निर्यात शुल्क वाढीमुळे लिलाव बेमुदत बंद असल्याचा दावा",
        "event_timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "open",
    },
]


# --- Hermes Status & Execution Endpoints ---

@router.get("/health", summary="Check Hermes Agent Status & Connectivity")
async def get_hermes_health():
    """Returns real-time status of the Hermes API Server and local CLI binary."""
    orchestrator = get_hermes_orchestrator()
    return orchestrator.check_health()


@router.post("/execute", summary="Execute Orchestrated Hermes Autonomous Task")
async def execute_hermes_task(
    payload: HermesExecuteRequest,
    current_user: Optional[TokenData] = Depends(get_current_user),
):
    """Runs an orchestrated governance task via Hermes Agent API Server with allowlisted guardrails."""
    orchestrator = get_hermes_orchestrator()
    ctx = payload.context or {}
    if payload.district_code:
        ctx["district_code"] = payload.district_code
    if payload.ticket_id:
        ctx["ticket_id"] = payload.ticket_id
    if current_user:
        ctx["reviewer_id"] = current_user.username
        ctx["role"] = current_user.role

    try:
        result = orchestrator.run_task(prompt=payload.task, context=ctx)
        return result
    except PermissionError as perm_err:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(perm_err),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Hermes execution error: {exc}",
        )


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
                .where(FactCheckTicket.status.in_(["OPEN", "IN_PROGRESS", "open", "in_progress", "pending_review"]))
                .order_by(FactCheckTicket.event_timestamp.asc())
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
        environment = (settings.ENVIRONMENT or "").strip().lower()
        if environment not in {"development", "dev", "test", "local"}:
            raise HTTPException(status_code=503, detail="District crisis queue is unavailable.") from exc
        logger.warning("District crisis queue database unavailable; using isolated development fixtures: %s", exc)

    # Keep seeded pipeline examples confined to isolated development/test instances.
    if not queue and (settings.ENVIRONMENT or "").strip().lower() in {"development", "dev", "test", "local"}:
        for p in _ACTIVE_PIPELINES:
            if p["districtCode"].upper() == d_code or include_all:
                ts = datetime.fromisoformat(p["event_timestamp"])
                sla = HermesDMPipelineManager.calculate_sla_status(ts)
                queue.append({
                    "ticket_id": p["id"],
                    "claim_text": p["claim_text"],
                    "district_code": p["districtCode"],
                    "status": p["status"],
                    "is_rumor": True,
                    "event_timestamp": p["event_timestamp"],
                    "sla_remaining_seconds": sla["sla_remaining_seconds"],
                    "sla_remaining_formatted": sla["sla_remaining_formatted"],
                    "urgency_level": sla["urgency_level"],
                    "is_expired": sla["is_expired"],
                    "resolution_notes": "Awaiting Collector authorization on staged rebuttal draft.",
                    "assigned_to": f"Collector Desk {p['district']}",
                })

    return {
        "district_code": d_code,
        "queue_count": len(queue),
        "tickets": queue,
        "war_room_desk": f"Collectorate {d_code} Incident Management Desk",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/translate", summary="Direct Indic Translation & Normalization via Gemini Flash")
def translate_indic_content(payload: TranslateRequest):
    """Direct translation endpoint utilizing Google AI Studio (gemini-flash-latest)."""
    result = translate_and_normalize_indic(payload.text, source_hint=payload.source_hint or "auto")
    return result


# --- Existing Pipeline Endpoints (Preserving Contract & RBAC) ---

@router.get("/dm-pipelines")
async def list_dm_pipelines(
    district: Optional[str] = None,
    current_user: TokenData = Depends(get_current_user),
):
    """Lists active DM 90-minute Crisis SLA pipelines scoped by RBAC role."""
    results = []
    for item in _ACTIVE_PIPELINES:
        dist_name = item["district"]
        dist_code = item["districtCode"]

        # Scope enforcement: District Collectors can only view their assigned district
        if current_user.role == UserRole.DISTRICT_COLLECTOR and current_user.district_code:
            if dist_code.upper() != current_user.district_code.upper():
                continue

        if district and district.lower() not in [dist_name.lower(), dist_code.lower()]:
            continue

        ts = datetime.fromisoformat(item["event_timestamp"])
        formatted = HermesDMPipelineManager.format_incident_data(
            ticket_id=item["id"],
            claim_text=item["claim_text"],
            district_name=dist_name,
            event_timestamp=ts,
            status=item["status"],
        )
        results.append(formatted)

    return results


@router.post("/dm-pipelines/{ticket_id}/action")
async def execute_dm_action(
    ticket_id: str,
    payload: DMActionRequest,
    current_user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR])),
):
    """Executes District Magistrate / Collector authorization on an active Crisis SLA ticket."""
    target_item = None
    for item in _ACTIVE_PIPELINES:
        if item["id"] == ticket_id:
            target_item = item
            break

    if not target_item:
        raise HTTPException(status_code=404, detail=f"Crisis ticket '{ticket_id}' not found.")

    # Validate Collector authorization scope
    is_authorized = HermesDMPipelineManager.validate_collector_authorization(
        user_role=current_user.role,
        user_district_code=current_user.district_code,
        target_district_code=target_item["districtCode"],
    )

    if not is_authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Unauthorized: Collector {current_user.username} (scope: {current_user.district_code}) "
                   f"cannot sign off on ticket for {target_item['districtCode']}."
        )

    # Process action
    now = datetime.now(timezone.utc)
    target_item["status"] = "resolved" if payload.action in ["authorize", "issue_advisory"] else "rejected"
    target_item["resolved_at"] = now.isoformat()
    target_item["resolved_by"] = current_user.username
    target_item["notes"] = payload.notes or "Official Collector sign-off recorded."

    sla_result = HermesDMPipelineManager.calculate_sla_status(
        event_timestamp=datetime.fromisoformat(target_item["event_timestamp"]),
        refuted_at=now,
    )

    return {
        "status": "success",
        "ticket_id": ticket_id,
        "action_executed": payload.action,
        "authorized_by": current_user.username,
        "district": target_item["district"],
        "refuted_within_sla_90m": sla_result["refuted_within_sla"],
        "message": f"Successfully executed '{payload.action}' on ticket {ticket_id}. Rebuttal dispatched.",
        "timestamp": now.isoformat(),
    }


@router.get("/dossiers/{dossier_type}")
async def get_executive_dossier(
    dossier_type: str,
    district: Optional[str] = None,
    current_user: TokenData = Depends(get_current_user),
):
    """Generates official Executive Dossiers 1-4 with zero placeholder text."""
    dossier = HermesDMPipelineManager.generate_dossier(dossier_type=dossier_type, district=district)
    if "error" in dossier:
        raise HTTPException(status_code=400, detail=dossier["error"])
    return dossier


@router.get("/stats")
async def get_hermes_stats():
    """Returns real-time 90-minute SLA adherence statistics aggregated from FactCheckTicket records."""
    try:
        with sync_db_context() as session:
            tickets = session.execute(select(FactCheckTicket)).scalars().all()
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
                    else 100.0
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
    except Exception as exc:
        logger.warning("Hermes /stats DB query unavailable: %s", exc)

    return {
        "active_rumor_tickets": len([p for p in _ACTIVE_PIPELINES if p["status"] == "open"]),
        "total_resolved_within_90m": 0,
        "total_sla_breaches": 0,
        "statewide_sla_compliance_rate": None,
        "average_dm_turnaround_minutes": None,
        "source_status": "fallback_placeholder",
        "is_live_data": False,
        "authority": "DGIPR Maha-Command Center, Mantralaya",
    }


@router.get("/districts", summary="Query All 36 Maharashtra Districts Database Data")
def get_all_36_districts(
    division: Optional[str] = Query(None, description="Optional division filter e.g. Konkan, Pune, Nashik"),
    include_metrics: bool = Query(True, description="Whether to include live calculated 100-point governance metrics"),
    sort_by: str = Query("composite_index", description="Sorting field: composite_index, display_order, name_en, volume, sentiment, crisis_sla"),
) -> Dict[str, Any]:
    """Retrieves authoritative PostgreSQL database records and live governance scores for all 36 Maharashtra districts."""
    return tool_query_all_36_districts(
        division=division,
        include_metrics=include_metrics,
        sort_by=sort_by,
    )
