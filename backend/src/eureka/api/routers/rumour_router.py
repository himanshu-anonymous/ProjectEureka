"""Rumours that officers report, and the answers that stop the 90-minute clock."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, HttpUrl, StringConstraints
from sqlalchemy import select

from eureka.api.auth import TokenData, get_current_user, require_roles
from eureka.api.routers.hermes_router import _ACTIVE_TICKET_STATUSES, _allowed_district_codes
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.ingestion.claims import store_claim
from eureka.models.enums import FactCheckTicketStatus, IngestionRunStatus, SourceLane, UserRole, VerificationStatus
from eureka.models.orm import (
    DEMO_ORIGIN, FACT_CHECK_BINDING, OFFICER_REPORT_BINDING, CanonicalEvent, EventSourceLink, FactCheckTicket, HumanReviewAction,
    IngestionRun, NormalizedRecord, RawEvent, SourceRegistry,
)

router = APIRouter(prefix="/api/v1/rumours", tags=["Rumour Reports"])

ANSWER_WITHIN = timedelta(minutes=90)
LISTED_DAYS = 30
SUGGESTED_DAYS = 14
SOURCE_NAME = "Rumours reported by officers"
MAY_ANSWER = [UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR]


class RumourReport(BaseModel):
    claim: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=500)]
    district_code: str
    seen_on: Literal["whatsapp", "facebook", "instagram", "x", "youtube", "telegram", "news", "in_person", "other"]
    link: Optional[HttpUrl] = None
    details: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class RumourAnswer(BaseModel):
    verdict: Literal["false", "true"]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _is_demo(user: TokenData) -> bool:
    return user.username.lower() in {name.strip().lower() for name in get_settings().DEMO_ACCOUNTS.split(",")}


def _with_source(binding: str) -> Any:
    return (
        select(CanonicalEvent, RawEvent.raw_metadata)
        .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(EventSourceLink.bound_by == binding)
    )


def _report_json(ticket: FactCheckTicket, event: CanonicalEvent, source: dict[str, Any], now: datetime) -> dict[str, Any]:
    due = _aware(ticket.event_timestamp) + ANSWER_WITHIN
    is_open = ticket.status in _ACTIVE_TICKET_STATUSES
    return {
        "id": str(ticket.id), "claim": ticket.claim_text, "district_code": event.district_code, "seen_on": source.get("seen_on"),
        "link": source.get("url"), "details": source.get("details"), "reported_by": source.get("reported_by"),
        "reported_at": _aware(ticket.event_timestamp).isoformat(), "answer_by": due.isoformat(), "open": is_open,
        "late": now > due if is_open else ticket.is_rumor and not ticket.refuted_within_sla_90m,
        "verdict": None if is_open else "false" if ticket.is_rumor else "true",
        "answer": None if is_open else ticket.resolution_notes, "sample": ticket.origin == DEMO_ORIGIN,
    }


@router.get("")
def list_rumours(user: TokenData = Depends(get_current_user)) -> dict[str, Any]:
    """Reports from the officer's area, open ones first, and recent fact-checks that may be worth reporting."""
    allowed, now = _allowed_district_codes(user), datetime.now(timezone.utc)
    with sync_db_context() as session:
        rows = session.execute(
            _with_source(OFFICER_REPORT_BINDING).add_columns(FactCheckTicket)
            .join(FactCheckTicket, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
            .where(CanonicalEvent.district_code.in_(allowed), FactCheckTicket.event_timestamp >= now - timedelta(days=LISTED_DAYS))
            .order_by(FactCheckTicket.status.in_(_ACTIVE_TICKET_STATUSES).desc(), FactCheckTicket.event_timestamp.desc())
            .limit(100)
        ).all()
        checks = session.execute(
            _with_source(FACT_CHECK_BINDING).where(CanonicalEvent.first_detected_at >= now - timedelta(days=SUGGESTED_DAYS))
            .order_by(CanonicalEvent.first_detected_at.desc()).limit(10)
        ).all()
        return {
            "districts": [{"code": code, "name_en": en, "name_mr": mr} for code, _division, en, mr, *_ in DISTRICTS if code in allowed],
            "can_answer": user.role in MAY_ANSWER,
            "reports": [_report_json(ticket, event, source, now) for event, source, ticket in rows],
            "suggestions": [{"title": source["title"], "outlet": source.get("outlet"), "url": source.get("url")} for _event, source in checks],
        }


@router.post("", status_code=201)
def report_rumour(body: RumourReport, user: TokenData = Depends(get_current_user)) -> dict[str, Any]:
    """Save the claim as unverified and start the 90 minutes."""
    if body.district_code not in _allowed_district_codes(user):
        raise HTTPException(status_code=403, detail="You can report rumours only for your own area.")
    now = datetime.now(timezone.utc)
    with sync_db_context() as session:
        waiting = session.scalars(
            select(FactCheckTicket.claim_text).join(CanonicalEvent, CanonicalEvent.id == FactCheckTicket.canonical_event_id)
            .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
            .where(
                EventSourceLink.bound_by == OFFICER_REPORT_BINDING, CanonicalEvent.district_code == body.district_code,
                FactCheckTicket.status.in_(_ACTIVE_TICKET_STATUSES),
            )
        )
        if " ".join(body.claim.casefold().split()) in {" ".join(claim.casefold().split()) for claim in waiting}:
            raise HTTPException(status_code=409, detail="This rumour is already reported and waiting for an answer.")

        source = session.scalar(select(SourceRegistry).where(SourceRegistry.name == SOURCE_NAME))
        if source is None:
            source = SourceRegistry(
                id=uuid.uuid4(), name=SOURCE_NAME, lane=SourceLane.LANE_2_API_PORTAL, base_url="", config_json={"feed_type": "officer_report"},
                is_active=True,
            )
            session.add(source)
            session.flush()
        run = IngestionRun(
            id=uuid.uuid4(), source=source, source_id=source.id, status=IngestionRunStatus.COMPLETED, items_ingested=1, errors_count=0,
            started_at=now, completed_at=now,
        )
        session.add(run)
        session.flush()
        metadata = {
            "ingested_via": "officer_report", "url": str(body.link) if body.link else None, "seen_on": body.seen_on,
            "details": body.details, "reported_by": user.username,
        }
        event = store_claim(
            session, run, OFFICER_REPORT_BINDING, body.claim, body.details or body.claim, now, metadata=metadata,
            verification_status=VerificationStatus.UNVERIFIED, payload_hash=uuid.uuid4().hex, district=body.district_code,
        )
        ticket = FactCheckTicket(
            id=uuid.uuid4(), canonical_event_id=event.id, claim_text=body.claim, is_rumor=True, event_timestamp=now,
            refuted_within_sla_90m=False, status=FactCheckTicketStatus.OPEN.value, assigned_to=f"District Collector, {event.district_name}",
            origin=DEMO_ORIGIN if _is_demo(user) else "officer",
        )
        session.add(ticket)
        session.commit()
        return _report_json(ticket, event, metadata, now)


@router.post("/{ticket_id}/answer")
def answer_rumour(ticket_id: uuid.UUID, body: RumourAnswer, user: TokenData = Depends(require_roles(MAY_ANSWER))) -> dict[str, Any]:
    """Close a report. A claim that turns out to be true is not a rumour and leaves the score."""
    now = datetime.now(timezone.utc)
    with sync_db_context() as session:
        row = session.execute(
            _with_source(OFFICER_REPORT_BINDING).add_columns(FactCheckTicket)
            .join(FactCheckTicket, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
            .where(FactCheckTicket.id == ticket_id).with_for_update(of=FactCheckTicket)
        ).first()
        if row is None or row[0].district_code not in _allowed_district_codes(user):
            raise HTTPException(status_code=404, detail="Report not found in your area.")
        event, source, ticket = row
        if ticket.status not in _ACTIVE_TICKET_STATUSES:
            raise HTTPException(status_code=409, detail="This report is already answered.")
        if _is_demo(user) and ticket.origin != DEMO_ORIGIN:
            raise HTTPException(status_code=403, detail="The demonstration account can answer only its own sample reports.")

        previous, is_false = ticket.status, body.verdict == "false"
        ticket.status = (FactCheckTicketStatus.REFUTED if is_false else FactCheckTicketStatus.DISMISSED).value
        ticket.is_rumor = is_false
        ticket.resolution_notes = body.answer
        if is_false:
            ticket.refuted_at = now
            ticket.refuted_within_sla_90m = now - _aware(ticket.event_timestamp) <= ANSWER_WITHIN
        session.add(HumanReviewAction(
            id=uuid.uuid4(), entity_type="fact_check_ticket", entity_id=ticket.id, reviewer_id=user.username, role=user.role,
            previous_state=previous, new_state=ticket.status, action_taken="ANSWER_RUMOUR", comments=body.answer, created_at=now,
        ))
        session.commit()
        return _report_json(ticket, event, source, now)
